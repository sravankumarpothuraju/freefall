"""The phrase list, the checks behind it, Chrome tabs and the Claude handoff."""

import asyncio

import pytest

import everyday_phrases as phrases
from brain_host import as_brain_host
from freefall import apps, chrome_tabs, instant, shortcuts
from freefall.chrome_tabs import Tab
from freefall.commands import parse_line
from freefall.safety.gate import SafetyGate
from freefall.server.dispatch import WireGate
from test_apps import session

CHROME = 'open "Google Chrome"'
TABS = [
    Tab("1", 1, "Inbox (3) - Gmail", "https://mail.google.com/mail/u/0/#inbox"),
    Tab("1", 2, "Kafka docs", "https://kafka.apache.org/documentation", True),
    Tab("2", 1, "Kafka tutorial", "https://example.com/kafka"),
]


@pytest.mark.parametrize("text, app, expected", phrases.DEVELOPER + phrases.GENERAL)
def test_phrase(text, app, expected):
    assert phrases.run(text, app) == expected


@pytest.mark.parametrize("text, app", phrases.MUST_NOT)
def test_near_miss_goes_to_the_model(text, app):
    assert phrases.run(text, app) is None


def test_only_spoken_in_drive_on_a_mac():
    for options in (dict(spoken=False), dict(drive=False), dict(platform="windows")):
        given = {**dict(platform="macos", spoken=True, drive=True, names=phrases.APPS, app=phrases.IDE), **options}
        assert instant.match("Commit.", **given) is None
        assert instant.match("Save.", **given) is None


def test_every_row_is_reachable_and_valid():
    for (where, phrase), keys in shortcuts._ROWS.items():
        said = "close this" if phrase == "close" else phrase  # a bare "close" says too little
        assert shortcuts.words(said) == phrase, (where, phrase)
        assert getattr(parse_line("press " + "+".join(keys)), "verb", None) == "press", keys


class Front(SafetyGate):
    def __init__(self, app, **kwargs):
        super().__init__(platform="macos", **kwargs)
        self.app = app

    def front_name(self):
        return self.app


@pytest.mark.parametrize("confirmations", [True, False])
@pytest.mark.parametrize("line", ["press cmd+k", "press cmd+shift+k", "press cmd+option+k", "press rightcmd+k"])
def test_commit_and_push_always_ask_in_an_ide(monkeypatch, line, confirmations):
    as_brain_host(monkeypatch, "macos")

    def check(app):
        return asyncio.run(Front(app, confirmations=confirmations).check(parse_line(line)))

    for app in ("IntelliJ IDEA", "IntelliJ IDEA Ultimate", "PyCharm"):
        assert check(app).action == "confirm" and check(app).force
    assert check("Slack").action == "allow"


def test_a_held_command_key_does_not_hide_a_commit(monkeypatch):
    as_brain_host(monkeypatch, "macos")

    async def run(last):
        gate = Front("IntelliJ IDEA", confirmations=False)
        await gate.check(parse_line("hold cmd"))
        return await gate.check(parse_line(last))

    for last in ("press k", 'type "k"'):
        assert asyncio.run(run(last)).action == "confirm"


def speak(monkeypatch, text, *, app="Google Chrome", names=phrases.APPS, approved=True, tabs=None, error=None,
          meanwhile=None, same_tab=True):
    async def run():
        events, emitted, picked = [], [], []
        s = session(monkeypatch, events, approved=approved)
        monkeypatch.setattr(apps, "installed", lambda: names)
        s.state["frontmost_app"] = app

        def read():
            if error:
                raise error
            return tabs or []

        async def emit(kind, **data):
            emitted.append((kind, data))

        s.emit = emit
        answer = s.request

        async def request(key, kind, timeout, **data):
            if kind == "confirm.request" and meanwhile:
                s.state["frontmost_app"] = meanwhile  # the user changes apps before saying yes
            return await answer(key, kind, timeout, **data)

        s.request = request
        monkeypatch.setattr(chrome_tabs, "in_front", lambda tab: same_tab)
        monkeypatch.setattr(chrome_tabs, "read_tabs", read)
        monkeypatch.setattr(chrome_tabs, "select", picked.append)
        try:
            await s.heard(text)
            if s.job:
                await s.job
            return events, emitted, picked, s.failed
        finally:
            await s.close()

    return asyncio.run(run())


def problem(emitted):
    return next(data["message"] for kind, data in emitted if kind == "error")


def test_commit_runs_only_after_a_yes(monkeypatch):
    assert speak(monkeypatch, "Commit.", app="IntelliJ IDEA")[0] == ["approval", "press cmd+k"]
    assert speak(monkeypatch, "Commit.", app="IntelliJ IDEA", approved=False)[0] == ["approval"]


def test_keys_stop_when_the_app_changed_before_the_yes(monkeypatch):
    events, emitted, _, _ = speak(monkeypatch, "Commit.", app="IntelliJ IDEA", meanwhile="Notes")
    assert events == ["approval"] and "no longer in front" in problem(emitted)


def test_closing_stops_when_another_tab_is_in_front(monkeypatch):
    events, emitted, _, _ = speak(monkeypatch, "Close the Gmail tab.", tabs=TABS, same_tab=False)
    assert "press cmd+w" not in events and "another Chrome tab" in problem(emitted)


def test_go_to_line_asks_when_its_box_was_not_seen(monkeypatch):
    events = speak(monkeypatch, "Go to line 42.", app="IntelliJ IDEA", approved=False)[0]
    assert events[-1] == "approval" and "press return" not in events


@pytest.mark.parametrize("mode, target, front, asks", [
    ("background", None, "Slack", True), ("background", "Slack", "Notes", False),
    ("background", "com.jetbrains.intellij", "Slack", True), ("drive", None, "Slack", False),
    ("drive", None, None, True), ("drive", None, "Android Studio", True),
])
def test_commit_check_knows_where_keys_go(monkeypatch, mode, target, front, asks):
    async def run():
        s = session(monkeypatch, [])
        s.mode, s.target_app, s.confirmations = mode, target, False
        s.state["frontmost_app"] = front
        try:
            gate = WireGate(s, None)
            return gate.commits(parse_line("press cmd+shift+k"))
        finally:
            await s.close()

    assert bool(asyncio.run(run())) is asks


def test_the_focus_report_is_compared_without_its_command(monkeypatch):
    async def run():
        s = session(monkeypatch, [])
        try:
            s.state["ax_focus"] = {"role": "AXTextArea", "after_cmd": "a"}
            before = s.focus_seen()
            s.state["ax_focus"] = {"role": "AXTextArea", "after_cmd": "b"}
            return before == s.focus_seen() and bool(before)
        finally:
            await s.close()

    assert asyncio.run(run())


def test_switch_to_a_tab_by_name(monkeypatch):
    events, _, picked, _ = speak(monkeypatch, "Go to the Gmail tab.", app="Notes", tabs=TABS)
    assert picked == [TABS[0]] and events == [CHROME]


def test_closing_a_tab_shows_it_and_asks(monkeypatch):
    events, _, picked, _ = speak(monkeypatch, "Close the Gmail tab.", tabs=TABS, approved=False)
    assert picked == [TABS[0]] and events == [CHROME, "approval"]
    assert speak(monkeypatch, "Close the Gmail tab.", tabs=TABS)[0] == [CHROME, "approval", "press cmd+w"]


def test_closing_stops_when_chrome_is_not_in_front(monkeypatch):
    events, emitted, _, _ = speak(monkeypatch, "Close the Gmail tab.", tabs=TABS, app="Notes")
    assert events == [CHROME] and "no longer in front" in problem(emitted)


def test_switching_takes_the_best_match(monkeypatch):
    assert speak(monkeypatch, "Go to the Kafka tab.", tabs=TABS)[2] == [TABS[1]]


def test_two_tabs_alike_are_a_question(monkeypatch):
    events, _, picked, _ = speak(monkeypatch, "Close the Kafka tab.", tabs=TABS)
    assert not picked
    assert events == ['say "Which one? 2 tabs: Kafka docs; Kafka tutorial"']


def test_tabs_listed_missing_or_not_allowed(monkeypatch):
    assert speak(monkeypatch, "What tabs are open?", tabs=TABS)[0] == [
        'say "3 tabs: Inbox (3) - Gmail; Kafka docs; Kafka tutorial"'
    ]
    events, emitted, picked, _ = speak(monkeypatch, "Go to the Jira tab.", tabs=TABS)
    assert not events and not picked and "Jira" in problem(emitted)
    needs = chrome_tabs.PermissionNeeded("Allow Freefall")
    assert "Allow Freefall" in problem(speak(monkeypatch, "What tabs are open?", error=needs)[1])


@pytest.mark.parametrize("text, line", [
    ("Talk to Claude Code.", 'open "https://claude.ai/code"'),
    ("Talk to Claude.", 'open "https://claude.ai/new"'),
    ("Start a voice call with Claude.", 'open "https://claude.ai/new"'),
])
def test_talking_to_claude_closes_our_microphone_first(monkeypatch, text, line):
    events, emitted, _, _ = speak(monkeypatch, text)
    assert events[-1] == line
    assert ("audio.heard", {"text": "mic off", "close": True}) in emitted


def test_asking_claude_keeps_the_microphone(monkeypatch):
    _, emitted, _, _ = speak(monkeypatch, "Ask Claude what is Kafka.")
    assert not [e for e in emitted if e[0] == "audio.heard" and e[1].get("close")]


@pytest.mark.parametrize("text, expected", [
    ("go to the Gmail tab", ("switch", "Gmail")), ("open the Kafka docs tab", ("switch", "Kafka docs")),
    ("close the Jira tab", ("close", "Jira")), ("list my tabs", ("list", "")),
    ("close this tab", None), ("close other tabs", None), ("close all tabs", None), ("next tab", None),
    ("new tab", None), ("open a new tab", None), ("close the third tab", None), ("close Gmail and Jira tab", None),
    ('go to the "x" tab', None), ("go to the closed tab", None), ("find a b c d e f tab", None),
])
def test_tab_requests(text, expected):
    got = chrome_tabs.parse(text)
    assert (got and (got.kind, got.name)) == expected


def test_find_prefers_the_open_copy_and_whole_words():
    twice = [Tab("1", 1, "Jira", "https://a.example"), Tab("1", 2, "Jira", "https://a.example", True)]
    assert chrome_tabs.find("jira", twice) == [twice[1]]
    assert chrome_tabs.find("jira", twice, closing=True) == twice
    assert chrome_tabs.find("mail", [TABS[1]]) == []
    assert chrome_tabs.find("", TABS) == []


def test_scripts_carry_page_text_only_as_quoted_strings():
    seen = []

    def runner(source):
        seen.append(source)
        return "ok"

    bad = Tab('1"', 1, "x", 'https://a.example/"\n& (do shell script "id") & "\\')
    chrome_tabs.select(bad, runner)
    assert '(do shell script "id")' not in seen[0] and '\\"id\\"' in seen[0]
    with pytest.raises(chrome_tabs.TabsChanged):
        chrome_tabs.select(bad, lambda source: "changed")
    with pytest.raises(chrome_tabs.NotRunning):
        chrome_tabs.read_tabs(lambda source: "not-running")
    row = "\x1f".join(["7", "1", "Kafka", "https://k.example", "true", "41"])
    assert chrome_tabs.read_tabs(lambda source: row + "\x1eodd\x1frow\x1e") == [
        Tab("7", 1, "Kafka", "https://k.example", True, "41")
    ]


@pytest.mark.parametrize("said", ["Close this.", "Close it.", "Close the window.", "Close this window."])
@pytest.mark.parametrize("app", [phrases.IDE, phrases.WEB, phrases.NOTES])
def test_close_this_closes_what_is_in_front_and_asks_first(monkeypatch, said, app):
    as_brain_host(monkeypatch, "macos")
    line, = phrases.run(said, app)
    assert line in ("press cmd+w", "press cmd+shift+w")
    for confirmations in (True, False):
        gate = Front(app, confirmations=confirmations)
        assert asyncio.run(gate.check(parse_line(line))).action != "allow"
