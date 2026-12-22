"""Spoken window commands, with a simulated Mac and acknowledged key presses."""

import asyncio

import pytest

from freefall import apps, instant
from freefall.server import windows
from test_apps import NAMES, session


def match(text, **options):
    defaults = dict(names=NAMES, app="Claude", spoken=True, drive=True, platform="macos")
    return instant.match(text, **{**defaults, **options})


@pytest.mark.parametrize("text, action", [
    ("move this to the left", "left"), ("move this window to the right", "right"),
    ("put this on the left half", "left"), ("put it on the right side", "right"),
    ("snap this to the right half of the screen", "right"), ("tile this window left", "left"),
    ("snap it right", "right"), ("tile this on the left side of the screen", "left"),
    ("left half", "left"), ("right half", "right"), ("maximize this", "fill"),
    ("maximise this window", "fill"), ("make it bigger", "fill"), ("fill the screen", "fill"),
    ("make it fill the screen", "fill"), ("center this window", "center"),
    ("centre it", "center"), ("put it back", "restore"), ("maximize Notes", "fill"),
    ("center Chrome", "center"), ("move Claude to the right half", "right"),
    ("put Chrome on the left", "left"), ("put Google Chrome on the right", "right"),
    ("tile Notes left", "left"), ("snap Word to the right", "right"),
    ("put my two Claude windows side by side", "both"), ("both Claude windows side by side", "both"),
    ("arrange my 2 Notes windows side by side", "both"), ("two Chrome windows side by side", "both"),
    ("Claude chat on the left and Claude code on the right", "chat"),
    ("chat on the left and code on the right", "chat"), ("code left, chat right", "code"),
    ("Claude code right and Claude chat left", "chat"), ("swap them", "swap"),
    ("swap the windows", "swap"), ("clean up my screen", "hide"), ("tidy my screen", "hide"),
    ("hide everything else", "hide"), ("only show Claude and Chrome", "hide"),
    ("put Cloud on the left", "left"), ("maximize Clawed", "fill"),
    ("both cloud windows side by side", "both"), ("Hey, could you center this window?", "center"),
])
def test_windows(text, action):
    intent = match(text)
    assert intent and (intent.kind, intent.text) == ("window", action)


@pytest.mark.parametrize("text", [
    "what is a window function", "close the left window", "move this file to the left folder",
    "write a note about the right side", "close both Claude windows", "close the right window",
    "please close this window", "don't move this to the left", "move this file to the left",
    "put this folder on the right", "put the cursor on the left", "snap this photo",
    "tile the floor", "move the left window", "maximize profits", "center the paragraph",
    "fill the screen with text", "make it bigger and save", "make the text bigger",
    "left", "right", "half", "right side", "is this the left half", "put it back in Notes",
    "swap them and send", "what does swap them mean", "clean up my files", "tidy my desktop",
    "hide everything", "only show Claude and unknown", "only show Free Fall and Chrome",
    "maximize free fall", "tile Freefall left", "both Free Fall windows side by side",
    "free fall left and Chrome right", "move Unknown to the right", "put this on the right and send",
    "close Claude left and Chrome right", "open the left window and close the right window",
    "two Claude windows", "three Claude windows side by side", "center this window in a note",
    "do not hide everything else", "click the left window and move it to the left half",
])
def test_not_windows(text):
    assert match(text) is None


def test_scope_and_collisions():
    for options in (dict(spoken=False), dict(drive=False), dict(platform="windows")):
        assert match("maximize Notes", **options) is None
    assert match("left half", app="Freefall") is None
    assert match("chat left and code right", app="Notes", names=NAMES + ("Code",)) is None
    assert match("maximize Cloud", names=("Chrome",)) is None
    assert match("maximize Clawed", names=NAMES + ("Cloud",)) is None
    assert match("maximize Cloud", names=NAMES + ("Cloud",)).keys == ("Cloud",)
    assert match("maximize Cloud").keys == ("Claude",)
    assert match("Cloud left and Chrome right").keys == ("Claude", "Google Chrome")
    assert match("Clawed left and Chrome right", names=NAMES + ("Cloud",)) is None
    assert match("chat left and code right", app="Notes", names=NAMES + ("Chat", "Code")) is None


LEFT, RIGHT, NEXT = "press control+fn+left", "press control+fn+right", "press cmd+grave"


@pytest.mark.parametrize("case", ["pair", "one", "stop", "lost", "title", "named", "missing", "hide", "swap", "late", "changed", "other"])
def test_window_session(monkeypatch, case):
    async def run():
        events = []
        s = session(monkeypatch, events)
        s.state["frontmost_app"] = "Claude"
        monkeypatch.setattr(windows, "FOCUS_WAIT", 1 if case == "late" else 0)
        monkeypatch.setattr(apps, "running", lambda name: True)
        brain = s.brain

        def build(**kwargs):
            nonlocal active
            active = brain(**kwargs)
            return active

        active = None
        s.brain = build

        checks = 0

        def front(pair):
            nonlocal checks
            checks += 1
            switched = events.count(NEXT) % 2 and case != "one"
            name = "Claude"
            if case == "named" or (case == "lost" and switched):
                name = "Notes"
            if (case == "late" and checks > 1) or (case == "changed" and checks == 1):
                name = "Notes"
            roles = {"title": ("code", None), "other": (None, "chat")}.get(case, ())
            return name, (10, 2 if switched else 1) if pair else None, roles

        monkeypatch.setattr(windows, "front_window", front)
        send = s.request

        async def request(*args, **kwargs):
            result = await send(*args, **kwargs)
            if case == "stop" and events == [LEFT]:
                active.interrupted.set()
            return result

        s.request = request
        try:
            text = {"named": "maximize Notes", "missing": "maximize Notes", "hide": "only show Claude and Chrome",
                    "swap": "swap them", "late": "maximize Notes", "changed": "maximize Notes"}.get(case, "Claude chat left and Claude code right")
            await s.heard(text)
            await s.job
            if case == "pair":
                assert events[:3] == [LEFT, NEXT, RIGHT]
                assert "may be swapped" in events[3]
                before = len(events)
                await s.heard("swap the windows")
                await s.job
                assert events[before:] == [LEFT, NEXT, RIGHT]
                assert s.window_pair == ("Claude", (10, 2), (10, 1))
            elif case == "one":
                assert events[:2] == [LEFT, NEXT] and "second Claude" in events[2]
                assert not s.window_pair
            elif case == "stop":
                assert events == [LEFT]
            elif case == "lost":
                assert events[:2] == [LEFT, NEXT] and "Claude did not" in events[2]
            elif case in ("title", "other"):
                assert events == [RIGHT, NEXT, LEFT]
            elif case in ("named", "late"):
                assert events == ['open "Notes"', "press control+fn+f"]
            elif case == "changed":
                assert events == ['open "Notes"']
                assert "Notes did not stay in front" in s.failed[1]
            elif case == "missing":
                assert events == ['open "Notes"', 'say "Notes did not come forward."']
            elif case == "hide":
                assert events == ['open "Claude"', "press cmd+option+h", 'open "Google Chrome"']
            else:
                assert len(events) == 1 and "haven't tiled" in events[0]
        finally:
            await s.close()

    asyncio.run(run())


@pytest.mark.parametrize("text, chord", [
    ("left half", "control+fn+left"), ("right half", "control+fn+right"),
    ("maximize this", "control+fn+f"), ("center it", "control+fn+c"),
    ("put it back", "control+fn+r"), ("tidy my screen", "cmd+option+h"),
])
def test_chords(monkeypatch, text, chord):
    from brain_host import as_brain_host
    from freefall.commands import parse_line

    as_brain_host(monkeypatch, "macos")
    lines = instant.plan(match(text), 800, 600)
    assert lines == ["press " + chord]
    assert parse_line(lines[0]).args["keys"] == chord.split("+")
    assert parse_line(NEXT).args["keys"] == ["cmd", "`"]


def test_front_window_filters_other_processes_and_overlays(monkeypatch):
    import sys
    from types import SimpleNamespace

    monkeypatch.setattr(windows, "MacFrontApp", lambda: SimpleNamespace(front_pid=lambda: 7, app_name=lambda pid: "Claude"))
    rows = [
        dict(pid=4, layer=0, alpha=1, number=1),
        dict(pid=7, layer=2, alpha=1, number=2),
        dict(pid=7, layer=0, alpha=0, number=3),
        dict(pid=7, layer=0, alpha=1, number=4, title="Claude Code"),
        dict(pid=7, layer=0, alpha=1, number=5, title="Chat"),
    ]
    monkeypatch.setitem(sys.modules, "Quartz", SimpleNamespace(
        CGWindowListCopyWindowInfo=lambda *_: rows, kCGWindowListOptionOnScreenOnly=1, kCGNullWindowID=0,
        kCGWindowOwnerPID="pid", kCGWindowLayer="layer", kCGWindowAlpha="alpha", kCGWindowNumber="number",
        kCGWindowName="title",
    ))
    assert windows.front_window(True) == ("Claude", (7, 4), ("code", "chat"))


@pytest.mark.parametrize("text, action", [
    ("a move this window to the left of the screen", "left"),
    ("Sorry my bad, move this window to the right half of the screen.", "right"),
    ("Yeah, move this window to the left of the screen.", "left"),
    ("Actually, maximize this window", "fill"),
])
def test_what_was_really_said(text, action):
    assert match(text) == instant.Intent("window", text=action)


@pytest.mark.parametrize("text", ["No, move this window to the left?? or not", "Sorry about the window on the left", "yeah no"])
def test_fillers_do_not_make_a_command(text):
    assert match(text) is None or match(text).kind != "window"


def test_window_chords_skip_only_the_risk_question(monkeypatch):
    from brain_host import as_brain_host
    from freefall.commands import parse_line
    from freefall.safety.gate import SafetyGate

    as_brain_host(monkeypatch, "macos")
    mac = SafetyGate(None, platform="macos")
    for chord in ("control+fn+left", "control+fn+right", "control+fn+f", "control+fn+c", "control+fn+r",
                  "cmd+grave", "cmd+option+h", "cmd+h"):
        line = parse_line("press " + chord)
        assert not mac.needs_risk_check(line)
        assert mac.needs_risk_check(line, held=["shift"])
    for chord in ("cmd+w", "cmd+q", "cmd+option+w", "control+fn+q", "cmd+option+escape", "control+fn+left+cmd"):
        assert mac.needs_risk_check(parse_line("press " + chord))
