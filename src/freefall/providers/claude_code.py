"""The user's own Claude Code (`claude-code:haiku`), as they signed in to it.

For the user's own use of their own plan, like `chatgpt:` with Codex. Off
unless their config names it. Freefall never installs it, never reads its
sign-in and gives it no tools, settings or project: it gets text and gives text
back. Starting it takes some seconds, so one is started ahead when the user
begins to talk (`get_ready`); each does one reply and ends.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from collections.abc import AsyncIterator, Sequence
from contextlib import suppress
from pathlib import Path

from .base import Frame, Message, PlanUsedUp, ProviderError, StreamTiming
from .chatgpt import _candidate_dirs, child_env, trusted_executable

SPARE_S = 600.0
FIRST_S = 40.0
LINE_LIMIT = 8 * 1024 * 1024  # a line of its output holds a whole message

_SPARE: dict[tuple, tuple[asyncio.subprocess.Process, float, asyncio.AbstractEventLoop]] = {}


def find_claude() -> str | None:
    return next((ok for d in _candidate_dirs(Path.home()) if (ok := trusted_executable(Path(d) / "claude"))), None)


def _end(p) -> None:
    with suppress(ProcessLookupError, RuntimeError):
        p.kill()


class ClaudeCodeProvider:
    supports_images = True
    supports_audio_in = False
    coordinate_space = "pixels"

    def __init__(self, model: str, workdir: str, argv: list[str] | None = None):
        self.model = model
        self.name = f"claude-code:{model}"
        self.workdir = workdir
        self.argv = argv
        self.timing = StreamTiming()

    async def _start(self, system: str):
        argv = self.argv or [await asyncio.to_thread(find_claude) or ""]
        if not argv[0]:
            raise ProviderError("Claude Code was not found on this Mac.")
        Path(self.workdir).mkdir(mode=0o700, parents=True, exist_ok=True)
        # Without an API key in its surroundings it uses the user's sign-in.
        return await asyncio.create_subprocess_exec(
            *argv, "-p", "--verbose", "--model", self.model, "--effort", "low", "--tools", "", "--setting-sources", "",
            "--strict-mcp-config", "--no-session-persistence", "--include-partial-messages", "--system-prompt", system,
            "--input-format", "stream-json", "--output-format", "stream-json",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            env=child_env(argv[0]), cwd=self.workdir, limit=LINE_LIMIT,
        )

    async def get_ready(self, instructions: str) -> None:
        key = (self.model, instructions)
        had = _SPARE.get(key)
        if had and had[0].returncode is None and time.monotonic() - had[1] < SPARE_S and had[2] is asyncio.get_running_loop():
            return
        if had:
            _end(had[0])
        _SPARE[key] = (await self._start(instructions), time.monotonic(), asyncio.get_running_loop())

    async def stream(self, messages: list[Message], *, images: Sequence[Frame] = (), tools=(), max_tokens: int = 800) -> AsyncIterator[str]:
        self.timing = StreamTiming()
        system = "\n\n".join(m.content for m in messages if m.role == "system")
        content: list[dict] = [
            {"type": "image", "source": {"type": "base64", "media_type": f.data_url()[5:].split(";")[0], "data": f.data_url().split(",", 1)[1]}}
            for f in images
        ]
        content.append({"type": "text", "text": "\n\n".join(m.content for m in messages if m.role != "system")})
        await self.get_ready(system)
        p = _SPARE.pop((self.model, system))[0]
        try:
            p.stdin.write((json.dumps({"type": "user", "message": {"role": "user", "content": content}}) + "\n").encode())
            await p.stdin.drain()
            wrote = False
            while True:
                async with asyncio.timeout(FIRST_S):
                    raw = await p.stdout.readline()
                if not raw:
                    raise ProviderError("Claude Code stopped before the reply was complete.")
                try:
                    e = json.loads(raw)
                except ValueError:
                    continue
                if e.get("type") == "stream_event":
                    delta = (e.get("event") or {}).get("delta") or {}
                    if delta.get("type") == "text_delta" and delta.get("text"):
                        wrote = True
                        self.timing.mark_token()
                        yield delta["text"]
                elif e.get("type") == "result":
                    text = str(e.get("result") or "")
                    if e.get("is_error"):
                        used_up = "limit" in text.lower()
                        raise (PlanUsedUp if used_up else ProviderError)(f"Claude Code error: {text[:200]}")
                    if text and not wrote:
                        yield text
                    use = e.get("usage") or {}
                    self.timing.input_tokens = sum(use.get(k) or 0 for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
                    self.timing.output_tokens = use.get("output_tokens")
                    self.timing.mark_done()
                    return
        except TimeoutError as exc:
            raise ProviderError("Claude Code did not answer in time.") from exc
        except (BrokenPipeError, ConnectionResetError, ValueError) as exc:
            raise ProviderError("Claude Code stopped.") from exc
        finally:
            _end(p)


def create(model: str, config) -> ClaudeCodeProvider:
    return ClaudeCodeProvider(model, os.path.join(config.data_dir, "claude-workdir"))
