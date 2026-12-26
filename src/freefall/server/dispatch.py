"""Per-run bridge from the streaming planner to an acknowledging client."""

import asyncio
import base64
import json
import math
import os
import re
import uuid
from contextlib import suppress
from dataclasses import replace
from io import BytesIO

from PIL import Image, ImageChops
from .. import chrome_tabs, draw, named
from ..audio.stt import voice_stays_local
from ..shortcuts import is_ide
from .spoken import ide_box, sends_prompt, unseen_typing, voice_allowed
from ..act.quartz import DryRunBackend
from ..act.events import sync_held
from ..act.executor import Executor, ExecResult
from ..brain.loop import STOPPED_BEFORE_SEND, Brain
from ..clock import ActionTiming
from ..commands import (
    COORD_VERBS,
    ELEMENT_REF_VERBS,
    GUIDE_VERBS,
    MUTATING,
    Command,
    describe_command,
    element_describe,
    element_dialog,
    element_name,
    element_names,
    parse_line,
    quote,
)
from ..decide.local import BACKS_OUT, risky
from ..elements import _clean_text
from ..platforms import resolve_platform
from ..act.keys import normalize_key
from ..instant import is_browser
from ..safety.gate import (
    CLOSE_REASON,
    CODE_EDITOR_APPS,
    COMMIT_REASON,
    MODIFIER_KEYS,
    SafetyGate,
    Verdict,
    _unside,
    editor_text_area,
    presses_focus,
    text_field,
)
from ..tasks.routines import Recording

# Buttons that ask whatever the settings, by the words in their name.
_COMMITS = re.compile(r"\b(?:commit|push)\b", re.I)
_FINAL = re.compile(
    r"\b(?:close|quit|discard|delete|remove|erase|send|submit|publish|revert|roll ?back|overwrite|don.?t save)\b"
    r"|^(?:exit|post|merge|reset|drop|empty|replace|force|end|terminate|kill|shut ?down|restart|log ?out|sign ?out)\b",
    re.I,
)
REMOVES_AGAIN = "removes text again after a step that could not be checked"
# In a code editor's own text these only edit what the user sees and can undo.
EDITOR_KEYS = frozenset(frozenset(k.split("+")) for k in ("return", "shift+return", "delete", "forwarddelete"))
# In a code editor these only move the cursor or open a search box.
EDITOR_MOVES = frozenset(
    frozenset(k.split("+")) for k in (
        "cmd+left", "cmd+right", "cmd+home", "cmd+end", "option+left", "option+right", "cmd+o", "cmd+shift+o", "cmd+e",
        "cmd+shift+a", "cmd+b", "cmd+l", "cmd+shift+[", "cmd+shift+]", "cmd+shift+f", "option+f7", "cmd+f12",
    )
)
# Keys and scrolling whose check needs nothing from the screen, so they do not
# wait for the app's list of controls. Paste, Return and the like do.
PLAIN = re.compile(
    r"press volume(?:up|down)|press mute|scroll -?\d+(?: -?\d+)*|open \"[^\"]*\"|resize .+|"
    r"press (?:(?:cmd|control|shift|option)\+)*(?:cmd|control)\+(?:shift\+|option\+)?(?:[a-uw-z0-9]|left|right|up|down|tab|[\[\]=-])"
)


def spaced(name: str) -> str:
    """"closeButton" and "close_button" as words."""
    return re.sub(r"(?<=[a-z])(?=[A-Z])|[^\w'’]+|_", " ", name).strip()


def target(cmd, frame):
    if cmd.verb in ELEMENT_REF_VERBS:
        el = cmd.args["element"]
        return dict(x=el["x"] + el["w"] // 2, y=el["y"] + el["h"] // 2, display=frame.meta.get("display", 0))
    if cmd.verb not in COORD_VERBS:
        return None
    a = cmd.args
    return dict(
        x=a.get("x", a.get("x1")),
        y=a.get("y", a.get("y1")),
        display=frame.meta.get("display", 0),
    )


CLIPBOARD_NOTICE = "I copied a picture to your clipboard. It replaced what you had copied before."

# Windows Drive types one character per SendInput call with a 15 ms pause
# (keys.rs TYPE_GAP_MS, public #939, #1129): 1,000 characters take about 15 s,
# inside the 30 s the brain waits for a command. A longer line is refused here
# before it gets a command id, and the model is told to split it.
WINDOWS_DRIVE_TYPE_CHARS = 1_000


def type_too_long(cmd: Command, mode: str, platform: str | None) -> str | None:
    """The refusal for a Windows Drive `type` line over
    WINDOWS_DRIVE_TYPE_CHARS characters, else None."""
    if cmd.verb != "type" or mode != "drive" or resolve_platform(platform) != "windows":
        return None
    n = len(cmd.args.get("text", ""))
    if n <= WINDOWS_DRIVE_TYPE_CHARS:
        return None
    return (
        f"type of {n} characters refused: Windows Drive types at most {WINDOWS_DRIVE_TYPE_CHARS} "
        f"characters in one type line. Nothing was typed. Split the text into type lines of at most "
        f"{WINDOWS_DRIVE_TYPE_CHARS} characters each."
    )


def crop_png(frame, a):
    """`copy X Y W H`: that region of `frame` as a base64 PNG with its size,
    clipped to the frame, or None when nothing of it is inside."""
    try:
        img = Image.open(BytesIO(frame.jpeg))
        box = (max(0, a["x"]), max(0, a["y"]), min(img.width, a["x"] + a["w"]), min(img.height, a["y"] + a["h"]))
        if box[2] - box[0] < 2 or box[3] - box[1] < 2:
            return None
        crop = img.crop(box).convert("RGB")
        buf = BytesIO()
        crop.save(buf, "PNG")
    except Exception:
        return None
    return dict(png=base64.b64encode(buf.getvalue()).decode("ascii"), width=crop.width, height=crop.height)


# Coordinate lines that post no input and read the turn's own frame (the
# brain crops inspect's zoom from it before the client runs the line): a
# screen that changed since cannot make them act on the wrong thing.
READS_ITS_FRAME = frozenset({"inspect"})


def same_place(a, b, caret=False):
    """Two crops of one spot. `caret`: a text cursor that blinked, a thin
    upright line, is not a change."""
    if a.tobytes() == b.tobytes():
        return True
    if not caret:
        return False
    changed = ImageChops.difference(a.convert("L"), b.convert("L")).point(lambda v: 255 if v > 40 else 0).getbbox()
    return changed is None or changed[2] - changed[0] <= 3


def stale(cmd, frame, latest, now):
    if cmd.verb in ELEMENT_REF_VERBS:
        return False  # the client re-reads the element itself before acting
    if cmd.verb in READS_ITS_FRAME:
        return False  # posts no input; its zoom comes from the turn's own frame (public #938)
    point = target(cmd, frame)
    if not point or latest is frame or now - frame.t <= 1.5:
        return False
    if (frame.width, frame.height, frame.meta.get("display")) != (
        latest.width,
        latest.height,
        latest.meta.get("display"),
    ):
        return True
    if frame.jpeg == latest.jpeg:
        return False
    x, y = point["x"], point["y"]
    u, v = cmd.args.get("x2", x), cmd.args.get("y2", y)
    box = (min(x, u) - 8, min(y, v) - 8, max(x, u) + 9, max(y, v) + 9)

    def pixels(f):
        with Image.open(BytesIO(f.jpeg)) as im:
            return im.crop(box)

    # A question can stand for half a minute: only what the user approved a
    # click on must still look the same.
    return not same_place(pixels(frame), pixels(latest), caret=bool(cmd.args.get("confirmed")))


def same_screen(a, b) -> bool:
    """Nothing but a blinking cursor or a clock changed. A cursor on another
    line changes that whole line, so this is False then."""
    if a is None or b is None or (a.width, a.height, a.meta.get("display")) != (b.width, b.height, b.meta.get("display")):
        return False
    if a.jpeg == b.jpeg:
        return True
    with Image.open(BytesIO(a.jpeg)) as x, Image.open(BytesIO(b.jpeg)) as y:
        counts = ImageChops.difference(x.convert("L"), y.convert("L")).histogram()
    return sum(counts[4:]) < 0.001 * sum(counts)


def _reported_name(name: str) -> str:
    """A client's held-key name as the gate names it: mouse_left -> mouse,
    ctrl -> control, alt -> option, win -> cmd, rightctrl -> control. A name
    normalize_key does not know stays as sent, lowercased."""
    k = name.strip().lower()
    if k.startswith("mouse"):
        return "mouse"
    return _unside(normalize_key(k) or k)


class WireGate(SafetyGate):
    def __init__(self, session, decider):
        self.s = session
        cfg = session.cfg
        live = session.mode != "dry-run"
        super().__init__(
            decider,
            live=live,
            confirm=self.ask,
            threshold=cfg.risk_threshold,
            timeout_s=cfg.risk_timeout_s,
            # risk_check = "off" only applies to dry runs. In background and
            # drive mode, sends, deletes, purchases, payments and credentials
            # are always risk-checked, whatever the config file says; they ask
            # first unless the user turned confirmations off in the app.
            mode=cfg.risk_check if not live else "mutating",
            confirmations=getattr(session, "confirmations", True),
            platform=getattr(session, "platform", None),
            fast_path=cfg.risk_fast_path,
        )

        self.held = session.held
        self.retrying = False  # the loop refused a "done" in this task and goes on
        self.assessed = {}  # what had focus when a Return or Space was checked
        self.line = session.typed_line

    def front_name(self) -> str | None:
        name = self.s.target_app
        if not name and self.s.mode != "background":
            # In Background keys go to the last opened app, not the one in front.
            name = self.s.state.get("frontmost_app")
        return name if isinstance(name, str) else ""

    def ordered_verdict(self, cmd, v):
        v = super().ordered_verdict(cmd, v)
        if (why := getattr(self.s, "must_ask", "")) and v.action != "deny" and not v.force:
            v = replace(v, action="confirm", reason=why, force=True)
        return v

    def reported_held(self) -> set[str]:
        """Keys the client says are down (client.state `held`), named as the
        gate names them (mouse_left is the mouse). The Windows and Linux
        clients send ctrl, alt and win, the gate's rules say control, option
        and cmd, so each name goes through normalize_key and loses its side
        (rightctrl is control). A report the gate cannot read counts as every
        modifier held."""
        names = self.s.state.get("held") or []
        if not isinstance(names, list) or not all(isinstance(k, str) for k in names):
            return set(MODIFIER_KEYS)
        return {_reported_name(k) for k in names}

    # The gate's own held set holds only keys it approved; the client
    # reports what is really down. After a desync (a reconnect with cmd
    # still down, the set cleared on Paused or Listening) either can miss a
    # key, so a key either one holds counts: `press delete` under a reported
    # cmd asks like `press cmd+delete`.
    def held_keys(self, held=()):
        return super().held_keys(set(held) | self.reported_held())

    def mouse_held(self, held=()):
        return super().mouse_held(set(held) | self.reported_held())

    def editor_focus(self, cmd, targets=(), *, held=(), under="", context="", screen=()):
        """An editor field the client can check again before posting keys."""
        s = self.s
        front, bundle = s.state.get("frontmost_app"), s.state.get("frontmost_bundle")
        if (
            s.mode != "drive" or self.platform != "macos" or s.target_app or self.mode == "off"
            or not isinstance(front, str) or str(bundle).lower() not in CODE_EDITOR_APPS
            or self.held_keys(held) or self.mouse_held(held) or getattr(s, "must_ask", "")
        ):
            return None
        fields = targets or [s.focus_seen()]
        if len(fields) != 1:
            return None
        field = fields[0]
        if (
            not editor_text_area(field, bundle) or not element_name(field) or element_dialog(field) or field.get("context")
            or self.always_ask(cmd, under, fields, context, screen) or self.floor(cmd, under, fields)
        ):
            return None
        return {"role": str(field["role"]), "title": element_name(field)}

    def plain_box(self):
        """The last report names no password field, button or dialog."""
        focus = self.s.focus_seen()
        return focus.get("role") not in ("AXSecureTextField", "AXButton") and not focus.get("context")

    async def assess(self, cmd, *args, **kwargs):
        targets, held = kwargs.get("targets") or (), kwargs.get("held") or ()
        allow_fast = kwargs.get("allow_fast", True)
        rule = self.rule_check(cmd, held)
        if rule is not None and rule.action == "deny":
            return rule
        if self.retrying and self.keys_down(cmd, held) & {"delete", "forwarddelete"}:
            # The first try may have worked. A second delete always asks,
            # including when the planner changes the key spelling or holds it.
            return Verdict("confirm", REMOVES_AGAIN, force=True)
        front = self.s.state.get("frontmost_app")
        if (
            allow_fast and rule is None and getattr(self.s, "line_return", False) and (cmd.raw == "press return" or cmd.verb == "type" and cmd.args["text"].isdigit())
            and is_ide(front) and not self.s.target_app and not self.held_keys(held) and self.plain_box()
        ):
            # "Go to line 18": only digits are typed, so Return can only jump.
            cmd.args["front"] = front
            if type(pid := self.s.state.get("frontmost_pid")) is int:
                cmd.args["front_pid"] = pid
            return Verdict("allow", "fast path: goes to the line number", None, 0.0, "fast path")
        if allow_fast and rule is None and cmd.verb == "press":
            keys = frozenset(cmd.args["keys"])
            if keys in EDITOR_MOVES or keys in EDITOR_KEYS:
                focus = self.editor_focus(cmd, targets, held=held, under=kwargs.get("under", ""),
                                          context=args[1] if len(args) > 1 else "", screen=kwargs.get("screen") or ())
                if focus:
                    cmd.args["focus"] = focus
                    cmd.args["front"] = self.s.state["frontmost_app"]
                    if type(pid := self.s.state.get("frontmost_pid")) is int:
                        cmd.args["front_pid"] = pid
                    why = "moves or searches" if keys in EDITOR_MOVES else "edits text"
                    return Verdict("allow", f"fast path: {why} in a code editor", None, 0.0, "fast path")
        if cmd.raw in ("press return", "press space"):
            self.assessed[id(cmd)] = self.s.focus_seen()
            self.pin_focus(cmd, targets)
        v = await super().assess(cmd, *args, **kwargs)
        if "decider failed" in (v.backend or ""):
            await self.checker_failed(v.backend)
        if v.action != "deny" and not v.force and (why := self.final(cmd, targets)):
            v = replace(v, action="confirm", reason=why, force=True)
        return v

    async def checker_failed(self, backend):
        """Say once that the safety checker does not answer: every step then
        asks for a reason nobody can see."""
        from .session import log  # session imports this module

        s = self.s
        s.checker_failures = getattr(s, "checker_failures", 0) + 1
        if s.checker_failures == 3:
            log(f"safety checker: no answer 3 times, so more steps ask ({backend})")
            await s.emit("say", text="My safety checker is not answering, so I will ask more often.")

    def pin_focus(self, cmd, targets):
        """Return and Space press what had focus when they were checked: the
        client looks again and posts nothing when that changed."""
        focus = self.s.focus_seen()
        want = {k: str(focus.get(k) or "") for k in ("role", "title")}
        if self.s.mode == "drive" and want["role"] and any(
            {k: str(t.get(k) or "") for k in want} == want for t in targets
        ):
            cmd.args["focus"] = want

    def final(self, cmd, targets):
        """Why pressing this control asks whatever the settings, or "": by its
        name it closes, deletes, sends or commits."""
        mouse = cmd.verb == "drag" or cmd.verb in ("hold", "release") and cmd.args.get("key") in ("mouse", "all")
        if cmd.verb not in ("click", "double", "el_press") and not mouse and not presses_focus(cmd):
            return ""
        for el in self._elements(cmd, targets):
            if text_field(el):
                continue
            names, dialog = element_names(el), element_dialog(el)
            if any(_COMMITS.search(spaced(n)) for n in names):
                return f"{COMMIT_REASON}: {element_describe(el)}"
            if any(_FINAL.search(spaced(n)) or risky(n) for n in names):
                return f"target is {element_describe(el)}"
            if dialog and not BACKS_OUT.match(element_name(el)) and (
                _COMMITS.search(spaced(dialog)) or _FINAL.search(spaced(dialog)) or risky(dialog)
            ):
                return f"target is {element_describe(el)} in dialog {quote(dialog[:80])}"
        return ""

    async def aim(self, cmd, front, after=False, editor_type=False, box=False):
        """The target to compare before and after a spoken yes."""
        if editor_type and (focus := self.editor_focus(cmd)):
            return (front, focus) if front else None
        if box:
            return (front, {}) if front and self.plain_box() else None
        if editor_type:
            return None
        if cmd.verb != "press":
            return (front,)
        if cmd.quit_app:
            # Just opened by name: the report of what is in front can lag behind.
            return (front if after and front else cmd.quit_app,)
        if cmd.raw in ("press return", "press space"):
            focus = self.s.focus_seen()
            if not after and self.assessed.pop(id(cmd), focus) != focus:
                return None  # it moved while the check ran
            return (front, focus) if front and focus else None
        if cmd.raw in ("press cmd+w", "press cmd+shift+w") and front == chrome_tabs.CHROME:
            try:
                return (front, await asyncio.to_thread(chrome_tabs.front_tab))
            except chrome_tabs.TabsError:
                return None
        elif cmd.raw in ("press cmd+w", "press cmd+shift+w"):
            # Editors name the open file here ("Editor for Report.java"). A
            # browser names no tab, so there only a click can say yes.
            focus = self.s.focus_seen()
            return (front, focus) if front and focus.get("title") and not is_browser(front) else None
        return (front,)

    async def ask(self, cmd, verdict):
        s = self.s
        key = uuid.uuid4().hex
        await s.label("Waiting for you")
        # A floor on the target names what the line lands on: `press space
        # (button "Delete selected")`, `press #2 (button "OK" in dialog ...)`.
        target = (
            verdict.reason.removeprefix("target is ")
            if verdict.reason.startswith("target is ")
            else (verdict.reason if verdict.reason.startswith("the focused element") else "")
        )
        what = f"{cmd.raw} ({target})" if target else describe_command(cmd)
        # Credentials, a signature, a payment or a second send: say which, it
        # asks even with confirmations off.
        if verdict.force and verdict.reason.removeprefix("target is ") != target:
            what += f" ({verdict.reason})"
        front = self.front_name()
        front_pid = self.s.state.get("frontmost_pid") if front == self.s.state.get("frontmost_app") else None
        closing = verdict.reason.startswith(f"{CLOSE_REASON}: ") and not cmd.quit_app
        if closing and front:
            what += f" in {front}"
        capable = "confirm.voice" in getattr(s, "capabilities", ())
        # Only a few forced questions can take voice approval.
        named = getattr(s, "still_right", None) is not None and verdict.reason.startswith(f"{COMMIT_REASON}: ")
        editor_type = unseen_typing(cmd, verdict)
        box = ide_box(cmd, verdict, front)
        again = verdict.reason == REMOVES_AGAIN and cmd.verb == "press"
        voice = (
            capable and s.voice_task is s.job and s.job is not None and not s.job.done()
            and (named or not verdict.force or sends_prompt(cmd, verdict, front) or editor_type or box or again) and s.live is None and voice_stays_local(s.cfg)
            and not self.held and not self.reported_held()
            and (again and bool(front) or voice_allowed(cmd, verdict, s.target_app or s.state.get("frontmost_app"), front))
        )
        aim = await self.aim(cmd, front, editor_type=editor_type, box=box) if voice else None
        voice = voice and aim is not None
        if voice:
            s.voice_confirm = key
        else:
            s.click_confirm = key
        approved = await s.request(
            key,
            "confirm.request",
            60,
            confirm_id=key,
            cmd_id=s.cmd_id,
            summary=what + (" (held: " + ", ".join(sorted(self.held)) + ")" if self.held else ""),
            countdown_s=60,
            **({"voice": voice} if capable else {}),
        )
        await s.label("Working")
        if approved is True and voice and await self.aim(cmd, self.front_name(), after=True, editor_type=editor_type, box=box) != aim:
            await s.emit("say", text="Something else is in front now, so I stopped.")
            return False
        if approved is True and voice and (cmd.raw in ("press return", "press space") or editor_type):
            if aim[1]:
                cmd.args["focus"] = {k: str(aim[1].get(k) or "") for k in ("role", "title")}
            if editor_type:
                verdict.covers_secure = False  # this approval was for the editor
        if approved is True and (cmd.verb == "press" or voice and editor_type) and front and not cmd.quit_app and not self.s.target_app:
            # The yes was for this app: the client checks it is still in front.
            cmd.args["front"] = front
            if type(front_pid) is int:
                cmd.args["front_pid"] = front_pid
        return approved is True

    async def finalize(self, cmd, v):
        v = self.ordered_verdict(cmd, v)
        s = self.s
        await s.emit(
            "computer.safety.finished",
            cmd_id=s.cmd_id,
            outcome="block" if v.action == "deny" else v.action,
            risk=v.risk,
            reason=v.reason,
        )
        return await super().finalize(cmd, v)


class DryRunOnly(ValueError):
    """A scripted (fake:) planner asked to act outside dry-run."""

    MESSAGE = (
        "The Demo model is scripted and runs in dry-run only. "
        "Switch to Dry-run, or pick a real model for Background or Drive."
    )

    def __init__(self, message: str = MESSAGE):
        super().__init__(message)


# How the apps name each keyed vendor (Settings > Models).
VENDOR_NAMES = {
    "openrouter": "OpenRouter",
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "gemini": "Gemini",
    "deepseek": "DeepSeek",
    "vercel": "Vercel AI Gateway",
    "typesafe": "Typesafe",
}


class MissingKey(ValueError):
    """The chosen model needs an API key that is not set (code `missing_key`).

    The message leads with "No key for <provider>." so it survives the Mac
    overlay's 40 characters."""

    def __init__(self, vendor: str, env: str, platform: str | None = None):
        """`platform`: the client's, from session.create (the Mac app sends none)."""
        self.vendor, self.env = vendor, env
        name = VENDOR_NAMES.get(vendor, vendor)
        if os.environ.get("FREEFALL_APP_KEYS") is not None:
            # Freefall.app started this brain (cli.APP_KEYS_ENV) and strips
            # inherited keys from it: a variable would never reach it.
            super().__init__(f"No key for {name}. Paste it in Settings > Models.")
        elif platform == "windows":
            # The Windows client has no settings screen. The brain keeps the
            # user's environment, and setx keeps the key for every later start.
            super().__init__(f"No key for {name}. Run setx {env} <your key> in a terminal, then start Freefall again.")
        elif platform == "linux":
            super().__init__(f"No key for {name}. Run export {env}=<your key>, then start Freefall from that terminal.")
        else:
            super().__init__(f"No key for {name}. Add it in Settings > Models, or export {env}=<your key>.")


SCRIPTED_VENDORS = {"fake"}


def scripted(spec: str | None) -> bool:
    """True for providers that replay a fixed script instead of looking at the screen."""
    return (spec or "").partition(":")[0].strip().lower() in SCRIPTED_VENDORS


class WireSink(Executor):
    def __init__(self, session, scripted=False):
        super().__init__(DryRunBackend(), session.clock)
        self.s = session
        # Set when a scripted planner drives this sink: its lines never leave dry-run.
        self.scripted = scripted
        self.window_focus = None
        self.clipboard_said = False
        # The brain's stop check (SessionBrain sets it): asked again after the
        # last await before a line is posted.
        self.stopping = lambda: False
        self.releasing = lambda: False

    async def execute(self, cmd, frame):
        s = self.s
        if self.scripted and not s.scripted_ok(s.mode):
            return ExecResult(cmd, error="dry_run_only")
        if s.mode == "guide" and cmd.verb not in GUIDE_VERBS:
            # The brain refuses these first; this holds even if a caller skips it.
            return ExecResult(cmd, error="guide_mode: Guide never acts")
        if cmd.verb == "say":
            await s.emit("say", text=cmd.args["text"])
        if cmd.verb == "task":
            await s.publish_tasks()
        if cmd.verb == "resize" and (
            s.local or "window.resize" not in s.capabilities or s.mode not in ("drive", "dry-run")
        ):
            return ExecResult(cmd, error="Window sizing needs an updated Freefall Mac app in Drive mode.")
        if s.local:
            s.sent_cmd_id = s.cmd_id  # runs here, in the brain: not withdrawn
            res = await super().execute(cmd, frame)
            if cmd.verb == "scroll" and res.error is None:
                s.last_scroll = (s.clock.now(), cmd.args["dx"], cmd.args["dy"])
            return res
        s.validate_mode(s.mode)
        # After any question to the user, who may have changed the app or tab.
        if (check := getattr(s, "still_right", None)) and (why := await check()):
            return ExecResult(cmd, error=why)
        latest = s.ring.newest()
        if stale(cmd, frame, latest, s.clock.now()):
            return ExecResult(cmd, error="stale_target")
        if cmd.verb == "inspect":
            await s.emit("ink.draw", shape="rect", params=cmd.args, color="#4285ff", ttl_ms=1200)
        item = dict(
            cmd_id=s.cmd_id,
            line=cmd.raw,
            seq=frame.seq,
            frame_seq=frame.seq,
            mode=s.mode,
        )
        if point := target(cmd, frame):
            item["target"] = point
            if cmd.args.get("confirmed") and latest is not None:
                # The app refuses a click when anything near it changed since
                # this frame, so a slow yes was always refused. The spot was
                # just compared above with this newer frame.
                item["frame_seq"] = latest.seq
        if cmd.verb == "copy":
            # The picture is cut from the frame the model looked at, so it is
            # exactly what it asked for and nothing the client did not send.
            image = crop_png(frame, cmd.args)
            if image is None:
                return ExecResult(cmd, error="bad_command: nothing to copy in that region")
            item["image"] = image
        if cmd.verb in ELEMENT_REF_VERBS:
            if cmd.args.get("table") is None:
                return ExecResult(cmd, error="no element table")
            # The client resolves #N in this table and re-reads the element.
            item["element"] = dict(table=cmd.args["table"], n=cmd.args["el"])
            if cmd.args.get("ax_only"):
                # The line took the gate's fast path: no click or keys at the
                # element's centre if AX focus fails (ax_focus_failed).
                item["ax_only"] = True
        if cmd.args.get("confirmed"):
            # The user said yes to this line: the client types into a
            # password field only then.
            item["confirmed"] = True
        if focus := cmd.args.get("focus"):
            item["focus"] = focus
        if s.mode == "drive" and (front := cmd.args.get("front")):
            item["front"] = front
            if pid := cmd.args.get("front_pid"):
                item["front_pid"] = pid
        decided = s.clock.now()
        await s.label("Working")
        if self.window_focus and cmd.verb == "press" and not self.stopping():
            if error := await self.window_focus.check():
                return ExecResult(cmd, error=error)
        if self.stopping():
            # A stop or interrupt landed while the label went out: post nothing.
            return ExecResult(cmd, error=STOPPED_BEFORE_SEND)
        if cmd.verb != "release" and not self.releasing() and s.frame_hold(frame) is not None:
            # A hold can arrive during the gate, confirmation or label. Even
            # after recovery this line still belongs to its pre-hold frame.
            return ExecResult(cmd, error=s.held_message())
        s.sent_cmd_id = s.cmd_id
        reply = await s.request(s.cmd_id, "computer.commands", 30, cmds=[item])
        if not reply or reply.get("ok") is not True:
            return ExecResult(cmd, error=(reply or {}).get("error") or "no acknowledgement")
        if cmd.verb in MUTATING:
            acked = s.clock.now()
            s.acted.append((acked, cmd.verb, cmd.raw))
            s.action_times.append(
                dict(
                    line=cmd.raw,
                    frame_t=frame.t,
                    decided_t=decided,
                    posted_t=client_to_session(reply.get("at"), s.ring.newest()),
                    acked_t=acked,
                )
            )
        if cmd.verb == "copy" and s.mode != "dry-run" and not self.clipboard_said:
            # The picture replaced whatever the user had copied: say so, once per task.
            self.clipboard_said = True
            await s.emit("say", text=CLIPBOARD_NOTICE)
        if cmd.verb == "scroll":  # "again" / "a little more" repeat it (instant.py)
            s.last_scroll = (s.clock.now(), cmd.args["dx"], cmd.args["dy"])
        at = reply.get("at")
        client_t = (
            float(at) if isinstance(at, (int, float)) and not isinstance(at, bool) and math.isfinite(at) else None
        )
        result = ExecResult(cmd, posted_t=s.clock.now(), posted_client_t=client_t)
        observed = reply.get("observed")
        if cmd.verb == "open" and isinstance(observed, dict) and observed.get("open") in OPEN_KINDS:
            result.opened_kind = observed["open"]
        if cmd.verb == "open" and s.mode == "drive" and isinstance(observed, dict):
            display = observed.get("opened_app")
            if isinstance(display, str) and display.isprintable() and len(display) <= 256:
                result.opened_app = display
        if s.mode == "drive" and cmd.verb == "press" and cmd.args["keys"] == ["cmd", "q"]:
            if isinstance(observed, dict) and observed.get("quit") in ("done", "still_open"):
                result.quit = observed["quit"]
        return result


# Client refusals the planner can work around. Nothing was posted for any of
# them, so another turn is safe. A safety denial, a failed post or anything
# unknown still stops the task, and so does every refusal in Drive mode, where
# the real pointer and keyboard are in play.
# What a client's `observed.open` may say an `open` opened (docs/PROTOCOL.md).
OPEN_KINDS = frozenset({"app", "folder", "url", "draft"})

RECOVERY_HINTS = {
    "no_target_app": 'no app is receiving input yet. Write open "App name" for the app you need, or click '
    "inside one of its windows first; system-wide shortcuts such as Spotlight do not work here.",
    "open_not_found": "no app or folder has that name on this computer. Use the exact app name, or do the job "
    "in an app that is already open.",
    "off_target_app": "this session is limited to one app, so another app or a folder cannot be opened. Do the "
    "task inside the shared app, or tell the user with say what you need them to share.",
    "self_target": "Freefall's own window is in front, so that would quit or close Freefall itself. Bring the app "
    'you mean to the front first with open "App name", then press the keys again.',
    "keys_wrong_app": "another app has the keyboard, so nothing was typed. A click may have landed on a window "
    'behind. Write open "App name" for the app you mean, then type.',
    "element_disabled": "that element is disabled right now. Look at the screenshot for what must happen first.",
    "off_target_element": "that element is not in the app you are working in. Use the elements listed this turn.",
    "background_focus": "focusing that element would bring its app to the front, which Background mode never "
    "does. Click it by its position, or type into it with type #N; for a password field, click it, then type "
    '(type "text", not type #N); if it really needs focus, say so with say and ask the user to switch to Drive '
    "mode.",
}
MAX_RECOVERIES = 2  # refusals in a row before the task stops
FOCUS_REPORT_LAG_S = 1.2  # a client.state this long after a focus move reflects it


def _cmd_serial(cmd_id) -> int:
    """c_000000000012 -> 12; 0 for anything else (no command run yet)."""
    if isinstance(cmd_id, str) and cmd_id.startswith("c_") and cmd_id[2:].isdigit() and len(cmd_id) <= 24:
        return int(cmd_id[2:])
    return 0


def open_suggestions(error) -> list[str]:
    """Installed app names a client sent with `open_not_found: A, B, C`
    (closest first), else []. Suggestions only: nothing was opened."""
    if not isinstance(error, str):
        return []
    code, sep, detail = error.partition(":")
    if code.strip() != "open_not_found" or not sep:
        return []
    names = [n.strip() for n in detail.split(",")]
    return [n[:80] for n in names if n and n.isprintable()][:3]


def did_you_mean(names) -> str:
    """'did you mean A, B or C?' for `open_suggestions`, else ''."""
    if not names:
        return ""
    quoted = [f"“{n}”" for n in names]
    listed = quoted[0] if len(quoted) == 1 else ", ".join(quoted[:-1]) + " or " + quoted[-1]
    return f"did you mean {listed}?"


def stop_reason(line, error, extra):
    """Why a run stopped on a refused or failed line, in the user's words.
    Live, a confirmation whose countdown ran out read "command failed or
    denied", which looked like a bug; the user never saw that it was waiting
    for them."""
    if extra.get("not_confirmed"):
        return f"not approved: {line} needed your OK (you said no, or the countdown ran out)"
    if error:
        return f"{line} failed ({str(error).split(':')[0].strip()})"
    return f"blocked for safety: {line}"


def recoverable(error, mode):
    """The planner hint for a client refusal it may recover from, else None."""
    if not isinstance(error, str):
        return None
    code = error.split(":")[0].strip()
    # self_target, keys_wrong_app: the client sent nothing (it refused to
    # close Freefall itself, or to type into an app the task did not open),
    # so Drive may recover too: the planner brings the app forward.
    if mode not in ("background", "dry-run") and not (code in ("self_target", "keys_wrong_app") and mode == "drive"):
        return None
    hint = RECOVERY_HINTS.get(code)
    if hint and (names := open_suggestions(error)):
        hint += (
            " Installed apps with a close name: " + ", ".join(f'"{n}"' for n in names) + ". If one is what the "
            "user asked for, open it by that exact name; if you are not sure which, ask with say."
        )
    return hint


def client_to_session(at, frame):
    """A client-clock time on the session clock, offset by the newest frame
    (its client timestamp vs when it reached the brain; on loopback the
    upload time, a few ms, is the error). None without both."""
    client_ts = frame.meta.get("client_ts") if frame is not None else None
    if not isinstance(at, (int, float)) or not isinstance(client_ts, (int, float)):
        return None
    return at + (frame.t - client_ts)


class SessionBrain(Brain):
    recording: Recording | None = None
    _recoveries = 0
    stops_on_refused_line = False  # _dispatch below stops or recovers on each line

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if isinstance(self.executor, WireSink):
            self.executor.stopping = self._stopping
            self.executor.releasing = lambda: self._releasing

    def turn_hints(self):
        """With the client's state as it is now. Written once when the task
        started, it kept naming the app from before an `open` on every turn.

        ax_focus (app text: a name and dialog text) is for the safety gate
        only; the planner sees the app through the screenshot and the element
        table. drive_consent is not the planner's business either."""
        state = {k: v for k, v in self.executor.s.state.items() if k not in ("ax_focus", "drive_consent")}
        if not state:
            return self.hints
        return [*self.hints, "Client state (untrusted): " + json.dumps(state)[:1024]]

    def frontmost_app(self):
        """The client's last report (client.state); None in Private mode when
        another app is in front, or before the first report."""
        name = self.executor.s.state.get("frontmost_app")
        return name if isinstance(name, str) else None

    def notes_app(self):
        """The target app when the session has one (input goes only there),
        else the app the client reports in front."""
        return self.executor.s.target_app or self.frontmost_app()

    def clicks_keep_app(self):
        """Keys go to the target's process whatever a click hits: Background
        mode with a target app, or Private capture (Drive posts keys to the
        target's pid there). In Drive with Screen capture, or without a
        target, keys follow the app in front or the app last pointed at, and a
        click on a covered part of a window moves them."""
        s = self.executor.s
        return bool(s.target_app) and (s.mode == "background" or bool(s.private_capture))

    async def front_bundle(self):
        """The bundle id the client reports for the app input goes to
        (client.state `frontmost_bundle`: in Private mode the target's, only
        while it is in front). Trusted only from a report whose focus was read
        after the last command this session sent finished (`after_cmd` is that
        command): an older one may name Notes while a scroll since sent keys
        to Slack (a move or scroll does not mark focus as moved). No report
        that fresh: None, and Return asks."""
        s = self.executor.s
        bundle = s.state.get("frontmost_bundle")
        if not isinstance(bundle, str) or len(bundle) > 255 or self.client_focus() is None:
            return None
        focus = s.state.get("ax_focus")
        if not isinstance(focus, dict) or _cmd_serial(focus.get("after_cmd")) != s.serial:
            return None
        return bundle

    def _note_focus_moved(self):
        # Kept on the session, not this brain: each task (and each Insert)
        # gets a new brain, and the client's report may predate any of them.
        super()._note_focus_moved()
        s = self.executor.s
        s.focus_moved_t = self._focus_moved_t
        s.focus_moved_serial = s.serial

    def client_focus(self):
        """The focused element of the target app (the frontmost app without
        one) from the client's last client.state `ax_focus`: {role, title,
        context?}, where context is the title and text of the dialog around
        it. Untrusted app text, read only by the safety gate.

        None when the report may predate the last line that moved focus.
        `after_cmd` names the last command the client had run when it started
        reading focus; a focus-moving line with a later id makes the report
        stale however recently it arrived (a slow read reports old focus).
        A report without `after_cmd` counts only before any line moved focus.
        Also, a report counts only once it arrived FOCUS_REPORT_LAG_S after
        that line ran."""
        s = self.executor.s
        if getattr(s, "state_t", 0.0) < getattr(s, "focus_moved_t", 0.0) + FOCUS_REPORT_LAG_S:
            return None
        f = s.state.get("ax_focus")
        if not isinstance(f, dict):
            return None
        after = _cmd_serial(f.get("after_cmd"))
        if after < getattr(s, "focus_moved_serial", 0) or after > s.serial:
            # Older than the last focus move, or naming a command this
            # session never sent (c_999999999999): not a report to trust.
            return None
        role, title, context = (_clean_text(f.get(k)) for k in ("role", "title", "context"))
        if not role:
            return None
        el = {"role": role[:64]}
        if title:
            el["title"] = title
        if context:
            el["dialog"] = context
        return el

    async def _dispatch(self, cmd, timing, frame, assessment=None, plan=None):
        if cmd.verb == "point" or self.refuses(cmd):
            # Not sent to the client: the pointer lane returns lines, and each
            # one comes back through this method (cmd id, gate, client ack).
            # Guide mode refuses acting lines before they get a command id.
            return await Brain._dispatch(self, cmd, timing, frame, assessment, plan)
        s = self.executor.s
        if (self.interrupted.is_set() or self.killswitch.stopped) and not self._releasing:
            self._not_run(cmd)
            if assessment:
                assessment.cancel()
            return
        if self.refuses_draw(cmd, timing, assessment):
            return  # over a limit or not drawable on this client: no command id, the run goes on
        if self.skips_past_stroke_limit(cmd, timing, assessment):
            return  # past this turn's mouse-drawing limit: no command id, the run goes on next turn
        if self.refuses_long_type(cmd, timing, assessment):
            return  # too long for Windows Drive: no command id, the model splits it next turn
        if self.refuses_help_keys(cmd, timing, assessment):
            return  # a comment in an IDE, not the Help menu: what follows would be typed into the code
        if not s.local:
            sync_held(self.executor.held, s.state.get("held", []))
        s.serial += 1
        s.cmd_id = f"c_{s.serial:012d}"
        # Where the line will act, so the overlay can fly there while the gate
        # decides (feedback only: nothing is posted before the gate allows it,
        # and a denied or stopped line never reaches the client).
        preview = target(cmd, frame) if cmd.verb in MUTATING and cmd.verb != "copy" and s.mode != "guide" else None
        cmd_id = s.cmd_id
        if preview:
            await s.emit("computer.safety.started", cmd_id=cmd_id, target=preview, frame_seq=frame.seq)
        else:
            await s.emit("computer.safety.started", cmd_id=cmd_id)
        try:
            await super()._dispatch(cmd, timing, frame, assessment, plan)
        finally:
            if preview and s.sent_cmd_id != cmd_id:
                # It showed where it would act but never went out (blocked,
                # declined, stale target, repeat guard, stopped): the client
                # takes the overlay back instead of leaving it on that target.
                with suppress(Exception):
                    await s.emit("computer.safety.finished", cmd_id=cmd_id, withdrawn=True)
        timing.extra["cmd_id"] = s.cmd_id
        await self.report(timing)
        if timing.extra.get("repeat_skipped") or timing.extra.get("skipped"):
            # The repeat guard skipped it, or a stop landed while it was gated
            # and it was never sent: the stop or interrupt already in force
            # decides what happens next.
            return
        error = timing.extra.get("error")
        if error and (cmd.verb in draw.ALL_DRAW_VERBS or cmd.verb in READS_ITS_FRAME):
            # A drawing the client could not show (over a password field, too
            # many on screen, drawing paused), or an inspect the client failed:
            # the model gets the feedback line, nothing was acted on, the run
            # goes on. Interrupting here dropped the turn's `done` (public #938).
            return
        if error or timing.extra.get("verdict") == "deny":
            self._done_summary = None
            # A previous click may have succeeded. Its screen cannot verify the refused step.
            self._refused_turn = True
            self.interrupt("command rejected")
            if error == "stale_target":
                if not await s.ring.wait_for(lambda f: f.seq > frame.seq, 5):
                    self.killswitch.trigger("no fresh frame")
            elif (hint := recoverable(error, s.mode)) and self._recoveries < MAX_RECOVERIES:
                # The client refused the line and posted nothing: tell the
                # planner why and let it try another way on the next turn.
                self._recoveries += 1
                self.feedback.append(f"{cmd.raw} did not run ({error.split(':')[0]}): {hint}")
            else:
                self.killswitch.trigger(
                    timing.extra.get("stop_reason") or stop_reason(cmd.raw, error, timing.extra)
                )
        elif cmd.verb == "note":
            await s.publish_tasks()
        elif cmd.verb in MUTATING:
            self._recoveries = 0
            if self.recording is not None and timing.extra.get("verdict") in ("allow", "confirm"):
                hit = None
                if cmd.verb in COORD_VERBS:
                    x, y = ("x1", "y1") if cmd.verb == "drag" else ("x", "y")
                    hit = self._hit(cmd.args[x], cmd.args[y])
                self.recording.acknowledge(cmd, hit)

    def refuses_long_type(self, cmd, timing, assessment) -> bool:
        """A Windows Drive `type` line over WINDOWS_DRIVE_TYPE_CHARS is refused
        before it gets a command id or reaches the gate. The rest of the turn
        is skipped (a Return after it must not submit half a text) and the
        model is told to split the line; refused too often in a row, the task
        stops, as for a client refusal."""
        s = self.executor.s
        why = type_too_long(cmd, s.mode, s.platform)
        if why is None:
            return False
        self.confirmed.append(f"type ({len(cmd.args['text'])} characters) (refused: too long for Windows Drive)")
        self.print(f"  REFUSED type of {len(cmd.args['text'])} characters: over {WINDOWS_DRIVE_TYPE_CHARS}")
        self._log("type_too_long", chars=len(cmd.args["text"]))
        self._refuse_turn(cmd, timing, assessment, "type", "type_too_long", why)
        return True

    def refuses_help_keys(self, cmd, timing, assessment) -> bool:
        """macOS searches the Help menu with cmd+shift+/. In a JetBrains IDE the
        same keys put a block comment in the code, and the menu name typed next
        lands inside it. The rest of the turn is skipped."""
        s = self.executor.s
        front = s.target_app or s.state.get("frontmost_app")
        if cmd.verb != "press" or set(cmd.args["keys"]) != {"cmd", "shift", "/"} or not is_ide(front):
            return False
        self.confirmed.append(f"{cmd.raw} (refused: it writes a comment in {front})")
        self._log("help_keys_in_ide")
        self._refuse_turn(
            cmd, timing, assessment, cmd.raw, "comments_code",
            f"{cmd.raw} did not run: in {front} it writes a comment into the code. Nothing was typed. To find an "
            "action there press cmd+shift+a, type its name (such as Recent Projects), check the list, then press return.",
        )
        return True

    def _refuse_turn(self, cmd, timing, assessment, line, code, why) -> None:
        """Skip this line and the rest of the turn, and tell the model why. Refused
        too often in a row, the task stops, as for a client refusal."""
        self._not_run(cmd)
        if assessment is not None:
            assessment.cancel()
        timing.dispatched_t = self.clock.now()
        timing.extra["verdict"] = "deny"
        timing.extra[code] = True
        self._finish_timing(timing)
        self._done_summary = None
        self._refused_turn = True
        self.interrupt("command rejected")
        if self._recoveries < MAX_RECOVERIES:
            self._recoveries += 1
            self.feedback.append(why)
        else:
            self.killswitch.trigger(stop_reason(line, code, {}))

    async def report(self, timing):
        cmd_id = timing.extra.get("cmd_id")
        if cmd_id is None:
            # Refused in the brain before it got a command id (a system
            # shortcut in Background mode, guide mode, a drawing past its
            # limit): the client never ran it, so there is nothing to time.
            # Outside dry-run such a line still gets an app-response watcher,
            # and report_updates used to crash the task here (public #1226).
            return
        c = timing.clocks()
        await self.executor.s.emit(
            "clock.report",
            cmd_id=cmd_id,
            obs=c["observation"],
            net=c["transport"],
            inf=c["inference"],
            line=c["line"],
            disp=c["dispatch"],
            app=c["app_response"],
            fb=c["feedback"],
        )

    async def report_updates(self):
        """Re-send clocks that gained app response or feedback since."""
        for t in self.timings:
            if t.app_response_t is not None and t.extra.get("reported") != (
                t.app_response_t,
                t.feedback_t,
            ):
                await self.report(t)
                t.extra["reported"] = (t.app_response_t, t.feedback_t)

    async def _turn(self, turn):
        result = await super()._turn(turn)
        await self.report_updates()
        return result

    async def run(self, task):
        result = await super().run(task)
        await self.report_updates()
        return result

    async def raw(self, lines):
        frame = self.ring.newest()
        if not frame or not lines:
            raise ValueError("need a frame and at least one command")
        # The table read for this frame, as a planner turn waits for it
        # (BrainLoop._turn): the client sends it just after the frame.
        reads = self.elements and not all(PLAIN.fullmatch(line) for line in lines)
        table = await self.elements.wait_for(frame.seq, frame.width, frame.height) if reads else None
        lines = [named.line(line, table) or line if line.startswith("press @") else line for line in lines]
        commands = [parse_line(line, width=frame.width, height=frame.height, elements=table) for line in lines]
        if any(not isinstance(c, Command) or "\n" in line or "\r" in line for c, line in zip(commands, lines)):
            raise ValueError("invalid command batch")
        self.task = "Direct commands"
        # The gate names what a pixel click lands on from this table (a
        # password field, a Pay button), as in a model turn.
        self.table, self._table_for = table, frame.seq
        # Keys an earlier act holds down turn these lines into chords, as in a turn.
        self._planned_held = set(self.gate.held)
        with self.acting():
            try:
                for i, cmd in enumerate(commands, 1):
                    if self.elements and not PLAIN.fullmatch(cmd.raw):
                        # The gate names what a pixel click lands on from this
                        # table (`_plan`, then the name and dialog floors). A
                        # direct command has no task words for the offline
                        # decider to score, so without it a click on Send ran
                        # as an ordinary click (public #1573). Each line reads
                        # the table for the newest frame: an earlier line of
                        # the batch may have opened a dialog.
                        newest = self.ring.newest() or frame
                        self.table = await self.elements.wait_for(newest.seq, frame.width, frame.height)
                        self._table_for = newest.seq
                    t = self.clock.now()
                    await self._dispatch(cmd, ActionTiming(1, i, cmd.raw, frame.t, t, t, t, t), frame)
                    last = self.timings[-1].extra
                    if self.interrupted.is_set() or last["verdict"] == "deny" and not last.get("soft"):
                        break
            finally:
                # MCP act, Live act and Insert end here, and the caller then goes
                # back to Listening: never leave the mouse button down.
                await self._let_go_bounded("direct commands ended")
        return self.confirmed

    async def _release_after_stalled_move(self):
        """The move back stalled: send `release mouse` without waiting for
        its acknowledgement. The client runs lines in order, so the button
        goes up after the move, where it went down."""
        s = self.executor.s
        frame = self.ring.newest()
        if s.local or frame is None:
            return
        s.serial += 1
        s.cmd_id = f"c_{s.serial:012d}"
        item = dict(cmd_id=s.cmd_id, line="release mouse", seq=frame.seq, frame_seq=frame.seq, mode=s.mode)
        await s.emit("computer.commands", cmds=[item])
