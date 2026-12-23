"""Keeps every AI backend's CLI and SDK current, so new models just appear.

Two kinds of update, handled differently:

* **CLIs** (``claude``, ``codex``, ``agy``) are separate programs the server
  launches per session/turn, so updating them in place is safe at any time.
  Each one's own ``update`` command runs at startup and every few hours.

* **Python SDKs** (``openai-codex``, ``claude-agent-sdk``) are loaded into the
  server process, so a new version only takes effect after a restart. The
  updater checks PyPI, and when a newer release exists it waits for a safe
  moment (no chat streaming, and either no notebook kernels running or the
  3-5am window), then: upgrades, runs a smoke test in a fresh interpreter
  (imports our bridges, lists GPT models live, ``pip check``), and either
  restarts the server or rolls back. A release that fails the smoke test is
  remembered and skipped until a newer one appears.

The restart relies on a supervisor bringing the server back (the launchd
agent's KeepAlive). Without one, upgrades are left pending and logged.

Disable everything with ``PAPER_REVIEW_AUTO_UPDATE=0``.

Run ``python -m jupyter_paper_review.updater`` to apply pending SDK updates
by hand (upgrade + smoke test + rollback on failure, no restart).
"""

import asyncio
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from importlib import metadata

CHECK_INTERVAL_S = 6 * 3600
TICK_S = 15 * 60
SAFE_RESTART_HOURS = range(3, 5)  # local time
PACKAGES = ["openai-codex", "claude-agent-sdk"]
STATE_FILE = os.path.expanduser("~/.config/paper-review/updater-state.json")

# Run in a fresh interpreter after an SDK upgrade. Exercises exactly what the
# server relies on, so an incompatible release (e.g. a renamed class) is
# caught before the server restarts onto it.
_SMOKE_TEST = r"""
import asyncio, sys
import jupyter_server, jupyterlab
from jupyter_paper_review import claude_bridge, codex_bridge, handlers
from claude_agent_sdk import ClaudeAgentOptions
ClaudeAgentOptions(model="claude-opus-5-5", effort="high", env={}, permission_mode="bypassPermissions",
                   include_partial_messages=True, max_turns=1, max_buffer_size=1024)
assert codex_bridge.CODEX_AVAILABLE, "openai-codex not importable"
async def models():
    async with codex_bridge.AsyncCodex(config=codex_bridge.CodexConfig()) as c:
        r = await c.models(include_hidden=False)
        assert len(r.data) > 0, "no GPT models returned"
        return [m.id for m in r.data]
print("models:", asyncio.run(asyncio.wait_for(models(), 120)))

# One tiny real round trip through ClaudeSDKClient, the way the bridge drives
# it. Getting a ResultMessage back proves the SDK still speaks the CLI's
# protocol; an auth failure still produces one, so an expired login doesn't
# get a good release marked as bad.
import os
from claude_agent_sdk import ClaudeSDKClient, ResultMessage
cli = claude_bridge.ClaudeBridge._find_claude_cli()
env = {"PATH": os.path.dirname(cli) + ":" + os.environ.get("PATH", "")} if cli else {}
tok = claude_bridge.long_lived_token()
if tok:
    env["CLAUDE_CODE_OAUTH_TOKEN"] = tok
async def claude_ping():
    opts = ClaudeAgentOptions(model="haiku", max_turns=1, env=env, cli_path=cli,
                              permission_mode="bypassPermissions", include_partial_messages=True)
    client = ClaudeSDKClient(options=opts)
    await client.connect()
    try:
        await client.query("Reply with just OK")
        async for m in client.receive_response():
            if isinstance(m, ResultMessage):
                return m
    finally:
        await client.disconnect()
res = asyncio.run(asyncio.wait_for(claude_ping(), 180))
assert res is not None, "no ResultMessage from Claude"
print("claude result:", "error" if res.is_error else "ok")
"""


def _debug(msg: str):
    print(f"[auto-update] {msg}", file=sys.stderr, flush=True)


def enabled() -> bool:
    return os.environ.get("PAPER_REVIEW_AUTO_UPDATE", "1") not in ("0", "false", "no")


def supervised() -> bool:
    """True when something will restart the server after it exits."""
    if os.environ.get("PAPER_REVIEW_SUPERVISED") == "1":
        return True
    return os.environ.get("XPC_SERVICE_NAME", "").startswith("com.paperreview")


# ---------------------------------------------------------------------------
# State (what was checked, what failed) — kept outside the repo.
# ---------------------------------------------------------------------------
def _load_state() -> dict:
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except Exception:
        return {}


def _save_state(state: dict) -> None:
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f, indent=2)
    os.replace(tmp, STATE_FILE)


# ---------------------------------------------------------------------------
# Python packages
# ---------------------------------------------------------------------------
def installed_version(pkg: str) -> str | None:
    try:
        return metadata.version(pkg)
    except metadata.PackageNotFoundError:
        return None


def latest_version(pkg: str) -> str | None:
    with urllib.request.urlopen(f"https://pypi.org/pypi/{pkg}/json", timeout=20) as r:
        return json.load(r)["info"]["version"]


def _newer(a: str, b: str) -> bool:
    from packaging.version import Version
    return Version(a) > Version(b)


def _pip(*args: str, timeout: int = 900) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "pip", *args, "--disable-pip-version-check"],
        capture_output=True, text=True, timeout=timeout,
    )


def _pip_problems() -> set[str]:
    out = _pip("check", timeout=120)
    if out.returncode == 0:
        return set()
    return {l.strip() for l in out.stdout.splitlines() if l.strip()}


def smoke_test() -> tuple[bool, str]:
    try:
        r = subprocess.run(
            [sys.executable, "-c", _SMOKE_TEST],
            capture_output=True, text=True, timeout=300,
            cwd=os.path.expanduser("~"),
        )
    except subprocess.TimeoutExpired:
        return False, "smoke test timed out"
    tail = (r.stdout + r.stderr).strip().splitlines()[-3:]
    return r.returncode == 0, " | ".join(tail)


def pending_packages(state: dict) -> list[tuple[str, str, str]]:
    """(pkg, installed, latest) for packages with a usable newer release."""
    out = []
    for pkg in PACKAGES:
        cur = installed_version(pkg)
        if not cur:
            continue
        try:
            latest = latest_version(pkg)
        except Exception as e:
            _debug(f"{pkg}: PyPI check failed: {e}")
            continue
        if not latest or not _newer(latest, cur):
            continue
        if latest in state.get("bad_versions", {}).get(pkg, []):
            continue  # failed its smoke test before; wait for the next one
        out.append((pkg, cur, latest))
    return out


def apply_package_updates(pending: list[tuple[str, str, str]], state: dict) -> list[str]:
    """Upgrade each package, keeping it only if the smoke test passes.

    Returns the list of packages that were upgraded successfully.
    """
    upgraded = []
    baseline = _pip_problems()
    for pkg, cur, latest in pending:
        _debug(f"{pkg}: upgrading {cur} -> {latest}")
        r = _pip("install", "-q", f"{pkg}=={latest}")
        ok, detail = (r.returncode == 0), (r.stderr.strip().splitlines() or [""])[-1]
        if ok:
            ok, detail = smoke_test()
        if ok:
            new_problems = _pip_problems() - baseline
            if new_problems:
                ok, detail = False, "pip check: " + "; ".join(sorted(new_problems))[:300]
        if ok:
            _debug(f"{pkg}: {latest} passed the smoke test")
            upgraded.append(f"{pkg} {cur} -> {latest}")
            continue
        _debug(f"{pkg}: {latest} FAILED ({detail}); rolling back to {cur}")
        _pip("install", "-q", f"{pkg}=={cur}")
        state.setdefault("bad_versions", {}).setdefault(pkg, []).append(latest)
        state.setdefault("history", []).append(
            {"at": datetime.now().isoformat(timespec="seconds"),
             "pkg": pkg, "version": latest, "result": f"rolled back: {detail}"}
        )
    for u in upgraded:
        state.setdefault("history", []).append(
            {"at": datetime.now().isoformat(timespec="seconds"), "result": f"upgraded {u}"}
        )
    state["history"] = state.get("history", [])[-50:]
    return upgraded


# ---------------------------------------------------------------------------
# CLIs
# ---------------------------------------------------------------------------
def _find(name: str, extra: list[str]) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    for p in extra:
        p = os.path.expanduser(p)
        if os.access(p, os.X_OK):
            return p
    return None


async def update_cli(name: str, path: str) -> str:
    env = dict(os.environ)
    # The claude CLI is an npm package: its `update` needs node, which lives
    # next to it in the nvm bin dir (not on the launchd PATH by default).
    env["PATH"] = f"{os.path.dirname(path)}:{os.path.expanduser('~/.local/bin')}:{env.get('PATH', '')}"
    proc = await asyncio.create_subprocess_exec(
        path, "update",
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        env=env,
        cwd=os.path.expanduser("~"),
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=600)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return "timed out"
    text = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]|\r", "", out.decode(errors="replace"))
    lines = [l for l in text.splitlines() if l.strip()]
    return f"exit {proc.returncode}: {lines[-1].strip() if lines else '(no output)'}"


# ---------------------------------------------------------------------------
# The in-server loop
# ---------------------------------------------------------------------------
class AutoUpdater:
    def __init__(self, router, kernel_manager=None):
        self.router = router
        self.kernel_manager = kernel_manager
        self.status: dict = {"enabled": enabled(), "supervised": supervised()}
        self._task: asyncio.Task | None = None
        self._last_check = 0.0
        self._pending: list[tuple[str, str, str]] = []

    def start(self) -> None:
        if not enabled():
            _debug("disabled (PAPER_REVIEW_AUTO_UPDATE=0)")
            return
        if self._task is None or self._task.done():
            self._task = asyncio.ensure_future(self._loop())

    def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()

    def _clis(self) -> dict[str, str]:
        clis = {}
        claude = self.router.claude._find_claude_cli()
        if claude:
            clis["claude"] = claude
        codex = _find("codex", ["~/.local/bin/codex"])
        if codex:
            clis["codex"] = codex
        from .antigravity_bridge import find_agy
        agy = find_agy()
        if agy:
            clis["agy"] = agy
        return clis

    def _invalidate_model_caches(self) -> None:
        for b in (self.router.claude, self.router._codex, self.router._antigravity):
            if b is not None and hasattr(b, "_models_cache_ts"):
                b._models_cache_ts = 0.0

    def _streaming(self) -> bool:
        for b in (self.router.claude, self.router._codex, self.router._antigravity):
            if b is None:
                continue
            if any(not s.done for s in getattr(b, "_streams", {}).values()):
                return True
        return False

    def _kernels_running(self) -> int:
        try:
            return len(list(self.kernel_manager.list_kernel_ids())) if self.kernel_manager else 0
        except Exception:
            return 0

    def _safe_to_restart(self) -> tuple[bool, str]:
        if self._streaming():
            return False, "a chat is streaming"
        kernels = self._kernels_running()
        if kernels and datetime.now().hour not in SAFE_RESTART_HOURS:
            return False, f"{kernels} notebook kernel(s) running; waiting for 3-5am"
        return True, ""

    async def _check(self) -> None:
        results = {}
        for name, path in self._clis().items():
            try:
                results[name] = await update_cli(name, path)
            except Exception as e:
                results[name] = f"failed: {e}"
            _debug(f"{name} update: {results[name]}")
        self._invalidate_model_caches()
        state = _load_state()
        loop = asyncio.get_running_loop()
        self._pending = await loop.run_in_executor(None, pending_packages, state)
        self.status.update({
            "last_check": datetime.now().isoformat(timespec="seconds"),
            "clis": results,
            "pending_sdk_updates": [f"{p} {c} -> {l}" for p, c, l in self._pending],
            "installed": {p: installed_version(p) for p in PACKAGES},
        })
        if self._pending:
            _debug("SDK updates available: " + ", ".join(self.status["pending_sdk_updates"]))

    async def _maybe_apply(self) -> None:
        if not self._pending:
            return
        if not supervised():
            self.status["note"] = (
                "SDK updates are pending but the server isn't supervised, so it "
                "won't restart itself. Restart it to apply them."
            )
            return
        ok, why = self._safe_to_restart()
        if not ok:
            self.status["note"] = f"SDK updates waiting: {why}"
            return
        state = _load_state()
        loop = asyncio.get_running_loop()
        upgraded = await loop.run_in_executor(
            None, apply_package_updates, self._pending, state
        )
        _save_state(state)
        self._pending = []
        if not upgraded:
            self.status["note"] = "SDK update failed its smoke test and was rolled back"
            return
        # Re-check right before restarting: a chat may have started meanwhile.
        while self._streaming():
            await asyncio.sleep(30)
        _debug(f"Restarting server to load {', '.join(upgraded)}")
        os.kill(os.getpid(), signal.SIGTERM)

    async def _loop(self) -> None:
        await asyncio.sleep(20)  # let the server finish starting
        while True:
            try:
                if time.monotonic() - self._last_check >= CHECK_INTERVAL_S or not self._last_check:
                    self._last_check = time.monotonic()
                    await self._check()
                await self._maybe_apply()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                _debug(f"error: {type(e).__name__}: {e}")
            await asyncio.sleep(TICK_S)


def main() -> int:
    """Apply pending SDK updates now (no restart). Used by hand or by setup."""
    state = _load_state()
    pending = pending_packages(state)
    if not pending:
        print("All SDKs are up to date:", {p: installed_version(p) for p in PACKAGES})
        return 0
    upgraded = apply_package_updates(pending, state)
    _save_state(state)
    print("Upgraded:", upgraded or "nothing (rolled back)")
    print("Restart the server to load the new versions.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
