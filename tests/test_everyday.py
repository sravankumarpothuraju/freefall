"""Whisper transcripts and the exact lines passed to the gate."""

import asyncio
import time

import pytest

from brain_host import as_brain_host
from freefall import instant
from freefall.commands import parse_line
from freefall.safety.gate import SafetyGate

APPS = ("Notes", "Nuts", "Google Chrome", "Safari", "Calculator", "Mail", "Claude",
        "Microsoft Word", "RustDesk", "Finder", "Freefall", "System Settings")
NOTES = ['open "Notes"']
CHROME = ['open "Google Chrome"']
QUIT = NOTES + ["press cmd+q"]
GOOGLE = 'open "https://www.google.com/search?q='
CASES = [
    ("Open Notes.", NOTES),
    ("Hey, open Nodes.", NOTES),
    ("Um, could you open Notes for me?", NOTES),
    ("Okay so, please open Chrome now.", CHROME),
    ("Hey Freefall, can you open Crome?", CHROME),
    ("Okay, so open Notes, please.", NOTES),
    ("Can you please open the Notes app for me now?", NOTES),
    ("Please, open Downloads.", ['open "Downloads"']),
    ("Open Blorpy.", ['open "Blorpy"']),
    ("Switch to Notes.", NOTES),
    ("Switch to Clawed for me.", ['open "Claude"']),
    ("Go to Chrome.", CHROME),
    ("Launch Rush Desk.", ['open "RustDesk"']),
    ("Start Calculator.", ['open "Calculator"']),
    ("Bring up Word.", ['open "Microsoft Word"']),
    ("Show me Notes.", NOTES),
    ("Could you bring up the Notes app?", NOTES),
    ("Hey, launch Restedisk.", ['open "RustDesk"']),
    ("Open Notes and Chrome for me.", NOTES + CHROME),
    ("Close Nodes and open Chrome now.", QUIT + CHROME),
    ("Close Notes.", QUIT),
    ("Quit Notes.", QUIT),
    ("Exit Nodes.", QUIT),
    ("Could you quit Notes for me?", QUIT),
    ("Hey, volume up.", ["press volumeup"] * 2),
    ("Turn the volume down, please.", ["press volumedown"] * 2),
    ("Okay so, scroll down a bit.", ["scroll 10 20 0 120"]),
    ("Can you scroll up a page?", ["scroll 10 20 0 -680"]),
    ("Um, double click here.", ["double 10 20"]),
    ("Hey, click.", ["click 10 20"]),
    ("Press escape for me.", ["press escape"]),
    ("Next tab, please.", ["press control+tab"]),
    ("Go to the previous tab now.", ["press control+shift+tab"]),
    ("New tab.", ["press cmd+t"]),
    ("Can you open a new tab?", ["press cmd+t"]),
    ("Close tab.", ["press cmd+w"]),
    ("Close this tab for me.", ["press cmd+w"]),
    ("Hey, close the tab.", ["press cmd+w"]),
    ("Reopen tab.", ["press cmd+shift+t"]),
    ("Reopen the last closed tab.", ["press cmd+shift+t"]),
    ("Reload.", ["press cmd+r"]),
    ("Could you refresh this page?", ["press cmd+r"]),
    ("Go back.", ["press cmd+["]),
    ("Hey, go forward.", ["press cmd+]"]),
    ("Minimise this window.", ["press cmd+m"]),
    ("Minimize the window for me.", ["press cmd+m"]),
    ("Full screen.", ["press control+cmd+f"]),
    ("Go full screen.", ["press control+cmd+f"]),
    ("Copy.", ["press cmd+c"]),
    ("Please copy that.", ["press cmd+c"]),
    ("Paste.", ["press cmd+v"]),
    ("Can you paste it?", ["press cmd+v"]),
    ("Undo that.", ["press cmd+z"]),
    ("Okay, select all.", ["press cmd+a"]),
    ("Hey, zoom in.", ["press cmd+="]),
    ("Search YouTube for Nodes.", ['open "https://www.youtube.com/results?search_query=Nodes"']),
    ("Could you search YouTube for C++ tips?", ['open "https://www.youtube.com/results?search_query=C%2B%2B+tips"']),
    ("Search for Rush Desk on Google.", [GOOGLE + 'Rush+Desk"']),
    ("Google Nodes, please.", [GOOGLE + 'Nodes"']),
    ("Google Nodes.", [GOOGLE + 'Nodes"']),
    ("Look up Rust Disk.", [GOOGLE + 'Rust+Disk"']),
    ("Hey, look up C++ now.", [GOOGLE + 'C%2B%2B+now"']),
    ("Open Chrome and search for Nodes.", [GOOGLE + 'Nodes"']),
    ("Open Crome and search for Rust Disk.", [GOOGLE + 'Rust+Disk"']),
    ("Open Safari and search for cats.", [GOOGLE + 'cats"']),
    ("Open youtube.com.", ['open "https://youtube.com"']),
    ("Open YouTube.", ['open "https://www.youtube.com"']),
    ("Open Gmail.", ['open "https://mail.google.com"']),
    ("Can you open Gmail for me?", ['open "https://mail.google.com"']),
    ("Hey, type Nodes now.", ['type "Nodes now"']),
    ("Type ‘hello’.", ['type "‘hello’"']),
    ('Um, type "Open Nodes for me".', ['type "Open Nodes for me"']),
    ("Hey, ask Claude where is Rush Desk now?", ['open "https://claude.ai/new?q=where+is+Rush+Desk+now%3F"']),
    ("Okay so, calculate 25 times 4.", ['open "Calculator"', "wait 400", "press escape", "press escape", 'type "25*4="']),
    ("Hey, Notes and Chrome side by side.", NOTES + ["press control+fn+left"] + CHROME + ["press control+fn+right"]),
    ("Mute.", ["press mute"]),
    ("Unmute.", ["press mute"]),
    ("Volume to the max.", None),
    ("Don't close Notes.", None),
    ("Hey, don’t open Chrome.", None),
    ("Could you not quit Notes?", None),
    ("Never paste that.", None),
    ("Write an email that says open Notes.", None),
    ("Tell Sam to close the tab.", None),
    ("I said go back.", None),
    ("What does select all do?", None),
    ("Is Notes open?", None),
    ("How do I reopen a tab?", None),
    ("Can you explain how to copy?", None),
    ("Can you see my screen?", None),
    ("Open Notes or Mail.", None),
    ("Open Notes. Close Mail.", None),
    ("Open Notes then delete everything.", None),
    ("Open Notes and type hello.", None),
    ("Open Notes and search for cats.", None),
    ("Look up at the screen and tell me what it says.", None),
    ("Look up at the top.", None),
    ("Search for Priya in contacts.", None),
    ("Search for the invoice in my downloads.", None),
    ("Search for the login button.", None),
    ("Search for this file.", None),
    ("Look up Kafka and explain it to me.", None),
    ("Search for Kafka and tell me what it is.", None),
    ("Open Google.", ['open "https://www.google.com"']),
    ("Can you open GitHub?", ['open "https://github.com"']),
    ("Search for the best laptop in 2026.", [GOOGLE + 'the+best+laptop+in+2026"']),
    ("Look up how to find a file in Java.", [GOOGLE + 'how+to+find+a+file+in+Java"']),
    ("Open Chrome and pay my bill.", None),
    ("Open Chrome and search for cats and click the first result.", None),
    ("Open Settings and turn on dark mode.", None),
    ("Turn off Wi-Fi.", None),
    ("Change the volume to fifty percent.", None),
    ("Send it now.", None),
    ("Delete this tab.", None),
    ("Pay Anna.", None),
    ("Copy and paste.", None),
    ("Paste and send.", None),
    ("Undo the payment.", None),
    ("Copy my password.", None),
    ("Close all tabs.", None),
    ("Close this window.", None),
    ("Exit Finder.", None),
    ("Quit Freefall.", None),
    ("Exit Nots.", None),
    ("Switch to Nots.", None),
    ("Launch Blorpy.", None),
    ("Start a timer.", None),
    ("Go to the next meeting.", None),
    ("Show me my emails.", None),
    ("Bring up Notes and send a message.", None),
    ("Search YouTube for cats then share it.", None),
    ("Look up my contacts.", None),
    ("Look up the invoice in Gmail.", None),
    ("Google this.", None),
    ("Search for cats.", [GOOGLE + 'cats"']),
    ("Go back to the inbox.", None),
    ("Reload and log in.", None),
    ("Forward.", None),
    ("Select all and delete.", None),
]


def match(text, **kwargs):
    options = dict(platform="macos", spoken=True, drive=True, names=APPS, app="Safari",
                   browser=lambda: "/Applications/Google Chrome.app")
    return instant.match(text, **{**options, **kwargs})


@pytest.mark.parametrize("text, expected", CASES)
def test_everyday(text, expected):
    intent = match(text)
    assert (instant.plan(intent, 1200, 800, (10, 20)) if intent else None) == expected


@pytest.mark.parametrize("app", [None, "Mail", "Xcode"])
@pytest.mark.parametrize("text", ["Close tab.", "Reopen tab.", "New tab.", "Reload.", "Go back.", "Go forward."])
def test_browser_only(text, app):
    assert match(text, app=app) is None


@pytest.mark.parametrize("text", ["Hey, open Nodes.", "Launch Nodes.", "Close tab.", "Copy.", "Look up cats."])
def test_only_spoken_mac_drive(text):
    for options in (dict(spoken=False), dict(drive=False), dict(platform="windows")):
        assert match(text, **options) is None


def test_apps_before_sites():
    assert match("Open Gmail.", names=APPS + ("Gmail",)).text == "Gmail"
    assert match("Open YouTube.", spoken=False).text == "YouTube"


def test_matching_time():
    for text, _ in CASES + SEQUENCES:
        times = []
        for _ in range(3):
            start = time.perf_counter()
            match(text)
            times.append(time.perf_counter() - start)
        assert min(times) < 0.005, text


@pytest.mark.parametrize("prefix, unit", [
    ("", "Okay, so, "),
    ("Hey, ", "can you "),
    ("Scroll down ", "now, "),
    ("Open ", " and searc"),
    ("Open Notes", " "),
    ("Switch to ", " app"),
    ("Reopen the ", "last "),
    ("Search YouTube for ", "x "),
    ("Look up ", "x "),
    ("Minimize ", "Ratch Desk and "),
    ("Hide Notes", ", then "),
    ("Google cats ", "and "),
    ("Search for x", " "),
])
@pytest.mark.parametrize("size", [280, 1900])
def test_padded_misses_stay_fast(prefix, unit, size):
    # Like test_instant's padded requests, use the best of three on a busy runner.
    text = prefix + unit * (size // len(unit)) + "and delete it."
    times = []
    for _ in range(3):
        start = time.perf_counter()
        assert match(text) is None
        times.append(time.perf_counter() - start)
    assert min(times) < 0.005, prefix


@pytest.mark.parametrize("text, expected", [
    ("Hey, type Don’t  change this.", 'type "Don’t  change this"'),
    ("Okay, google Nodes  for me.", GOOGLE + 'Nodes++for+me"'),
    ("Ask Claude can you help  me please?", 'open "https://claude.ai/new?q=can+you+help++me+please%3F"'),
    ("Hey, open example.com/a?b=1.", 'open "https://example.com/a?b=1."'),
    ("Search for Nodes on Google for me.", GOOGLE + 'Nodes"'),
    ("Open youtube.com, please.", 'open "https://youtube.com"'),
    ("Hey, open example.com/a, please.", 'open "https://example.com/a"'),
])
def test_only_strip_wrappers(text, expected):
    assert instant.plan(match(text), 1200, 800) == [expected]


def test_close_tab_still_needs_approval(monkeypatch):
    as_brain_host(monkeypatch, "macos")
    (line,) = instant.plan(match("Hey, close this tab."), 1200, 800)
    verdict = asyncio.run(SafetyGate(platform="macos").check(parse_line(line)))
    assert verdict.action == "confirm"
    assert verdict.reason == "quits or closes: cmd+w"


HIDE_CHROME = CHROME + ["press cmd+h"]
HIDE_NOTES = NOTES + ["press cmd+h"]
HIDE_RUST = ['open "RustDesk"', "press cmd+h"]


MIN_RUST = ['open "RustDesk"', "press cmd+m"]
MIN_CHROME = CHROME + ["press cmd+m"]
MIN_NOTES = NOTES + ["press cmd+m"]


SEQUENCES = [
    ("Minimize Ratch Desk.", MIN_RUST),
    ("Minimise Chrome.", MIN_CHROME),
    ("Hide Notes.", HIDE_NOTES),
    ("Minimize RustDesk, minimize Chrome.", MIN_RUST + MIN_CHROME),
    ("Minimize Chrome and Notes.", MIN_CHROME + MIN_NOTES),
    ("Hide Ratch Desk, Chrome, and Notes.", HIDE_RUST + HIDE_CHROME + HIDE_NOTES),
    ("Minimise this.", ["press cmd+m"]),
    ("Minimize it.", ["press cmd+m"]),
    ("Open Notes, Chrome and Calculator.", NOTES + CHROME + ['open "Calculator"']),
    ("Open Chrome and then new tab, reload.", CHROME + ["press cmd+t", "press cmd+r"]),
    ("Switch to Safari then go back and go forward.", ['open "Safari"', "press cmd+[", "press cmd+]"]),
    ("Hide Notes then volume down.", HIDE_NOTES + ["press volumedown"] * 2),
    ("Scroll down and volume up.", ["scroll 10 20 0 360"] + ["press volumeup"] * 2),
    ("Search for fish and chips.", [GOOGLE + 'fish+and+chips"']),
    ("Volume up, then google fish and chips.", ["press volumeup"] * 2 + [GOOGLE + 'fish+and+chips"']),
    ("Open Chrome and search for fish and chips.", [GOOGLE + 'fish+and+chips"']),
    ("Open Notes, search YouTube for fish and chips.", NOTES + ['open "https://www.youtube.com/results?search_query=fish+and+chips"']),
    ("Open Notes, Google Chrome and Calculator.", NOTES + CHROME + ['open "Calculator"']),
    ("Hide Notes, then open Chrome and search for fish and chips.", HIDE_NOTES + [GOOGLE + 'fish+and+chips"']),
    ("Volume up and google Nodes now.", ["press volumeup"] * 2 + [GOOGLE + 'Nodes+now"']),
    ("Hide Finder.", None),
    ("Minimise Finder and Chrome.", None),
    ("Open Chrome then please press cmd+t.", None),
    ("Hide Notes then change my settings.", None),
    ("Search for contacts in Mail.", None),
    ("Hide Notes and send my email.", None),
    ("Open Notes and hide Freefall.", None),
    ("Hide Notes then reload.", None),
    ("Minimize Freefall.", None),
    ("Hide Nots.", None),
    ("Hide Blorpy.", None),
    ("Minimize Notes and Blorpy.", None),
    ("Hide Notes and Finder.", None),
    ("Hide Notes then quit Chrome.", None),
    ("Close Notes then open Chrome.", None),
    ("Open Chrome then close tab.", None),
    ("Open Notes then reload.", None),
    ("Open Notes then type hello.", None),
    ("Open Notes then dictate hello.", None),
    ("Scroll down and click.", None),
    ("Scroll down then press cmd+t.", None),
    ("Open Blorpy then scroll down.", None),
    ("Open Notes, Chrome, Mail and Calculator.", None),
    ("Google cats and reload.", None),
    ("Google cats then scroll down.", None),
    ("Look up cats and pay Anna.", None),
    ("Volume up, google cats and hide Notes.", None),
    ("Hide Notes and delete everything.", None),
    ("Open Notes then paste.", None),
    ("Hide Notes and.", None),
]


@pytest.mark.parametrize("text, expected", SEQUENCES)
def test_spoken_sequence(text, expected):
    intent = match(text)
    assert (instant.plan(intent, 1200, 800, (10, 20)) if intent else None) == expected
    if expected:
        assert match(text, spoken=False) is None
        assert match(text, drive=False) is None
        assert match(text, platform="windows") is None


@pytest.mark.parametrize("missing, fail, expected", [
    ("Google Chrome", None, ['say "Google Chrome is not open"']),
    (None, 'open "RustDesk"', ['open "RustDesk"']),
    (None, "press cmd+m", MIN_RUST),
    (None, 'open "Google Chrome"', MIN_RUST + CHROME),
    (None, None, MIN_RUST + MIN_CHROME),
])
def test_minimize_sequence(monkeypatch, missing, fail, expected):
    from test_apps import session
    from freefall import apps

    async def run():
        events = []
        s = session(monkeypatch, events, fail=fail)
        monkeypatch.setattr(apps, "running", lambda name: name != missing)
        try:
            await s.heard("Minimize Ratch Desk, minimize Chrome.")
            await s.job
            assert events == expected
            if fail:
                assert ("Google Chrome" if fail == CHROME[0] else "RustDesk") in s.failed[1]
        finally:
            await s.close()

    asyncio.run(run())


def test_hide_only_skips_risk_without_held_keys(monkeypatch):
    as_brain_host(monkeypatch, "macos")
    gate = SafetyGate(platform="macos")
    hide = parse_line("press cmd+h")
    assert not gate.needs_risk_check(hide)
    assert gate.needs_risk_check(hide, held=["option"])
    assert gate.needs_risk_check(hide, held=["mouse"])
    assert gate.needs_risk_check(parse_line("press cmd+shift+h"))


def test_scroll_must_move_before_next_step(monkeypatch):
    from test_apps import session

    async def run():
        events = []
        s = session(monkeypatch, events)
        s.cfg.app_response_timeout_s = 0.01
        try:
            await s.heard("Scroll down then open Notes.")
            await s.job
            assert events == ["scroll 40 30 0 360"]
            assert "Step 1" in s.failed[1]
        finally:
            await s.close()

    asyncio.run(run())
