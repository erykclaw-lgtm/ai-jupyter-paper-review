"""On-device speech-to-text for the chat panel's Voice button.

The browser records audio and POSTs a WAV here; we transcribe it with macOS's
SpeechAnalyzer through a tiny Swift helper (native/transcribe.swift), compiled
on first use and cached. Audio never leaves the Mac.
"""

import asyncio
import hashlib
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

_SRC = Path(__file__).parent / "native" / "transcribe.swift"
_CACHE = Path.home() / "Library" / "Caches" / "paper-review"
_build_lock = asyncio.Lock()


class TranscribeError(Exception):
    pass


def available() -> bool:
    return sys.platform == "darwin" and shutil.which("xcrun") is not None


async def _helper() -> Path:
    digest = hashlib.sha1(_SRC.read_bytes()).hexdigest()[:12]
    exe = _CACHE / f"transcribe-{digest}"
    if exe.exists():
        return exe
    async with _build_lock:
        if exe.exists():
            return exe
        _CACHE.mkdir(parents=True, exist_ok=True)
        tmp = exe.with_suffix(".building")
        proc = await asyncio.create_subprocess_exec(
            "xcrun", "swiftc", "-O", "-parse-as-library", str(_SRC), "-o", str(tmp),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        _, err = await proc.communicate()
        if proc.returncode != 0:
            raise TranscribeError(
                "Couldn't build the transcription helper (needs macOS 26 and Xcode tools): "
                + err.decode(errors="replace")[-400:]
            )
        os.replace(tmp, exe)
        for old in _CACHE.glob("transcribe-*"):
            if old != exe:
                old.unlink(missing_ok=True)
        return exe


async def transcribe(audio: bytes, locale: str = "en-US", suffix: str = ".wav") -> str:
    if not available():
        raise TranscribeError("On-device transcription is only available on macOS.")
    exe = await _helper()
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as f:
        f.write(audio)
        path = f.name
    try:
        proc = await asyncio.create_subprocess_exec(
            str(exe), path, locale,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout=180)
        except asyncio.TimeoutError:
            proc.kill()
            raise TranscribeError("Transcription timed out.")
    finally:
        os.unlink(path)
    try:
        result = json.loads(out.decode() or "{}")
    except json.JSONDecodeError:
        raise TranscribeError(err.decode(errors="replace")[-400:] or "Transcription failed.")
    if "error" in result:
        raise TranscribeError(result["error"])
    return result.get("text", "")
