"""Bridge to Google's Antigravity CLI (``agy``) for Gemini models.

Mirrors the public interface of ClaudeBridge / CodexBridge so the same
handlers and event protocol work for all providers. Sessions share the same
on-disk JSON format; the resume id lives in ``antigravity_conversation_id``.

Each user message runs one headless ``agy -p`` process with
``--output-format stream-json`` and resumes the previous turn with
``--conversation <id>``. agy keeps the conversation history itself, so no
long-lived process is needed between turns.

Keeping current: models are discovered live with ``agy models`` (cached
30 min), and the CLI itself is kept updated by ``updater.py`` (``agy update``
at startup and every few hours).
"""

import asyncio
import json
import logging
import os
import re
import shutil
import sys
import time
from typing import AsyncIterator

from .claude_bridge import (
    PAPER_REVIEW_SYSTEM_PROMPT,
    SessionInfo,
    SessionStream,
    save_attachments,
)

logger = logging.getLogger(__name__)


def _debug(msg: str):
    print(f"[antigravity-bridge] {msg}", file=sys.stderr, flush=True)


def find_agy() -> str | None:
    """Locate the agy binary.

    The launchd agent's PATH doesn't include ~/.local/bin (where Google's
    installer puts it), so check there explicitly. ``AGY_PATH`` overrides.
    """
    override = os.environ.get("AGY_PATH")
    if override and os.access(override, os.X_OK):
        return override
    found = shutil.which("agy")
    if found:
        return found
    default = os.path.expanduser("~/.local/bin/agy")
    if os.access(default, os.X_OK):
        return default
    return None


def antigravity_available() -> bool:
    return find_agy() is not None


def is_antigravity_model(model: str | None) -> bool:
    """Gemini models (incl. the Orchestrator) are served through agy.

    agy also offers Claude models, but we deliberately don't surface those:
    Claude has its own native bridge, and the ids would collide.
    """
    return bool(model) and model.lower().startswith("gemini-")


# Effort suffixes agy appends to model slugs ("gemini-4-neon-high").
_EFFORT_ORDER = ["low", "medium", "high", "xhigh", "max"]
_MODEL_LINE_RE = re.compile(r"^(\S+)\s+(.+?)\s*$")
_GEMINI_VERSION_RE = re.compile(r"^gemini-(\d+(?:\.\d+)*)-(.+)$")

# Shown only if `agy models` fails and we have nothing cached.
_FALLBACK_MODELS = [
    {"id": "gemini-4-neon", "name": "Gemini 4 Neon", "tier": "gemini",
     "efforts": ["low", "medium", "high", "xhigh"]},
    {"id": "gemini-4-carbon", "name": "Gemini 4 Carbon", "tier": "gemini",
     "efforts": ["low", "medium", "high"]},
    {"id": "gemini-4-hydrogen", "name": "Gemini 4 Hydrogen", "tier": "gemini",
     "efforts": ["low", "medium", "high", "xhigh"]},
]

# agy tool names -> the short chip labels the UI already uses for Claude.
_TOOL_LABELS = {
    "run_command": "Bash",
    "send_command_input": "Bash",
    "command_status": "Bash",
    "view_file": "Read",
    "read_file": "Read",
    "write_to_file": "Write",
    "write_file": "Write",
    "edit_file": "Edit",
    "replace_file_content": "Edit",
    "multi_replace_file_content": "Edit",
    "sed_file": "Edit",
    "notebook_edit": "NotebookEdit",
    "notebook_execution": "NotebookRun",
    "grep_search": "Grep",
    "find_by_name": "Glob",
    "list_dir": "LS",
    "search_web": "WebSearch",
    "read_url_content": "WebFetch",
    "generate_image": "ImageGen",
}


def parse_models_output(text: str) -> list[dict]:
    """Parse ``agy models`` output into dropdown entries.

    Each line is ``<slug><whitespace><Display Name>``, with one line per
    model *and effort*, e.g.::

        gemini-4-neon-high      Gemini 4 Neon (High)
        gemini-4-neon-xhigh     Gemini 4 Neon (XHigh)
        gemini-pro-orchestrator Orchestrator (Carbon)

    Effort variants are folded into one entry per base model with an
    ``efforts`` list (weakest first), matching the other providers. Order of
    first appearance is kept, so agy's default (Neon) leads.
    """
    by_id: dict[str, dict] = {}
    order: list[str] = []
    for raw in text.splitlines():
        m = _MODEL_LINE_RE.match(raw.strip())
        if not m:
            continue
        slug, display = m.group(1), m.group(2)
        if not slug.startswith("gemini-"):
            continue  # skips headers ("Fetching...") and agy's Claude models
        base, effort, name = slug, None, display
        for e in _EFFORT_ORDER:
            if slug.endswith("-" + e):
                base, effort = slug[: -len(e) - 1], e
                name = re.sub(r"\s*\([^)]*\)\s*$", "", display)
                break
        entry = by_id.get(base)
        if entry is None:
            entry = {"id": base, "name": name, "tier": "gemini", "efforts": []}
            by_id[base] = entry
            order.append(base)
        if effort and effort not in entry["efforts"]:
            entry["efforts"].append(effort)
    for entry in by_id.values():
        entry["efforts"].sort(key=_EFFORT_ORDER.index)
    return latest_per_family([by_id[i] for i in order])


def _family_version(model_id: str) -> tuple[str, tuple[int, ...]]:
    """``gemini-4-neon`` -> ("neon", (4,)); ``gemini-3.8-flash`` -> ("flash", (3, 8)).

    Ids without a version (the Orchestrators) are their own family.
    """
    m = _GEMINI_VERSION_RE.match(model_id)
    if not m:
        return model_id, ()
    return m.group(2), tuple(int(p) for p in m.group(1).split("."))


def latest_per_family(models: list[dict]) -> list[dict]:
    """Keep only the newest version in each family, preserving order.

    Same policy as Claude and GPT: when gemini-4.1-neon ships it replaces
    gemini-4-neon in the dropdown automatically.
    """
    best: dict[str, tuple[tuple[int, ...], str]] = {}
    for m in models:
        fam, ver = _family_version(m["id"])
        pad = (ver + (0, 0, 0))[:3]
        if fam not in best or pad > best[fam][0]:
            best[fam] = (pad, m["id"])
    keep = {mid for _, mid in best.values()}
    return [m for m in models if m["id"] in keep]


class AntigravityBridge:
    """Runs Gemini models through the headless Antigravity CLI."""

    _MODEL_CACHE_TTL_S = 1800

    def __init__(self, data_dir: str, server_root: str | None = None):
        if not antigravity_available():
            raise RuntimeError(
                "Antigravity CLI (agy) not found. Install with: "
                "curl -fsSL https://antigravity.google/cli/install.sh | bash"
            )
        self.data_dir = data_dir
        self.server_root = server_root or os.path.expanduser("~")
        self.sessions_dir = os.path.join(data_dir, "sessions")
        os.makedirs(self.sessions_dir, exist_ok=True)
        self.reviews_dir = os.path.join(data_dir, "reviews")
        os.makedirs(self.reviews_dir, exist_ok=True)

        self._procs: dict[str, asyncio.subprocess.Process] = {}
        self._streams: dict[str, SessionStream] = {}
        self._stream_tasks: dict[str, asyncio.Task] = {}

        self._models_cache: list[dict] | None = None
        self._models_cache_ts: float = 0.0
        self._models_cache_lock = asyncio.Lock()

    # ------------------------------------------------------------------
    # Subprocess helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _env() -> dict:
        env = dict(os.environ)
        local_bin = os.path.expanduser("~/.local/bin")
        if local_bin not in env.get("PATH", "").split(":"):
            env["PATH"] = f"{local_bin}:{env.get('PATH', '')}"
        return env

    async def _run_agy(self, *args: str, timeout: float = 120) -> tuple[int, str, str]:
        agy = find_agy()
        if not agy:
            raise RuntimeError("agy not found")
        proc = await asyncio.create_subprocess_exec(
            agy, *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=self.reviews_dir,
            env=self._env(),
        )
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise
        return proc.returncode or 0, out.decode(errors="replace"), err.decode(errors="replace")

    # ------------------------------------------------------------------
    # Model list
    # ------------------------------------------------------------------
    async def list_models(self) -> list[dict]:
        """Live Gemini model list from `agy models`, cached for 30 min."""
        async with self._models_cache_lock:
            now = time.monotonic()
            if (
                self._models_cache is not None
                and now - self._models_cache_ts < self._MODEL_CACHE_TTL_S
            ):
                return self._models_cache
            try:
                code, out, err = await self._run_agy("models", timeout=60)
                models = parse_models_output(out)
                if code != 0 or not models:
                    raise RuntimeError(
                        f"agy models exit {code}: {(err or out).strip()[:200]}"
                    )
                self._models_cache = models
                self._models_cache_ts = now
                return models
            except Exception as e:
                _debug(f"  Failed to fetch live model list: {e}")
                if self._models_cache is not None:
                    return self._models_cache
                return [dict(m) for m in _FALLBACK_MODELS]

    # ------------------------------------------------------------------
    # Session JSON I/O (same format as the other bridges)
    # ------------------------------------------------------------------
    def _get_session_path(self, session_id: str) -> str:
        return os.path.join(self.sessions_dir, f"{session_id}.json")

    def get_session(self, session_id: str) -> SessionInfo | None:
        path = self._get_session_path(session_id)
        if not os.path.exists(path):
            return None
        with open(path) as f:
            data = json.load(f)
        valid = set(SessionInfo.__dataclass_fields__.keys())
        return SessionInfo(**{k: v for k, v in data.items() if k in valid})

    def _save_session(self, session: SessionInfo):
        path = self._get_session_path(session.session_id)
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(session.__dict__, f, indent=2)
        os.replace(tmp, path)

    def _build_system_prompt(self, session: SessionInfo) -> str:
        prompt = session.system_prompt or PAPER_REVIEW_SYSTEM_PROMPT.format(
            reviews_dir=self.reviews_dir
        )
        if session.paper_title:
            prompt = f"PAPER UNDER REVIEW: {session.paper_title}\n\n{prompt}"
        return prompt

    def _build_prompt(
        self, session: SessionInfo, message: str,
        attachments: list[dict] | None, first_turn: bool,
    ) -> str:
        """agy has no system-prompt flag, so the reviewer instructions are
        sent at the top of the first turn of each conversation. Pasted images
        are passed as file paths, which agy opens with its file-reading tool."""
        parts = []
        if first_turn:
            parts.append(
                "<instructions>\n" + self._build_system_prompt(session)
                + "\n</instructions>"
            )
        parts.append(message)
        if attachments:
            paths = "\n".join(f"- {a['path']}" for a in attachments)
            parts.append(
                "The user attached the following image(s); open each one "
                f"to see it:\n{paths}"
            )
        return "\n\n".join(parts)

    # ------------------------------------------------------------------
    # Background-stream API (same surface as the other bridges)
    # ------------------------------------------------------------------
    async def start_message(
        self,
        session_id: str,
        message: str,
        model: str | None = None,
        images: list[dict] | None = None,
        effort: str | None = None,
    ) -> None:
        existing = self._streams.get(session_id)
        if existing and not existing.done:
            raise RuntimeError("Session already has an active stream")

        session = self.get_session(session_id)
        if not session:
            raise ValueError(f"Session {session_id} not found")

        attachments = save_attachments(self.reviews_dir, session_id, images)
        if model:
            session.model = model
        if effort:
            session.effort = effort
        user_msg: dict = {"role": "user", "content": message}
        if attachments:
            user_msg["attachments"] = [
                {"rel_path": a["rel_path"], "media_type": a["media_type"]}
                for a in attachments
            ]
        session.messages.append(user_msg)
        self._save_session(session)

        stream = SessionStream()
        self._streams[session_id] = stream
        self._stream_tasks[session_id] = asyncio.create_task(
            self._run_stream_task(session_id, message, stream, attachments)
        )

    async def subscribe(self, session_id: str, from_index: int = 0) -> AsyncIterator[dict]:
        stream = self._streams.get(session_id)
        if not stream:
            return
        async for event in stream.subscribe(from_index):
            yield event

    def get_stream_status(self, session_id: str) -> dict:
        stream = self._streams.get(session_id)
        if not stream:
            return {"active": False, "event_count": 0}
        return {
            "active": not stream.done,
            "event_count": len(stream.events),
            "accumulated_text": stream.accumulated_text,
            "active_tools": stream.active_tools,
        }

    async def _kill_proc(self, session_id: str) -> bool:
        proc = self._procs.pop(session_id, None)
        if proc is None or proc.returncode is not None:
            return False
        try:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), timeout=5)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
        except ProcessLookupError:
            pass
        return True

    async def cancel_session(self, session_id: str) -> bool:
        _debug(f"  Cancelling session {session_id}")
        acted = await self._kill_proc(session_id)
        task = self._stream_tasks.pop(session_id, None)
        if task and not task.done():
            task.cancel()
            try:
                await asyncio.wait_for(task, timeout=2.0)
            except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                pass
            acted = True
        stream = self._streams.get(session_id)
        if stream and not stream.done:
            await stream.finish()
            acted = True
        return acted

    async def forget_session(self, session_id: str) -> None:
        """Drop in-memory state for a deleted session."""
        await self._kill_proc(session_id)
        task = self._stream_tasks.pop(session_id, None)
        if task and not task.done():
            task.cancel()
        self._streams.pop(session_id, None)

    async def shutdown(self) -> None:
        for task in self._stream_tasks.values():
            if not task.done():
                task.cancel()
        ids = list(self._procs.keys())
        for sid in ids:
            await self._kill_proc(sid)
        self._stream_tasks.clear()
        self._streams.clear()
        _debug(f"Shut down {len(ids)} agy processes")

    # ------------------------------------------------------------------
    # One turn
    # ------------------------------------------------------------------
    def _agy_args(self, session: SessionInfo, prompt: str, resume: bool) -> list[str]:
        args = [
            "-p", prompt,
            "--output-format", "stream-json",
            "--model", session.model,
            # Same trust level as the Claude bridge (bypassPermissions): the
            # agent writes and runs notebooks in reviews_dir unattended.
            "--dangerously-skip-permissions",
            "--disable-slash-commands",
        ]
        efforts = []
        for m in (self._models_cache or _FALLBACK_MODELS):
            if m["id"] == session.model:
                efforts = m.get("efforts") or []
        if session.effort and session.effort in efforts:
            args += ["--effort", session.effort]
        if resume and session.antigravity_conversation_id:
            args += ["--conversation", session.antigravity_conversation_id]
        return args

    async def _run_turn(
        self, session_id: str, args: list[str], stream: SessionStream,
    ) -> dict:
        """Run one agy process, forwarding events. Returns a summary dict."""
        agy = find_agy()
        if not agy:
            raise RuntimeError("Antigravity CLI (agy) not found")
        proc = await asyncio.create_subprocess_exec(
            agy, *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=self.reviews_dir,
            env=self._env(),
            # Tool outputs (e.g. notebook JSON) can make single NDJSON lines
            # far larger than asyncio's 64 KB default.
            limit=100 * 1024 * 1024,
        )
        self._procs[session_id] = proc

        stderr_chunks: list[bytes] = []

        async def _drain_stderr():
            assert proc.stderr is not None
            while True:
                chunk = await proc.stderr.read(65536)
                if not chunk:
                    break
                stderr_chunks.append(chunk)

        stderr_task = asyncio.ensure_future(_drain_stderr())
        summary = {"text": "", "conversation_id": None, "result": None}
        open_tools: set[int] = set()
        try:
            assert proc.stdout is not None
            async for raw in proc.stdout:
                line = raw.decode(errors="replace").strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                kind = ev.get("event")
                if kind == "init":
                    summary["conversation_id"] = ev.get("conversation_id")
                elif kind == "step_update":
                    st = ev.get("step_update") or {}
                    summary["conversation_id"] = st.get("conversation_id") or summary["conversation_id"]
                    stype = st.get("step_type")
                    if stype == "agent_response":
                        delta = st.get("text_delta") or ""
                        if delta:
                            summary["text"] += delta
                            await stream.put({"type": "text", "text": delta})
                    elif stype == "tool":
                        idx = st.get("step_index")
                        info = st.get("tool_info") or {}
                        name = st.get("tool_name") or info.get("name") or "Tool"
                        if idx not in open_tools and st.get("state") == "ACTIVE":
                            open_tools.add(idx)
                            await stream.put({
                                "type": "tool_use",
                                "tool": _TOOL_LABELS.get(name, name),
                                "input": info.get("parameters") or {},
                            })
                        elif st.get("state") == "DONE":
                            if idx not in open_tools:
                                await stream.put({
                                    "type": "tool_use",
                                    "tool": _TOOL_LABELS.get(name, name),
                                    "input": info.get("parameters") or {},
                                })
                            open_tools.discard(idx)
                            await stream.put({"type": "tool_result"})
                elif kind == "result":
                    summary["result"] = ev.get("result") or {}
                    summary["conversation_id"] = (
                        summary["result"].get("conversation_id") or summary["conversation_id"]
                    )
            await proc.wait()
        finally:
            await stderr_task
            if self._procs.get(session_id) is proc:
                self._procs.pop(session_id, None)
        summary["returncode"] = proc.returncode
        summary["stderr"] = b"".join(stderr_chunks).decode(errors="replace").strip()
        return summary

    @staticmethod
    def _error_message(summary: dict) -> str:
        res = summary.get("result") or {}
        msg = res.get("error") or ""
        if not msg:
            lines = [l for l in summary.get("stderr", "").splitlines() if l.strip()]
            msg = lines[-1] if lines else ""
        if "authentication required" in msg.lower():
            msg += " — run `agy` in a terminal once and sign in with Google."
        return msg or f"agy exited with code {summary.get('returncode')}"

    async def _run_stream_task(
        self,
        session_id: str,
        message: str,
        stream: SessionStream,
        attachments: list[dict] | None = None,
    ) -> None:
        start = time.monotonic()
        summary: dict = {"text": ""}
        try:
            session = self.get_session(session_id)
            if not session:
                await stream.put({"type": "error", "error": "Session not found"})
                return
            if self._models_cache is None:
                # Needed to validate the effort for this model.
                await self.list_models()

            resume = bool(session.antigravity_conversation_id)
            prompt = self._build_prompt(session, message, attachments, first_turn=not resume)
            summary = await self._run_turn(
                session_id, self._agy_args(session, prompt, resume), stream
            )
            status = (summary.get("result") or {}).get("status")

            if resume and status != "SUCCESS" and not summary["text"]:
                # The saved conversation may be gone (deleted / other machine).
                _debug(f"  Resume failed ({self._error_message(summary)}); starting fresh")
                session.antigravity_conversation_id = None
                prompt = self._build_prompt(session, message, attachments, first_turn=True)
                summary = await self._run_turn(
                    session_id, self._agy_args(session, prompt, False), stream
                )
                status = (summary.get("result") or {}).get("status")

            session = self.get_session(session_id) or session
            if summary.get("conversation_id"):
                session.antigravity_conversation_id = summary["conversation_id"]
            if summary["text"]:
                session.messages.append({"role": "assistant", "content": summary["text"]})
            self._save_session(session)

            if status != "SUCCESS" and not summary["text"]:
                await stream.put({"type": "error", "error": self._error_message(summary)})
                return
            await stream.put({
                "type": "done",
                "session_id": summary.get("conversation_id"),
                "duration": int((time.monotonic() - start) * 1000),
            })

        except asyncio.CancelledError:
            _debug(f"  agy stream cancelled for {session_id}")
            await self._kill_proc(session_id)
            # The stream holds whatever text arrived before the cancel.
            partial = stream.accumulated_text
            if partial:
                try:
                    sess = self.get_session(session_id)
                    if sess:
                        sess.messages.append({"role": "assistant", "content": partial})
                        self._save_session(sess)
                except Exception:
                    pass
            await stream.put({"type": "done", "partial": True})

        except Exception as e:
            _debug(f"  Antigravity bridge error: {type(e).__name__}: {e}")
            logger.exception("Antigravity bridge error")
            await self._kill_proc(session_id)
            if stream.accumulated_text:
                await stream.put({"type": "done", "partial": True})
            else:
                await stream.put({"type": "error", "error": str(e)})

        finally:
            await stream.finish()
            self._stream_tasks.pop(session_id, None)

            async def _cleanup():
                await asyncio.sleep(60)
                self._streams.pop(session_id, None)

            asyncio.ensure_future(_cleanup())
