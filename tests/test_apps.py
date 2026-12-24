"""Spoken app names and plain macOS Drive requests."""

import asyncio

import pytest

from brain_host import as_brain_host
from freefall import apps, instant
from freefall.config import Config
from freefall.server.session import Session
from freefall.types import Frame

NAMES = ("Notes", "RustDesk", "Claude", "Google Chrome", "Microsoft Word", "Finder", "Freefall", "Settings")
WINDOWS = "I want two windows, one is Claude code in the left and right side other window"


def match(text, *, names=NAMES, spoken=True, drive=True, platform="macos"):
    return instant.match(text, platform=platform, names=names, spoken=spoken, drive=drive)


@pytest.mark.parametrize("name, aliases", [
    ("Notes", "nodes|note"),
    ("RustDesk", "rush desk|rust disk|rusted disk|rusty desk|Rushdesk"),
    ("Claude", "claud|clawed|clawd|clod|claude app"),
    ("Google Chrome", "chrome|crome"),
    ("Microsoft Word", "word"),
])
def test_aliases(name, aliases):
    for alias in aliases.split("|"):
        assert apps.resolve(alias, NAMES) == name
        assert apps.resolve(alias, ()) is None
        assert match("open " + alias).text == name


def test_claude_code_is_a_place_in_the_claude_app():
    assert apps.resolve("claude code", NAMES) == "Claude"
    assert match("open claude code").text == instant.CLAUDE_CODE


def test_a_late_name_opens_the_app():
    # After 45 s "Chrome" no longer answers "which app on the right?".
    assert match("Chrome").text == "Google Chrome"


def test_exact_before_alias_and_spelling_margin():
    assert apps.resolve("Rush desk", ("Rushdesk", "RustDesk")) == "Rushdesk"
    assert apps.resolve("RUSH-desk", ("Rush Desk", "RustDesk")) == "Rush Desk"
    assert apps.resolve("Nots", ("Notes", "Nuts")) is None
    assert apps.resolve("Nots", ("Notes", "Nests")) is None
    assert apps.resolve("Nots", ("Notes", "Notion")) == "Notes"
    assert apps.resolve("Calcylater", ("Calculator",)) == "Calculator"
    assert apps.resolve("Saforo", ("Safari",)) is None


def test_vowels_misheard_in_a_longer_name():
    names = ("RustDesk", "Notes", "Calculator", "Google Chrome")
    for heard in ("Restedisk", "rested disk", "Roosted Esk"):
        assert apps.resolve(heard, names) == "RustDesk"
        assert apps.resolve(heard, names, spelling=False) is None
        assert apps.resolve(heard, names, spoken=False) is None
        assert apps.resolve(heard, (*names, "Rested Isk")) != "RustDesk"  # two alike: neither
    assert apps.resolve("Netas", names) is None  # too short to tell


def test_grow_is_chrome_only_where_an_app_is_named():
    assert match("Open nodes and grow.").keys == ("Notes", "Google Chrome")
    assert apps.hint("help my business grow", NAMES) is None


def test_hint_is_only_one_confident_name():
    # Ordinary words: an app name only right after "open".
    for request in ("change the last word to blue", "add a note about lunch"):
        assert apps.hint(request, (*NAMES, "Microsoft Word")) is None
    assert apps.resolve("word", ("Microsoft Word",)) == "Microsoft Word"
    assert apps.hint("open Rushdesk and connect to my PC", NAMES) == (
        '"Rushdesk" probably means the installed app RustDesk.'
    )
    assert apps.hint("use Google Chro me and nodes", NAMES).startswith('"Google Chro me"')
    for request in ("open Nots", "find nodes", 'type "open nodes and chrome"', "ask Claude about nodes",
                    "open https://nodes.com", "open RustDesk and connect to my PC"):
        assert apps.hint(request, NAMES) is None


def test_only_spoken_apps_change():
    assert match("open nodes", spoken=False).text == "nodes"
    assert match("open nodes", names=()).text == "nodes"
    assert match("open nodes", platform="windows").text == "nodes"
    assert match("open nodes folder") is None  # no such app or folder here: the model looks
    assert match("open ~/nodes").text == "~/nodes"
    assert match("open nodes.com").text == "https://nodes.com"
    assert match('open "nodes"') is None
    assert match('type "open nodes and chrome"') == instant.Intent("type", text="open nodes and chrome")
    assert match("ask Claude about nodes").text.endswith("about+nodes")
    assert match("search the web for nodes").text.endswith("q=nodes")
    assert match("nodes and chrome side by side").keys == ("Notes", "Google Chrome")
    assert match("nodes and chrome side by side", spoken=False).keys == ("nodes", "chrome")


@pytest.mark.parametrize("request_text", [
    "open Settings and turn on dark mode", "open RustDesk and connect to my PC", "find fish and chips",
    "open Notes and Chrome and unknown", "close Notes and open Chrome and open Word", "volume up and send",
    "open Notes and unknown", "close unknown and open Notes", "close Notes and open unknown",
    "close the tab", "close this", "close the window", "close it", "close Nots", "quit Finder",
    "close Freefall", "close Finder and open Notes", "quit Notes and open Chrome", "open nodes and ~/chrome",
])
def test_planner(request_text):
    assert match(request_text) is None


@pytest.mark.parametrize("text, lines", [
    ("open Notes and Chrome and Word", ['open "Notes"', 'open "Google Chrome"', 'open "Microsoft Word"']),
    ("volume up and louder", ["press volumeup"] * 4),
    ("open nodes and chrome", ['open "Notes"', 'open "Google Chrome"']),
    ("open nodes and open chrome", ['open "Notes"', 'open "Google Chrome"']),
    ("close nodes", ['open "Notes"', "press cmd+q"]),
    ("quit Notes", ['open "Notes"', "press cmd+q"]),
    ("close nodes and open chrome", ['open "Notes"', "press cmd+q", 'open "Google Chrome"']),
    ("volume up", ["press volumeup"] * 2),
    ("turn the volume up", ["press volumeup"] * 2),
    ("volume down", ["press volumedown"] * 2),
    ("louder", ["press volumeup"] * 2),
    ("quieter", ["press volumedown"] * 2),
])
def test_drive_commands(text, lines):
    assert instant.plan(match(text), 800, 600) == lines
    assert match(text, drive=False) is None
    assert match(text, platform="windows") is None
    if "nodes" in text:
        assert match(text, spoken=False) is None
        assert match(text, names=()) is None


def session(monkeypatch, events, *, approved=True, fail=None):
    as_brain_host(monkeypatch, "macos")
    monkeypatch.setattr(apps, "installed", lambda: NAMES)
    s = Session(Config(decider="fake"))
    s.local = False
    s.mode, s.consent, s.modes = "drive", True, {"drive"}
    s.ring.push(Frame(b"test", 80, 60, 0))

    async def request(key, kind, timeout, **data):
        if kind == "confirm.request":
            events.append("approval")
            return approved
        line = data["cmds"][0]["line"]
        events.append(line)
        return {"ok": line != fail, "error": "refused" if line == fail else None}

    s.request = request
    return s


@pytest.mark.parametrize("running, approved, fail, expected", [
    (False, True, None, ['say "Notes is not open"']),
    (True, True, 'open "Notes"', ['open "Notes"']),
    (True, False, None, ['open "Notes"', "approval"]),
    (True, True, "press cmd+q", ['open "Notes"', "approval", "press cmd+q"]),
    (True, True, None, ['open "Notes"', "approval", "press cmd+q", 'open "Google Chrome"']),
])
def test_quit_stops_at_any_failure(monkeypatch, running, approved, fail, expected):
    async def run():
        events = []
        s = session(monkeypatch, events, approved=approved, fail=fail)
        monkeypatch.setattr(apps, "running", lambda name: running)
        try:
            await s.heard("close nodes and open chrome")
            await s.job
            assert events == expected
        finally:
            await s.close()

    asyncio.run(run())


@pytest.mark.parametrize("text, report, note, stopped", [
    ("close nodes", "done", "Closed Notes", False),
    ("close nodes and open chrome", "done", "Closed Notes and opened Google Chrome", False),
    ("close nodes and open chrome", "still_open", "Notes is still open. It may be asking about unsaved work.", True),
    ("open nodes and chrome", None, "Opened Notes and Google Chrome", False),
])
def test_the_reply_says_what_the_mac_saw(monkeypatch, text, report, note, stopped):
    async def run():
        events = []
        s = session(monkeypatch, events)
        plain = s.request

        async def request(key, kind, timeout, **data):
            reply = await plain(key, kind, timeout, **data)
            if kind != "confirm.request":
                line = data["cmds"][0]["line"]
                reply["observed"] = {"quit": report} if line == "press cmd+q" else {"open": "app"}
            return reply

        s.request = request
        monkeypatch.setattr(apps, "running", lambda name: True)
        try:
            await s.heard(text)
            await s.job
            t = s.tasks.list()[0]
            assert s.tasks.notes(t.id)[-1] == note and (t.id in s.stopped) is stopped
            assert ('open "Google Chrome"' in events) is ("chrome" in text and not stopped)
        finally:
            await s.close()

    asyncio.run(run())


def test_only_the_next_spoken_name_completes_the_windows(monkeypatch):
    def front_window(pair):
        return ("Google Chrome" if 'open "Google Chrome"' in events else "Claude"), None, ()

    events = []
    monkeypatch.setattr("freefall.server.windows.front_window", front_window)

    async def run():
        s = session(monkeypatch, events)
        try:
            await s.heard(WINDOWS)
            await s.job
            assert events == ['say "Which app should go on the right?"']
            assert s.describe_mcp(s.tasks.list()[0])["outcome"] == "needs_input"
            await s.heard("Chrome")
            await s.job
            assert events[1:] == ['open "Claude"', "press control+fn+left",
                                  'open "Google Chrome"', "press control+fn+right"]
            assert s.pending_left is None
            await s.heard(WINDOWS)
            await s.job
            await s.heard("volume up")
            await s.job
            assert s.pending_left is None
        finally:
            await s.close()

    asyncio.run(run())


def test_installed_names_only_on_mac_cached_for_a_minute(monkeypatch):
    from types import SimpleNamespace

    folders = []
    clock = SimpleNamespace(monotonic=lambda: 0)
    host = SimpleNamespace(platform="linux")

    def entries(folder):
        folders.append(folder)
        if folder == "/Applications/Utilities":
            raise PermissionError
        return ["Notes.app", "Downloads", "Node.txt", "Claude.APP"]

    monkeypatch.setattr(apps, "os", SimpleNamespace(listdir=entries, path=apps.os.path))
    monkeypatch.setattr(apps, "time", clock)
    monkeypatch.setattr(apps, "sys", host)
    apps._scan.cache_clear()
    try:
        assert apps.installed() == () and not folders
        host.platform = "darwin"
        assert apps.installed() == apps.installed() == ("Claude", "Notes")
        assert folders == [
            "/Applications", "/Applications/Utilities", "/System/Applications",
            "/System/Applications/Utilities", apps.os.path.expanduser("~/Applications"),
        ]
        clock.monotonic = lambda: 61
        apps.installed()
        assert len(folders) == 10
    finally:
        apps._scan.cache_clear()


@pytest.mark.parametrize("spoken, age, text", [
    (False, 1, "Chrome"),
    (True, 1, "open Rushdesk and connect to my PC"),
    (False, 1, "open Rushdesk and connect to my PC"),
])
def test_planner_keeps_original_request(monkeypatch, spoken, age, text):
    async def run():
        events = []
        s = session(monkeypatch, events)
        s.pending_left = (s.clock.now() - age, "Claude")
        s.spoken = spoken
        planned = []

        async def plan(brain, task, routine):
            planned.append((task.title, brain.hints, brain.private_hints))

        s.plan = plan
        s.require_key = lambda spec: None
        monkeypatch.setattr("freefall.server.session.get_provider", lambda *args: object())
        try:
            await s.start(text, user=True)
            await s.job
            hint = ('"Chrome" probably means the installed app Google Chrome.' if text == "Chrome"
                    else '"Rushdesk" probably means the installed app RustDesk.')
            expected = [hint] if spoken else []
            assert planned == [(text, expected, expected)]
            assert not events and s.pending_left is None
        finally:
            await s.close()

    asyncio.run(run())


@pytest.mark.parametrize("text, expected", [
    ("open nodes", 'open "Notes"'),
    ("open clawed", 'open "Claude"'),
    ("open nodes and chrome", 'open "Notes"'),
])
def test_no_retry_or_second_open_after_failure(monkeypatch, text, expected):
    async def run():
        events = []
        s = session(monkeypatch, events, fail=expected)
        try:
            await s.heard(text)
            await s.job
            assert events == [expected]
            assert s.stopped
            if text == "open nodes":
                assert "heard 'nodes', opening Notes" in s.tasks.notes()
        finally:
            await s.close()

    asyncio.run(run())
