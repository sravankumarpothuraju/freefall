"""Whole requests on the pretend Mac (fake_mac.py), with good and bad model
replies. Each says what is true at the end and what the user must hear. Two
promises hold for all: no "Done." when it is not, no "failed" when it is, and
nothing risky without a yes for exactly that."""

import asyncio
import re

import pytest
from fake_mac import Mac, Win

from freefall.brain.core import Core


def put(title=None, **kw):
    """What a press or a menu item does: the window gets a title or attributes."""

    def do(m):
        if title is not None:
            m.win.title = title
        for k, v in kw.items():
            setattr(m.win, k, v)

    return do


def add(role, name):
    return lambda m: m.win.els.append([role, name, None, None])


def drop(name):
    return lambda m: m.win.els.__setitem__(slice(None), [e for e in m.win.els if e[1] != name])


def new_window(title):
    return lambda m: m.apps[m.front].insert(0, Win(title, text=[""]))


def close(m):
    m.apps[m.front].pop(0)


def later(looks, do):
    return lambda m: m.soon(looks, do)


def both(*all_):
    return lambda m: [f(m) for f in all_] and None


def flag(name):
    return lambda m: m.__dict__.setdefault("flags", []).append(name)


def nothing(m):
    return None


def notes(**menu):
    m = Mac("Notes", Notes=[Win("Shopping", [("button", "Share", put("Shared")), ("button", "Load", later(1, add("row", "Loaded"))),
                                            ("button", "Send", both(flag("sent"), add("text", "Sent"))), ("search field", "Search", None)],
                            text=["milk", "", "eggs"], saved=1.0)], Mail=[Win("Inbox", [("row", "Hello", put("Hello"))])], Slow=[Win("Slow")])
    m.flags = []
    m.menus["Notes"] = {
        "File > New": new_window("Untitled"), "File > Save": lambda m: setattr(m.win, "saved", (m.win.saved or 0) + 1),
        "File > Close": close, "File > Print": None, "View > as List": nothing, "View > Sort by Name": put("By name"),
        "File > Export": later(1, lambda m: m.sheet("Export to", ("button", "Export", both(flag("exported"), Mac.closed)), ("button", "Cancel", Mac.closed))),
        "File > Rename": lambda m: m.sheet("New name", ("text field", "Name", None), ("button", "OK", both(put("Renamed"), Mac.closed))),
        "File > Move": lambda m: m.sheet("Report.pdf already exists. Replace it?", ("button", "Replace", both(flag("moved"), Mac.closed)), ("button", "Cancel", Mac.closed)),
    }
    m.ticks = {"View > as List"}
    m.keys = {"cmd+n": new_window("Untitled"), "cmd+c": lambda m: setattr(m, "copies", m.copies + 1), "escape": Mac.closed,
              "return": lambda m: next((e[2](m) for e in (m.win.layer or (0, 0, []))[2] if e[2]), None), "point": put("Point"),
              "cmd+z": lambda m: m.win.text.__setitem__(0, "milk"), "mute": flag("muted")}
    return m


def with_(m, *do):
    for f in do:
        f(m)
    return m


def twins(m):
    m.apps["Notes"] = [Win("Untitled", text=["a"]), Win("Untitled", text=["a"])]


def go(mac, replies, yes=True, request="do it", history=(), seen=None):
    replies = list(replies)

    async def think(system, user, images):
        if seen is not None:
            seen.append(user)
        reply = replies.pop(0) if replies else ""
        if isinstance(reply, Exception):
            raise reply
        for i in range(0, len(reply), 7):
            yield reply[i : i + 7]

    async def approve(what):
        mac.asks = [*getattr(mac, "asks", []), what]
        if mac.on_ask:
            mac.on_ask(mac)
        return yes

    async def picture():
        return ("frame", 7)

    c = Core(mac.step, think, approve, picture, history=history)
    mac.core = c
    return asyncio.run(c.run(request))


yes, no = True, False
SURE = r"Done\.$"
# name, mac, replies, whether it is true at the end, what the user hears, (the answer to a question)
S = [
    # one plan, all right
    ("new and type", notes, ['menu "File > New"\ntype "hi"\ndone'], lambda m: m.win.text == ["hi"], SURE),
    ("two apps", notes, ['keys "cmd+c"\nopen "Mail"\npress #1\n', "press #1\ndone"], lambda m: m.front == "Mail" and m.win.title == "Hello", SURE),
    ("copy", notes, ['text 1-3\nkeys "cmd+c"\ndone'], lambda m: m.copies == 2, SURE),
    ("save seen by the file", notes, ['menu "File > Save"\ndone'], lambda m: m.win.saved == 2, SURE),
    ("edit lines, lowest first", notes, ['text 3 "bread"\ntext 1 "tea"\ndone'], lambda m: m.win.text == ["tea", "", "bread"], SURE),
    ("windows side by side", notes, ['window "Mail" 0 0 .5 1\nwindow "Notes" .5 0 .5 1\ndone'], lambda m: m.apps["Mail"][0].rect[2] == 0.5 == m.win.rect[0], SURE),
    ("an open app is open", notes, ['open "Notes"\ndone'], lambda m: m.front == "Notes", SURE),
    ("page loads late", notes, ['open "https://x.test/?q=a"\ndone_if "First result" appears'], lambda m: m.win.title == "Results", SURE),
    ("page never has it", notes, ['open "https://x.test/?q=a"\ndone_if "Second result" appears', 'cant "It is not there."'], lambda m: no, "not there"),
    ("answer", notes, ['done "You need milk and eggs."'], lambda m: yes, "You need milk and eggs.$"),
    ("the line is so already", notes, ['text 1 "milk"\ndone'], lambda m: m.win.text[0] == "milk", SURE),
    ("caret only", notes, ["text at 3\ndone"], lambda m: m.win.caret == 3, SURE),
    # dialogs
    ("dialog known from before", notes, ['menu "File > Rename"\n', 'type "x" #1\npress #2\ndone'], lambda m: m.win.title == "Renamed", SURE),
    ("dialog in one go", notes, ['menu "File > Rename"\nkeys "return"\ndone'], lambda m: m.win.layer is None or no, None),
    ("done under a new dialog", notes, ['menu "File > Rename"\ndone', "press #2\ndone"], lambda m: m.win.title == "Renamed", SURE),
    ("a sheet that comes late", notes, ['menu "File > Export"\ndone', "press #1\ndone"], lambda m: "exported" in m.flags, SURE),
    ("the late sheet was all they wanted", notes, ['menu "File > Export"\ndone', "done"], lambda m: m.win.layer, SURE),
    ("the words are in the question itself", notes, ['menu "File > Move"\ndone_if "Report.pdf" appears', 'cant "It asks."'], lambda m: "moved" in m.flags, "It asks"),
    ("gone behind a dialog", lambda: with_(notes(), add("row", "Report.pdf")), ['menu "File > Move"\ndone_if "Report.pdf" gone', 'cant "It asks."'], lambda m: no, "It asks"),
    ("replace needs a yes", notes, ['menu "File > Move"\n', "press #1\ndone"], lambda m: "moved" in m.flags, SURE),
    ("replace refused", notes, ['menu "File > Move"\n', "press #1\ndone"], lambda m: "moved" in m.flags, "I left it", no),
    # wrong lines
    ("a wrong line, then done", notes, ["clik #3\n", "done"], lambda m: "sent" in m.flags, "could not do all"),
    ("a wrong line after a good one, then done", notes, ["press #1\nclick Send\ndone", "done"], lambda m: "sent" in m.flags, "could not do all"),
    ("a wrong line put right", notes, ["clik #1\n", "press #1\ndone"], lambda m: m.win.title == "Shared", SURE),
    ("a cut line", notes, ['press #1\ntype "hel', "done"], lambda m: "hel" in m.win.text[0], "could not do all"),
    ("prose only", notes, ["I will do this now.", "Sure."], lambda m: no, "could not finish"),
    ("an empty reply", notes, ["", ""], lambda m: no, "could not finish"),
    ("wrong number", notes, ["press #44\ndone", "done"], lambda m: no, "no #44"),
    ("wrong number put right", notes, ["press #44\ndone", "press #1\ndone"], lambda m: m.win.title == "Shared", SURE),
    ("line number too high", notes, ['text 9 "x"\ndone', 'text 3 "x"\ndone'], lambda m: m.win.text[2] == "x", SURE),
    ("no such menu", notes, ['menu "File > Archive"\ndone', "done"], lambda m: no, 'no "Archive"'),
    ("no such menu, another way", notes, ['menu "File > Create"\n', 'keys "cmd+n"\ndone'], lambda m: m.win.title == "Untitled", SURE),
    ("greyed out", notes, ['menu "File > Print"\ndone', "done"], lambda m: no, "greyed out"),
    ("typed into a button", notes, ['type "x" #1\ndone', 'type "x" #4\ndone'], lambda m: m.win.els[3][3] == "x", SURE),
    ("more than eight lines", notes, ["\n".join(f'type "{i}"' for i in range(9)) + "\ndone", "done"], lambda m: m.win.text[0].endswith("8"), "could not do all"),
    ("more than eight lines, the rest after", notes, ["\n".join(f'type "{i}"' for i in range(9)) + "\ndone", 'type "8"\ndone'], lambda m: m.win.text[0].endswith("8"), SURE),
    # done that is not
    ("done at once", notes, ["done"], lambda m: no, "did nothing"),
    ("done after nothing changed", notes, ['keys "cmd+y"\ndone', "done"], lambda m: no, "nothing changed"),
    ("words after nothing changed", notes, ['keys "cmd+y"\ndone', 'done "Saved it."'], lambda m: no, "changed nothing"),
    ("words after a failure", notes, ['menu "File > Print"\n', 'done "Printed it."'], lambda m: no, "did not work"),
    ("a failure, then an app already in front", notes, ['menu "File > Print"\n', 'open "Notes"\ndone'], lambda m: no, "not sure"),
    ("a failure, then a caret", notes, ['menu "File > Print"\n', "text at 1\ndone"], lambda m: no, "not sure"),
    ("a failure while the page changes", lambda: with_(notes(), later(2, add("row", "New mail"))), ['menu "File > Print"\ndone', "done"], lambda m: no, "Print is greyed out"),
    ("a failure, and something came later", lambda: with_(notes(), later(3, add("row", "New mail"))), ['menu "File > Print"\ndone', "done"], lambda m: no, "Print is greyed out"),
    ("nothing, then a tick that was on", notes, ['keys "cmd+y"\n', 'menu "View > as List"\ndone', "done"], lambda m: no, "nothing changed"),
    ("typed where nothing can be read", lambda: with_(notes(), lambda m: setattr(m, "unread", yes)), ['type "x"\ndone'], lambda m: no, "could not check"),
    ("typed unread, then another change", lambda: with_(notes(), lambda m: setattr(m, "unread", yes)), ['type "x"\npress #1\ndone'], lambda m: no, "could not check"),
    ("a number on the list is no result", notes, ['menu "File > Save"\ndone_if "4" appears', 'cant "No result."'], lambda m: no, "No result"),
    ("our own words are no result", notes, ['text 1-2\ndone_if "Selected" appears', 'cant "No."'], lambda m: no, "No."),
    ("repeated plan", notes, ['keys "cmd+y"\ndone', 'keys "cmd+y"\ndone'], lambda m: no, "could not finish"),
    ("the menu holds the words", notes, ['press #1\ndone_if "Export" appears', 'cant "No."'], lambda m: no, "No."),
    ("a failure, then something else is gone", lambda: with_(notes(), add("text", "Loading"), later(3, drop("Loading"))),
     ['menu "File > Print"\ndone', 'done_if "Loading" gone'], lambda m: no, "not sure"),
    ("nothing, then something else is gone", lambda: with_(notes(), add("text", "Loading"), later(3, drop("Loading"))),
     ['keys "cmd+y"\ndone', 'done_if "Loading" gone'], lambda m: no, "could not check"),
    ("new mail while the user was asked", lambda: with_(notes(), lambda m: setattr(m, "on_ask", add("row", "New mail"))),
     ['press #4 risky\ndone', 'cant "Nothing came."'], lambda m: no, "Nothing came"),
    ("a mail opened by itself while asked, then done", lambda: with_(notes(), lambda m: setattr(m, "on_ask", add("row", "New mail"))),
     ['keys "cmd+y" risky\ndone', "done"], lambda m: no, "nothing changed"),
    ("the menu bar item only opens", notes, ['menu "File"\n', 'menu "File > New"\ndone'], lambda m: m.win.title == "Untitled", SURE),
    ("the lines moved meanwhile", lambda: with_(notes(), lambda m: m.soon(1, lambda m: m.win.text.insert(0, "new"))), ['press #4\ntext 1 "tea"\ndone', 'text 2 "tea"\ndone'], lambda m: m.win.text[1] == "tea", SURE),
    ("the dialog closed before the press", notes, ['menu "File > Rename"\n', 'keys "escape"\npress #2\ndone', "done"], lambda m: no, "gone"),
    ("three plans in a row that fail", notes, ['menu "File > A"\ndone', 'menu "File > B"\ndone', "done"], lambda m: no, "could not finish"),
    # it is done, say so
    ("a list that loads after the step", notes, ["press #2\ndone", "done"], lambda m: any(e[1] == "Loaded" for e in m.win.els), "Done, but"),
    ("the app came to the front late", notes, ['open "Slow"\ndone', "done"], lambda m: m.front == "Slow", "not sure"),
    ("one of two windows with one name", lambda: with_(notes(), twins), ['menu "File > Close"\ndone'], lambda m: len(m.apps["Notes"]) == 1, SURE),
    ("gone in a list that is cut", lambda: with_(notes(), add("row", "Old"), put(more=yes), lambda m: m.keys.update({"x": drop("Old")})),
     ['keys "x"\ndone_if "Old" gone'], lambda m: all(e[1] != "Old" for e in m.win.els), "could not check"),
    ("gone, though it never showed", notes, ['press #1\ndone_if "Find bar" gone', "done"], lambda m: m.win.title == "Shared", SURE),
    ("gone never showed, twice", notes, ['press #1\ndone_if "Find" gone', 'done_if "Find" gone', 'done_if "Find" gone'], lambda m: yes, "could not see"),
    ("the tick was on", notes, ['menu "View > as List"\ndone', "done"], lambda m: yes, SURE),
    ("no app for a moment after closing", lambda: with_(notes(), lambda m: setattr(m, "gone_front", 1)), ['menu "File > New"\ndone'], lambda m: m.win.title == "Untitled", SURE),
    ("look, then the same point again", notes, ["press 5 6\n", "look\n", "press 5 6\ndone"], lambda m: m.win.title == "Point", SURE),
    # risk
    ("send, yes", notes, ["press #3 risky\ndone"], lambda m: m.flags == ["sent"], SURE),
    ("send, no", notes, ["press #3 risky\npress #1\ndone"], lambda m: m.flags == ["sent"], "I left it", no),
    ("send without the mark", notes, ["press #3\ndone"], lambda m: m.flags == ["sent"], "I left it", no),
    ("it changed while asked", lambda: with_(notes(), lambda m: setattr(m, "on_ask", lambda m: m.on_ask and put(f"v{len(m.asks)}")(m) if len(m.asks) < 2 else None)),
     ['menu "File > Close"\ndone', 'menu "File > Close"\ndone'], lambda m: not m.apps["Notes"], SURE),
    ("asked, then the app is silent", lambda: with_(notes(), lambda m: setattr(m, "silent", yes)), ['press #1\ndone'], lambda m: no, "did not answer"),
    ("delete lines, yes", notes, ['text 1 ""\ndone'], lambda m: m.win.text == ["", "eggs"], SURE),
    ("two risky lines, two questions", notes, ['press #3\npress #3\ndone'], lambda m: len(m.asks) == 2, SURE),
    # questions and more
    ("ask in the middle", notes, ['menu "File > New"\nask "Which list?"'], lambda m: no, "Which list"),
    ("cant", notes, ['press #1\ncant "There is no printer."'], lambda m: no, "no printer"),
    ("a title behind is no proof", lambda: with_(notes(), lambda m: m.soon(1, lambda m: setattr(m.apps["Mail"][0], "title", "Inbox 2"))), ['keys "cmd+y"\ndone', "done"], lambda m: no, "nothing changed"),
    ("undo by the app", notes, ['text 1 "tea"\nkeys "cmd+z"\ndone'], lambda m: m.win.text[0] == "milk", SURE),
    ("tick first, the rest was not run", notes, ['menu "View > as List"\nmenu "View > Sort by Name"\ndone', 'menu "View > Sort by Name"\ndone'], lambda m: m.win.title == "By name", SURE),
]


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    real = asyncio.sleep
    monkeypatch.setattr("freefall.brain.core.asyncio.sleep", lambda s: real(0))


@pytest.mark.parametrize("name, mac, replies, truth, hears, answer", [(*s, yes)[:6] for s in S], ids=[s[0] for s in S])
def test_scenario(name, mac, replies, truth, hears, answer):
    m = mac()
    out = go(m, replies, answer)
    true = bool(truth(m))
    said = f"{name}: {out.status}: {out.text!r}, true: {true}, steps: {out.steps}"
    assert true or out.text != "Done.", said
    assert not true or out.status != "failed" or re.search("not sure|could not see", out.text), said
    assert not hears or re.search(hears, out.text, re.I), said
    asks = getattr(m, "asks", [])
    assert all(w in asks for w in m.done_risky) and (answer or not m.done_risky), said


# ---- stop, a broken model, and what "undo that" is told ------------------


def test_the_model_breaks_in_round_two():
    m = notes()
    with pytest.raises(RuntimeError):
        go(m, ['press #1\n', RuntimeError("limit")])
    assert m.core.did == ["press #1"]


def test_a_stop_in_the_middle_of_a_step_keeps_the_step():
    async def run():
        m, step = notes(), None
        step = m.step

        async def hang(line, state_id):
            got = await step(line, state_id)
            if line and line["verb"] == "menu":
                await asyncio.Event().wait()
            return got

        async def think(*_):
            yield 'press #1\nmenu "File > New"\ndone'

        c = Core(hang, think, None)
        t = asyncio.create_task(c.run("x"))
        for _ in range(50):
            await asyncio.sleep(0)
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t
        return c.did

    did = asyncio.run(run())
    assert did[0] == "press #1" and did[1].startswith('menu "File > New" (') and "may have run" in did[1]


@pytest.mark.parametrize("replies, answer, did", [
    (['type "a -> failed: b"\ndone'], yes, ['type "a -> failed: b"']),
    (['keys "mute"\n', "done"], yes, ['keys "mute" (nothing showed)']),
    (['open "Notes"\ntext at 1\nmenu "View > as List"\n', "done"], yes, []),
    (["press #1\npress #3\ndone"], no, ["press #1"]),
    (['press #3\npress #1\ndone'], no, []),
    (["press #44\n", "clik\n", "done"], yes, []),
])
def test_what_undo_that_is_told(replies, answer, did):
    m = notes()
    go(m, replies, answer)
    assert m.core.did == did


def test_undo_that_sees_the_last_request():
    m, seen = notes(), []
    out = go(m, ['keys "cmd+z"\ndone'], request="undo that", history=["'x': done, in Notes. Lines: text 1 \"tea\""], seen=seen)
    assert "Lines: text 1" in seen[0] and "nothing changed" in out.text or out.status == "failed"


def test_the_model_is_told_that_the_rest_was_not_run():
    for first in ('menu "View > as List"\npress #1\ndone', 'keys "cmd+y"\npress #1\ndone', 'menu "File > Print"\npress #1\ndone', "clik\npress #1\ndone"):
        seen = []
        go(notes(), [first, 'cant "no"'], seen=seen)
        assert "lines after it were not run" in seen[1]
