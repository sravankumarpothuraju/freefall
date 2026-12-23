"""Spoken Drive requests and the complete plan, before any desktop action."""

from statistics import median
from time import perf_counter

import pytest

from freefall import instant

APPS = ("Notes", "Google Chrome", "RustDesk", "Safari", "Calculator", "Finder", "Freefall", "Terminal")
NOTES = ['open "Notes"']
CHROME = ['open "Google Chrome"']
LEFT = ["press control+fn+left"]
RIGHT = ["press control+fn+right"]
UP = ["press volumeup"] * 2
DOWN = ["press volumedown"] * 2
MIN = ["press cmd+m"]
HIDE = ["press cmd+h"]
SUM = ['open "Calculator"', "wait 400", "press escape", "press escape", 'type "25*4="']
WEB = ['open "https://www.google.com/search?q=red+pandas"']
VIDEO = ['open "https://www.youtube.com/results?search_query=red+pandas"']

# Vary the surroundings independently of the command.
COMMANDS = [
    ("open Notes", NOTES),
    ("launch Chrome", CHROME),
    ("close Notes", NOTES + ["press cmd+q"]),
    ("quit Chrome", CHROME + ["press cmd+q"]),
    ("hide Notes", NOTES + HIDE),
    ("minimize Chrome", CHROME + MIN),
    ("minimise this window", MIN),
    ("turn the volume down", DOWN),
    ("volume up", UP),
    ("search the web for red pandas", WEB),
    ("search YouTube for red pandas", VIDEO),
    ("calculate 25 times 4", SUM),
    ("move this window to the left half", LEFT),
    ("put it on the right", RIGHT),
    ("make the left screen wider", ["resize left grow"]),
    ("make the right one smaller", ["resize right shrink"]),
    ("Notes and Chrome side by side", NOTES + LEFT + CHROME + RIGHT),
    ("open Notes and then put it on the right", NOTES + RIGHT),
    ("hide Notes, then volume up", NOTES + HIDE + UP),
    ("open Chrome then new tab and reload", CHROME + ["press cmd+t", "press cmd+r"]),
]
CASES = [
    (frame.format(command), lines)
    for command, lines in COMMANDS
    for frame in ("{}.", "Yeah, {}!", "um, can you {}?", "Sorry my bad, please {}, please.")
] + [
    ("I want left screen to be little bigger compared to the right screen.", ["resize left grow"]),
    ("I want this window to be little bigger compared to the right one.", ["resize left grow"]),
    ("Yeah, move this window to the left of the screen.", LEFT),
    ("Sorry my bad, move this window to the right half of the screen.", RIGHT),
    ("a move this window to the left of the screen", LEFT),
    ("Open Notes, then put it on the right", NOTES + RIGHT),
    ("Minimize RustDesk, minimize Chrome.", ['open "RustDesk"'] + MIN + CHROME + MIN),
    ("I want to open Notes for me.", NOTES),
    ("I want you to hide Chrome.", CHROME + HIDE),
    ("a minimize Notes for me", NOTES + MIN),
    ("Open Chrome for me, then move this window left.", CHROME + LEFT),
    ("Launch Notes and center it.", NOTES + ["press control+fn+c"]),
    ("Open Chrome, please, and then maximize it.", CHROME + ["press control+fn+f"]),
    ("Open Notes then minimize it.", NOTES + MIN),
    ("Hide Chrome for me and then open Notes.", CHROME + HIDE + NOTES),
    ("Volume down, um, open Chrome, then reload.", DOWN + CHROME + ["press cmd+r"]),
    ("Open Notes, Chrome and RustDesk.", NOTES + CHROME + ['open "RustDesk"']),
    ("Google red pandas.", WEB),
    ("Look up red pandas.", WEB),
    ("Search on YouTube for red pandas.", VIDEO),
    ("Left sixty percent.", ["resize left 60"]),
    ("Make them equal for me.", ["resize left 50"]),
    ("Chrome right and Notes left.", NOTES + LEFT + CHROME + RIGHT),
    ("Calculate 25 times 4 for me.", SUM),
]

PLANNER = [
    "How do I open Notes?", "Is Chrome open?", "What does minimize do?",
    "Can you explain how to hide Notes?", "Why is the left window bigger?",
    '"open Notes"', "“minimize Chrome”", "She said open Notes.", "Say 'hide Notes'",
    "open the second email", "open my last message", "open the first file",
    "delete the file and open Notes", "don't open Chrome", "please don't minimize Notes",
    "never hide Chrome", "can you not close Notes?", "send this to Sam", "pay the bill",
    "copy my password", "open my passwords", "search for my password", "run sudo ls",
    "open Terminal and run ls", "execute rm -rf /", "open Notes and send it",
    "open Notes then put it on the right and delete the file",
    "open Notes then delete the file then volume up", "volume up and pay Sam",
    "minimize Chrome and unknown", "hide Finder", "minimize Freefall",
    "open Notes then type my password", "open Notes, then press return",
    "make the text bigger", "move this file to the left", "open Blorpy then move it left",
    "hide Notes then move it left", "search YouTube for cats and pay Sam",
    "Google cats and move this window left", "search for cats and run sudo ls",
    "open Notes then open Chrome then volume up then volume down",
]
CASES.extend((text, "planner") for text in PLANNER)


def match(text):
    return instant.match(text, names=APPS, platform="macos", app="Safari", spoken=True, drive=True)


@pytest.mark.parametrize("text, expected", CASES)
def test_spoken_corpus(text, expected):
    intent = match(text)
    assert (instant.plan(intent, 1200, 800) if intent else "planner") == expected


def test_median_match_time():
    times = []
    for text, _ in CASES:
        start = perf_counter()
        match(text)
        times.append(perf_counter() - start)
    assert median(times) < 0.005


@pytest.mark.parametrize("text", [
    "Hide Chrome, then minimize it.",
    "Open Notes and then put it on the right and pay Sam.",
    "Volume down, then press\tcmd+m.",
    "Open Notes, then um, delete the file.",
    "Search YouTube for cats and please run sudo ls.",
    "Google cats and um delete the file.",
    "Google my password.",
    "Open 'Notes'.",
])
def test_no_partial_or_literal_action(text):
    assert match(text) is None


def test_window_follow_up_keeps_focus_check():
    text = "Open Notes, then put it on the right"
    assert match(text) == instant.Intent("window", text="right", keys=("Notes",))
    assert match("Open Freefall and put it on the right") is None
    assert instant.match(text, names=APPS, platform="macos", spoken=True, drive=False) is None
