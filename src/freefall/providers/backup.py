"""Goes on with another model when the chosen one can not answer: a plan that is
used up, a server that is down. Off unless the user's own config names one:

    backup = "openrouter:some/model, ollama:some-model"

They are asked in that order, and only before anything of a reply arrived: two
models never write one reply together. A model that said no rests for a while,
a used-up plan until it starts again, so a request does not wait for it twice.

An Ollama on another computer of the user is reached through their own ssh
(`[ollama] ssh = "me@my-pc"`, `ssh_key = "~/.ssh/key"`): its port stays closed
to the network, and the tunnel ends with the brain.
"""

from __future__ import annotations

import asyncio
import atexit
import json
import logging
import os
import socket
import subprocess
import time
from collections.abc import AsyncIterator, Sequence
from contextlib import suppress

import httpx

from ..config import Config, ConfigError, split_spec
from .base import Frame, Message, PlanUsedUp, ProviderError, ReplyCut, StreamTiming

log = logging.getLogger(__name__)

REST_S = 60.0
REFUSED_REST_S = 600.0  # no key, no credit: that takes the user
PLAN_REST_S = 1800.0  # a plan is asked again after this at the latest
TUNNEL_S = 6.0
WARM_FOR = "30m"
# Ollama cuts a longer text without a word, and starts at 4096.
WINDOW = 16384

_REST: dict[str, float] = {}
_MADE: dict[str, object] = {}
_TUNNELS: dict[tuple, tuple[subprocess.Popen, int]] = {}


def specs(cfg: Config) -> list[str]:
    return [cfg.provider, *(s for x in cfg.backup.split(",") if (s := x.strip()) and s != cfg.provider)]


def rest_of(exc: Exception) -> float:
    if isinstance(exc, PlanUsedUp):
        return min(max((exc.until or 0) - time.time(), REST_S), PLAN_REST_S)
    return REFUSED_REST_S if getattr(exc, "status", None) in (401, 402, 403) or isinstance(exc, ConfigError) else REST_S


def waiting(spec: str) -> bool:
    return _REST.get(spec, 0.0) > time.time()


def next_up(cfg: Config) -> str:
    """Who would be asked now."""
    names = specs(cfg)
    return next((s for s in names if not waiting(s)), names[0])


def _tunnel(host: str, key: str) -> int:
    """A port of this computer that leads to Ollama on `host`."""
    if (had := _TUNNELS.get((host, key))) and had[0].poll() is None:
        return had[1]
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    argv = ["/usr/bin/ssh", "-N", "-o", "BatchMode=yes", "-o", "ExitOnForwardFailure=yes", "-o", "ConnectTimeout=5",
            "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=2", "-L", f"127.0.0.1:{port}:127.0.0.1:11434"]
    if key:
        argv += ["-i", os.path.expanduser(key), "-o", "IdentitiesOnly=yes"]
    p = subprocess.Popen([*argv, "--", host], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    _TUNNELS[(host, key)] = (p, port)
    atexit.register(p.terminate)
    end = time.monotonic() + TUNNEL_S
    while time.monotonic() < end and p.poll() is None:
        with suppress(OSError), socket.create_connection(("127.0.0.1", port), 0.3):
            return port
        time.sleep(0.1)
    p.terminate()
    raise ProviderError("the computer with the backup model does not answer")


class OllamaChat:
    """Ollama by its own protocol: the OpenAI one can not set the window."""

    def __init__(self, model: str, base: str):
        self.model, self.base = model, base
        self.timing = StreamTiming()

    def body(self, messages: list[dict], max_tokens: int) -> dict:
        return {"model": self.model, "messages": messages, "think": False, "keep_alive": WARM_FOR,
                "options": {"num_ctx": WINDOW, "num_predict": max_tokens, "temperature": 0.2}}

    async def get_ready(self, instructions: str) -> None:
        """Loads the model (up to 15 s from the disk) and reads the fixed part ahead."""
        async with httpx.AsyncClient(timeout=60) as c:
            await c.post(self.base + "/api/chat", json=self.body([{"role": "system", "content": instructions}], 1) | {"stream": False})

    async def stream(self, messages, *, images=(), tools=(), max_tokens=800):
        self.timing = StreamTiming()
        out = [{"role": m.role, "content": m.content} for m in messages]
        if images:
            out[-1]["images"] = [f.data_url().split(",", 1)[1] for f in images]
        async with httpx.AsyncClient(timeout=httpx.Timeout(60, connect=5)) as c, c.stream("POST", self.base + "/api/chat", json=self.body(out, max_tokens)) as r:
            if r.status_code >= 400:
                raise ProviderError(f"HTTP {r.status_code} from Ollama: {(await r.aread())[:200].decode(errors='replace')}", status=r.status_code)
            async for line in r.aiter_lines():
                e = json.loads(line or "{}")
                if e.get("error"):
                    raise ProviderError(f"Ollama error: {str(e['error'])[:200]}")
                if text := (e.get("message") or {}).get("content"):
                    self.timing.mark_token()
                    yield text
                if e.get("done"):
                    self.timing.input_tokens, self.timing.output_tokens = e.get("prompt_eval_count"), e.get("eval_count")
                    self.timing.truncated = e.get("done_reason") == "length"
                    self.timing.mark_done()
                    return
        raise ProviderError("Ollama stopped before the reply was complete.")


async def _make(spec: str, cfg: Config):
    from . import get_provider

    if spec == cfg.provider:
        return get_provider(spec, cfg)
    vendor, model = split_spec(spec)
    if vendor == "ollama":
        host, key = str(cfg.ollama.get("ssh", "")), str(cfg.ollama.get("ssh_key", ""))
        if host:
            return OllamaChat(model, f"http://127.0.0.1:{await asyncio.to_thread(_tunnel, host, key)}")
        return OllamaChat(model, cfg.base_url("ollama").rstrip("/").removesuffix("/v1"))
    # Kept: a provider learns what its model accepts (OpenRouter, reasoning).
    if spec not in _MADE:
        p = get_provider(spec, cfg)
        if hasattr(p, "private"):
            p.private = True
        _MADE[spec] = p
    return _MADE[spec]


class BackupProvider:
    supports_images = True
    supports_audio_in = False
    coordinate_space = "pixels"
    plain = False
    live = False

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.name = cfg.provider
        self.used = cfg.provider  # who wrote the last reply
        self.timing = None

    async def get_ready(self, instructions: str) -> None:
        """The user starts to talk: whoever is next gets going. Only the fixed
        instructions are sent, nothing said or seen."""
        p = await self._one(next_up(self.cfg))
        if hasattr(p, "get_ready"):
            await p.get_ready(instructions)

    async def _one(self, spec: str):
        p = await _make(spec, self.cfg)
        for flag in ("plain", "live"):
            if hasattr(p, flag):
                setattr(p, flag, getattr(self, flag))
        return p

    async def stream(self, messages: list[Message], *, images: Sequence[Frame] = (), tools=(), max_tokens: int = 800) -> AsyncIterator[str]:
        names = specs(self.cfg)
        first: Exception | None = None
        for spec in [s for s in names if not waiting(s)] or names:
            wrote, reply = False, None
            try:
                p = await self._one(spec)
                self.timing, self.used = p.timing, spec
                reply = p.stream(messages, images=images, max_tokens=max_tokens)
                async for piece in reply:
                    if piece:
                        wrote = True
                    self.timing = p.timing
                    yield piece
                self.timing = p.timing
                _REST.pop(spec, None)
                return
            except (ProviderError, ConfigError, httpx.HTTPError, OSError) as exc:
                if wrote:
                    # What went out may have run: look at the screen again.
                    raise exc if isinstance(exc, ReplyCut) else ReplyCut(str(exc)) from exc
                if isinstance(exc, ReplyCut):
                    raise
                _REST[spec] = time.time() + rest_of(exc)
                log.warning("%s can not answer: %s", spec, type(exc).__name__)
                first = first or exc
            finally:
                if reply is not None and (close := getattr(reply, "aclose", None)):
                    await close()
        raise first if isinstance(first, ProviderError) else ProviderError("No model could answer.") from first
