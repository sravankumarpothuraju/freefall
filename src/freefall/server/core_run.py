"""Runs the general core (brain/core.py) for one request of an app session:
its steps go to the Mac app, its questions to the pill and the voice."""

from __future__ import annotations

import asyncio
import re
import time
import uuid
from contextlib import suppress

from .. import apps
from ..audio.stt import voice_stays_local
from ..brain.core import SYSTEM, Core, Outcome
from ..providers import chatgpt, get_provider
from ..providers.backup import BackupProvider, next_up
from ..providers.base import ReplyCut
from ..safety.acting import AgentActing, acting
from ..types import Message
from ..typed_text import remember as remember_typed
from .spoken import normalized

STEP_S = 25.0
ASK_S = 60
TASK_S = 900.0  # without the time a question waits for the user
NO_ANSWER = "No answer came, so I did not do it."
KEPT = 6  # earlier requests the model is told about
KEPT_S = 1800.0
# Money leaves the account: a click, never a voice.
MONEY = re.compile(r"\b(?:pay|buy|purchase|checkout|transfer|donate|subscribe|place (?:your )?order)\b", re.I)


def logged(step: str) -> str:
    """A step for the run log: the line and what kind of change it made. The
    words on the screen (messages, codes, values of fields) stay out."""
    line, arrow, result = step.partition(" -> ")
    if not arrow:
        line, arrow, result = "", "", step
    result = re.sub(r"(\d+ (?:new|gone)): .*", r"\1", result, flags=re.S)
    if not re.match(r"(?:press|menu|keys|open|window|type) |text (?:at )?\d|text after \d", line):  # the typed words are scrubbed by the log itself
        line = re.sub(r'"(?:[^"\\]|\\.)*"?', '"…"', line)
    return line + arrow + re.sub(r'"[^"]*"?', '"…"', result)


def act_only(what: str) -> str:
    """The question without the words of the user's text or list: 'Delete line
    2: "pay rent"' pays nothing, and the words are nobody's but theirs."""
    what = re.sub(r'^(Press ".*?") for ".*" in ', r"\1 in ", what, flags=re.S)
    return re.sub(r'^((?:Delete|Change) lines? \d+(?: to \d+)?): ".*"', r"\1", what, flags=re.S)


def real_now() -> float:
    """Seconds that also pass while the computer sleeps (time.monotonic stops then)."""
    clock = getattr(time, "CLOCK_BOOTTIME", None) or getattr(time, "CLOCK_MONOTONIC", None)  # Linux, macOS
    return time.clock_gettime(clock) if clock is not None else time.monotonic()


def wanted(s, *, user: bool, provider, mode) -> bool:
    """Requests of the user in Drive, on a client that has the core's hands:
    typed, spoken, or started again from the task list."""
    return bool(
        getattr(s.cfg, "core", True) and user and provider is None
        and (mode or s.mode) == "drive" and "core" in s.capabilities and not s.local and not s.target_app
    )


def planner(s):
    p = BackupProvider(s.cfg) if s.cfg.backup else get_provider(s.cfg.provider, s.cfg)
    if hasattr(p, "plain"):
        p.plain = True  # the lines are the reply itself
    if hasattr(p, "live"):
        p.live = True  # and each runs when it is whole
    return p


async def get_ready(s) -> None:
    """The user starts to talk: a provider that needs a second to get going
    does that now. It gets the fixed instructions, nothing said or seen."""
    with suppress(Exception):  # the request itself reports what is wrong
        p = planner(s)
        if hasattr(p, "get_ready"):
            await p.get_ready(SYSTEM)


def asking(s) -> bool:
    """The last request ended on a question the user has not answered yet."""
    return s.core_asked is not None and s.clock.now() - s.core_asked < KEPT_S


NAMED = frozenset(("row", "cell", "tab", "outline row", "list item", "image"))


def names_on(state: dict) -> str:
    """Names a request may use, for the speech model on this computer: those in
    the text around the caret, then controls and windows."""
    text = " ".join((state.get("text") or {}).get("lines") or ())
    found = re.findall(r"\b(?:[A-Z][a-z0-9]+(?:[A-Z][a-z0-9]*)+|[a-z][a-z0-9]*(?:[A-Z][a-z0-9]*)+)\b", text)
    found += [str(state.get("window") or "")]
    # Buttons and fields have ordinary words, which the model knows: "Home" on
    # a page made it read every long request twice.
    found += [str(e.get("name") or "") for e in state.get("elements") or () if e.get("role") in NAMED]
    short = (re.sub(r"\s+", " ", x).strip(" .,") for x in found)
    return ", ".join(list(dict.fromkeys(x for x in short if 2 < len(x) <= 40 and len(x.split()) <= 4))[:60])


WARN_AT = 75.0  # percent of the plan


def called(spec: str) -> str:
    vendor, _, model = spec.partition(":")
    return "ChatGPT" if vendor in ("chatgpt", "codex") else model.rpartition("/")[2] or vendor


def at_clock(when: float | None) -> str:
    return time.strftime("%I:%M %p", time.localtime(when)).lstrip("0") if when else "later"


def news(s, model: str) -> str:
    """What the user should hear once: another model took over, or the plan is
    nearly used up."""
    had, s.core_model = getattr(s, "core_model", s.cfg.provider), model
    plan = chatgpt.LIMITS.get("primary", {}) if called(s.cfg.provider) == "ChatGPT" else {}
    back = f" until {at_clock(plan['resets_at'])}" if plan.get("resets_at") and plan["used"] >= 99 else ""
    if model != had:
        return f"({called(s.cfg.provider)} is not available{back}, so {called(model)} did this.)" if model != s.cfg.provider else f"({called(model)} is back.)"
    if model == s.cfg.provider and plan.get("used", 0) >= WARN_AT and getattr(s, "core_warned", None) != plan["resets_at"]:
        s.core_warned = plan["resets_at"]
        return f"({plan['used']:.0f}% of the ChatGPT limit is used. It starts again at {at_clock(plan['resets_at'])}.)"
    return ""


async def tell_usage(s, model: str | None = None) -> None:
    """How much of the plan is used, for the app to show."""
    if "usage" not in s.capabilities or called(s.cfg.provider) != "ChatGPT" or not chatgpt.LIMITS:
        return
    now, week = chatgpt.LIMITS.get("primary", {}), chatgpt.LIMITS.get("secondary", {})
    data = {"used": now.get("used"), "resets_at": now.get("resets_at"), "week_used": week.get("used"), "week_resets_at": week.get("resets_at"),
            "model": called(model or getattr(s, "core_model", s.cfg.provider))}
    await s.emit("usage.state", **{k: v for k, v in data.items() if v is not None})


class CoreRun:
    def __init__(self, s, t):
        self.s, self.t = s, t
        self.asks = 0
        self.unanswered = False
        self.model = s.cfg.provider  # who wrote the last lines

    async def step(self, line, state_id):
        q = "core_" + uuid.uuid4().hex
        data = {"query_id": q}
        if line is not None:
            data["line"] = line
            remember_typed(line.get("text"))  # keeps it out of every log and note
        if state_id is not None:
            data["state"] = state_id
        got = await self.s.request(q, "core.step", STEP_S, **data)
        if got and got.get("state"):
            self.s.core_names = names_on(got["state"])
        return got

    async def think(self, system, user, images):
        p = planner(self.s)
        t0, first = time.perf_counter(), None
        reply = p.stream([Message("system", system), Message("user", user)], images=images, max_tokens=1500)
        try:
            async for d in reply:
                if first is None:
                    first = time.perf_counter() - t0
                yield d
        finally:
            if close := getattr(reply, "aclose", None):
                await close()  # a stop ends the model's work at once
            self.model = getattr(p, "used", self.s.cfg.provider)
            timing = getattr(p, "timing", None)
            self.log("core_model", first_ms=round((first or 0) * 1000), ms=round((time.perf_counter() - t0) * 1000), chars=len(user),
                     pictures=len(images), model=self.model, tokens_in=getattr(timing, "input_tokens", None),
                     tokens_out=getattr(timing, "output_tokens", None), plan_used=chatgpt.LIMITS.get("primary", {}).get("used"))
        if getattr(getattr(p, "timing", None), "truncated", False):
            raise ReplyCut("the reply reached its length limit")

    async def approve(self, what: str) -> bool:
        s = self.s
        self.asks += 1
        key = uuid.uuid4().hex
        capable = "confirm.voice" in s.capabilities
        voice = capable and s.live is None and s.voice_task is s.job and s.job is not None and voice_stays_local(s.cfg) and not MONEY.search(act_only(what))
        if voice:
            s.voice_confirm = key
        else:
            s.click_confirm = key
        await s.label("Waiting for you")
        t0 = time.perf_counter()
        now = asyncio.get_running_loop().time
        left = self.limit.when() - now()
        self.limit.reschedule(None)
        yes = await s.request(key, "confirm.request", ASK_S, confirm_id=key, cmd_id=key, summary=what + "?",
                              countdown_s=ASK_S, **({"voice": voice} if capable else {}))
        self.limit.reschedule(now() + left)
        # The pill says no itself when its time is over.
        self.unanswered = yes is not True and time.perf_counter() - t0 >= ASK_S - 0.5
        await s.label("Working")
        # A command in a terminal can hold a password or a key.
        plain = re.sub(r'^Run ".*" in ', 'Run "…" in ', act_only(what), flags=re.S)
        plain = re.sub(r"^Drag .*", "Drag …", plain, flags=re.S)  # names of files
        self.log("core_asked", what=plain, yes=yes is True, voice=voice, ms=round((time.perf_counter() - t0) * 1000))
        return yes is True

    async def picture(self):
        s = self.s
        s.fresh_after = s.clock.now()
        await s.fresh()
        frame = s.ring.newest()
        return (frame, frame.seq) if frame is not None else None

    def log(self, kind, **data):
        if self.s.telemetry:
            if "steps" in data:
                data["steps"] = [logged(x) for x in data["steps"]]
            self.s.telemetry.event(kind, task_id=self.t.id, **data)

    def history(self) -> list[str]:
        now = real_now()
        self.s.core_history[:] = [h for h in self.s.core_history if now - h[0] < KEPT_S][-KEPT:]
        return [h[1] for h in self.s.core_history]

    async def run(self) -> Outcome:
        from .session import memory_hint

        notes = memory_hint(self.s.memory) if self.s.memory else ""
        core = Core(self.step, self.think, self.approve, self.picture, self.log, self.history(), notes)
        core.also = self.s.also_heard.pop(normalized(self.t.title), "")
        core.apps = apps.meant(self.t.title)
        core.easily_led = lambda: next_up(self.s.cfg).startswith("ollama:")
        t0 = time.perf_counter()
        out = Outcome("stopped")
        try:
            with acting():  # one run at a time acts on this computer
                async with asyncio.timeout(TASK_S) as self.limit:
                    out = await core.run(self.t.title)
            if out.status == "refused" and self.unanswered:
                out.text = NO_ANSWER
        finally:
            # Also after a stop or an error: "undo that" means what did run.
            self.remember(core, out)
        self.log("core_end", request=self.t.title, status=out.status, text=out.text, rounds=out.rounds, asks=self.asks,
                 steps=out.steps, ms=round((time.perf_counter() - t0) * 1000))
        return out

    def remember(self, core: Core, out: Outcome) -> None:
        did = "; ".join(x[:150] for x in core.did[-6:]) or "nothing"
        self.s.core_history.append((
            real_now(),
            f"{self.t.title!r}: {out.status}, in {core.app or 'no app'}. Lines: {did}. Told the user: {out.text[:200]}",
        ))


async def plan(s, t) -> None:
    """The task's life, as Session.plan has it for the screenshot planner."""
    try:
        await s.publish_tasks()
        await s.label("Working")
        run = CoreRun(s, t)
        out = await run.run()
        out.text = " ".join(x for x in (out.text, news(s, run.model)) if x)
        await tell_usage(s, run.model)
        s.failed = None
        if out.status == "asked":
            s.asked.add(t.id)
            s.core_asked = s.clock.now()
            s.failed = (t.title, out.text)
            s.tasks.note(out.text, t.id)
        elif out.status in ("done", "refused"):
            s.tasks.note(out.text, t.id)
            if out.status == "refused":
                s.stopped.add(t.id)
        else:
            s.tasks.note(out.text, t.id)
            s.stopped.add(t.id)
            s.failed = (t.title, out.text)
            await s.emit("error", code="task", message=out.text[:300])
    except TimeoutError:
        s.stopped.add(t.id)
        s.tasks.note("It took too long, so I stopped.", t.id)
        await s.emit("error", code="timeout", message="It took too long, so I stopped.")
    except AgentActing as exc:
        from .session import acting_code

        s.stopped.add(t.id)
        s.tasks.note(str(exc), t.id)
        await s.emit("error", code=acting_code(exc), message=str(exc))
    except asyncio.CancelledError:
        await s._cancelled_job(t)
        raise
    except Exception as exc:
        await s.task_crashed(t, exc)
    s.tasks.done(t.id)
    s.current = None
    await s.publish_tasks(t.id)
    await s.label("Listening")
