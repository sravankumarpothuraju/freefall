"""What one user said on December 23, 2026, as speech-to-text wrote it."""

import asyncio
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest

from freefall import chrome_tabs, instant
from freefall.commands import parse_line
from freefall.safety.gate import Verdict
from freefall.server.dispatch import WireGate
from freefall.server.spoken import answer_verdict, mic_off, too_late, voice_allowed, wake_request
from test_spoken import session

IDE, WEB = "IntelliJ IDEA Ultimate", "Google Chrome"
NAMES = ("Notes", WEB, "Claude", "Finder", "Terminal", IDE)


def lines(text, app, names=NAMES):
    i = instant.match(text, names=names, spoken=True, drive=True, platform="macos", app=app, browser=lambda: WEB)
    return i and instant.plan(i, 1000, 800)


@pytest.mark.parametrize("text, app, want", [
    ("Open Cloud.", "Finder", ['open "Claude"']),
    ("Open CloudApp.", "Finder", ['open "Claude"']),
    ("Open Cloud Code.", "Finder", ['open "https://claude.ai/code"']),
    ("Cloud Code.", "Finder", ['open "https://claude.ai/code"']),
    ("Claude Corden.", "Finder", ['open "https://claude.ai/code"']),
    ("Yeah, open chrome on the right side.", "Finder", [f'open "{WEB}"', "press control+fn+right"]),
    ("Ok close this chrome", WEB, [f'open "{WEB}"', "press cmd+q"]),
    ("Can you check the 42 line?", IDE, ["press cmd+l", "wait 400", 'type "42"', "press return"]),
    ("Close this tab.", WEB, ["press cmd+w"]),
    ("Ok, minimize intelligent.", "Finder", [f'open "{IDE}"', "press cmd+m"]),
    ("Come down.", WEB, ["scroll 500 400 0 360"]),
    ("Scroll down slowly.", WEB, ["scroll 500 400 0 120"]),
])
def test_what_was_said(text, app, want):
    assert lines(text, app) == want


@pytest.mark.parametrize("text", ["make it expand", "expand it"])
def test_expand(text):
    assert lines(text, IDE) == lines("fill the screen", IDE) is not None


def test_a_real_app_called_cloud_wins():
    assert lines("Open Cloud.", "Finder", NAMES + ("Cloud",)) == ['open "Cloud"']


@pytest.mark.parametrize("text", [
    "is this an intelligent design", "open an intelligent assistant", "the cloud code is broken",
    "close this deal", "check the 42 line items",
])
def test_not_these(text):
    assert lines(text, IDE) is None


def test_stop_mike_is_the_microphone():
    for words in ("stop mike", "okay fine stop mike", "stop the mic", "mic off", "turn off the microphone",
                  "stop listening", "hey stop listening", "please stop listening"):
        assert mic_off(words)
    for words in ("stop", "call mike", "stop mike from leaving", "stop listening to the radio"):
        assert not mic_off(words)


@pytest.mark.parametrize("combo", ["cmd+w", "cmd+shift+w", "cmd+q"])
def test_one_spoken_yes_closes_the_known_front_app(combo):
    line = f"press {combo}"
    verdict = Verdict("confirm", f"quits or closes: {combo}")
    assert voice_allowed(parse_line(line), verdict, WEB)
    assert not voice_allowed(parse_line(line), verdict)
    # Quitting a terminal takes a spoken yes too (asked for on Dec 25); one of its windows still needs a click.
    assert voice_allowed(parse_line(line), verdict, "Terminal") is (combo == "cmd+q")


@pytest.mark.parametrize("after, runs", [("Notes", True), (WEB, False)])
def test_a_yes_closes_only_the_app_it_was_given_for(after, runs):
    async def run():
        s = session()
        s.job = s.voice_task = asyncio.current_task()
        s.cmd_id = "cmd"
        s.state["frontmost_app"] = "Notes"

        async def answer(*a, **k):
            assert k["voice"] is True and k["summary"].endswith("in Notes")
            s.state["frontmost_app"] = after
            return True

        s.request = AsyncMock(side_effect=answer)
        verdict = Verdict("confirm", "quits or closes: cmd+q")
        assert await WireGate(s, None).ask(parse_line("press cmd+q"), verdict) is runs
        assert s.request.await_count == 1

    asyncio.run(run())


@pytest.mark.parametrize("heard, request_text", [
    ("Hey Free Fallen.", ""), ("Hey Freeful, Close Notes.", "Close Notes."), ("He free fall.", ""),
    ("He free fall, close nodes.", "close nodes."), ("A free fall.", ""),
])
def test_telugu_and_hindi_voices_wake_it(heard, request_text):
    assert wake_request(heard) == request_text


@pytest.mark.parametrize("heard", [
    "a free fall in prices", "he free falls every day", "he is in free fall", "hey free food", "hey free for lunch", "it was a free fall.",
])
def test_ordinary_talk_does_not_wake_it(heard):
    assert wake_request(heard) is None


def test_a_spoken_yes_for_return_only_when_the_target_is_known(monkeypatch):
    from brain_host import as_brain_host
    from freefall.decide.fake import FakeDecider
    from freefall.safety.gate import SafetyGate

    as_brain_host(monkeypatch, "macos")
    gate = SafetyGate(FakeDecider({"risk": 4}), platform="macos")
    cmd = parse_line("press return")
    for under, app, voice in [
        ('text field "Search"', WEB, True), ('button "Open"', IDE, True), ("", WEB, False),
        ('button "Send"', WEB, False), ('button "Delete"', WEB, False), ('button "Pay"', WEB, False),
        ('text field "Search"', "Terminal", False), ('text field "Search"', "", False),
    ]:
        verdict = asyncio.run(gate.assess(cmd, under=under))
        assert verdict.action == "confirm" and voice_allowed(cmd, verdict, app) is voice, (under, app)


def ask(line, verdict, *, state=None, change=None, mode="drive", quick=False, **fields):
    """(was a spoken yes offered, did the action run) when they say yes."""
    async def run():
        s = session()
        s.job = s.voice_task = asyncio.current_task()
        s.cmd_id, s.mode = "cmd", mode
        s.state.update(state or {"frontmost_app": WEB})
        s.still_right = AsyncMock(return_value=None) if quick else None

        async def answer(*a, **k):
            s.state.update(change or {})
            return k["voice"]

        s.request = AsyncMock(side_effect=answer)
        cmd = replace(parse_line(line), **fields)
        ran = await WireGate(s, None).ask(cmd, verdict)
        assert s.request.await_count == 1
        return s.request.await_args.kwargs["voice"], ran

    return asyncio.run(run())


RISK = Verdict("confirm", "risk 0.90 >= 0.6")


@pytest.mark.parametrize("reason", ["could not see the Go to Line box", "payment", "sent a moment ago"])
def test_a_forced_question_needs_a_click_even_in_a_quick_action(reason):
    verdict = Verdict("confirm", reason, force=True)
    assert ask("press return", verdict, state={"frontmost_app": IDE}, quick=True) == (False, False)


def test_a_yes_for_return_is_void_when_focus_moved():
    search, delete = {"role": "AXTextField", "name": "Search"}, {"role": "AXButton", "name": "Delete"}
    state = {"frontmost_app": WEB, "ax_focus": search}
    assert ask("press return", RISK, state=state) == (True, True)
    assert ask("press return", RISK, state=state, change={"ax_focus": delete}) == (True, False)
    assert ask("press return", RISK) == (False, False)  # focus unknown


def test_a_yes_for_a_tab_is_void_when_another_tab_is_in_front(monkeypatch):
    verdict = Verdict("confirm", "quits or closes: cmd+w")
    front = ["1/7"]
    monkeypatch.setattr(chrome_tabs, "front_tab", lambda: front[0])
    assert ask("press cmd+w", verdict) == (True, True)
    seen = iter(["1/7", "1/8"])
    monkeypatch.setattr(chrome_tabs, "front_tab", lambda: next(seen))
    assert ask("press cmd+w", verdict) == (True, False)

    def denied():
        raise chrome_tabs.PermissionNeeded("no")

    monkeypatch.setattr(chrome_tabs, "front_tab", denied)
    assert ask("press cmd+w", verdict) == (False, False)


def test_background_does_not_take_the_front_app_for_the_receiver():
    assert ask("press cmd+w", Verdict("confirm", "quits or closes: cmd+w"), mode="background") == (False, False)


def test_quit_by_name_allows_for_a_late_report():
    verdict = Verdict("confirm", "quits or closes: cmd+q")
    assert ask("press cmd+q", verdict, change={"frontmost_app": "Notes"}, quit_app="Notes") == (True, True)
    assert ask("press cmd+q", verdict, change={"frontmost_app": "Mail"}, quit_app="Notes") == (True, False)


def test_an_unnamed_focused_button_needs_a_click(monkeypatch):
    from brain_host import as_brain_host
    from freefall.decide.fake import FakeDecider
    from freefall.safety.gate import SafetyGate

    as_brain_host(monkeypatch, "macos")
    gate = SafetyGate(FakeDecider({"risk": 4}), platform="macos")
    for line in ("press space", "press return"):
        assert asyncio.run(gate.assess(parse_line(line), under="button")).sensitive


def test_please_alone_is_not_a_yes():
    assert answer_verdict("Please, please!") == "unclear" and answer_verdict("yes please") == "yes"


def test_installed_apps_with_those_names_win():
    names = NAMES + ("Cloud Code", "Intelligence")
    assert lines("Open Cloud Code.", "Finder", names) == ['open "Cloud Code"']
    assert lines("Open Cloud Chat.", "Finder", NAMES + ("Cloud Chat",)) == ['open "Cloud Chat"']
    assert lines("Close Intelligence.", "Finder", names) == ['open "Intelligence"', "press cmd+q"]


def test_only_a_bare_late_stop_is_dropped():
    assert all(too_late(w) for w in ("stop", "cancel this", "please stop", "stop please", "yes", "wait a second"))
    assert not any(too_late(w) for w in ("stop debugging", "cancel my order", "open notes"))


def test_a_close_is_a_click_where_the_tab_or_file_has_no_name():
    close = Verdict("confirm", "quits or closes: cmd+w")
    editor = {"role": "AXTextArea", "title": "Editor for Report.java"}
    assert ask("press cmd+w", close, state={"frontmost_app": IDE, "ax_focus": editor}) == (True, True)
    assert ask("press cmd+w", close, state={"frontmost_app": IDE}) == (False, False)
    assert ask("press cmd+w", close, state={"frontmost_app": "Safari", "ax_focus": editor}) == (False, False)


@pytest.mark.parametrize("text, want", [
    ("Open Cloud Chat.", "https://claude.ai/new"),
    ("Ask Cloud what is Kafka?", "https://claude.ai/new?q=what+is+Kafka"),
    ("Ask Cloud Code why does this test fail?", "https://claude.ai/code?q=why+does+this+test+fail"),
    ("Go to cloud and search for Kafka.", "https://claude.ai/new?q=search+for+Kafka"),
    ("Open Cloud and ask what is Kafka.", "https://claude.ai/new?q=what+is+Kafka"),
])
def test_cloud_is_claude(text, want):
    assert [x.replace("%3F", "") for x in lines(text, WEB) or ()] == [f'open "{want}"']


@pytest.mark.parametrize("text", ["Ask cloud support about my bill.", "Tell cloud support to reset my account.", "The cloud chat is down.", "Is cloud code safe?"])
def test_cloud_is_a_cloud(text):
    assert lines(text, WEB) is None


@pytest.mark.parametrize("text, app, want", [
    ("Previous term.", WEB, "Previous tab."),
    ("Next tag.", IDE, "Next tab."),
    ("Open versus code.", WEB, "Open VS Code."),
    ("Open and Incognito window.", WEB, "Open an incognito window."),
    ("Notes on the left end Chrome on the right.", WEB, "Notes on the left and Chrome on the right."),
    ("Show my on red emails.", WEB, "Show my unread emails."),
    ("Open down loads.", WEB, "Open Downloads."),
    ("Opened YouTube.", WEB, "Open YouTube."),
    ("OpenLockLhost 8080", WEB, "Open localhost 8080."),
    ("Open La Calhaz 3000.", IDE, "Open localhost 3000."),
    ("Open Night Flicks", WEB, "Open Netflix."),
    ("Goto Fatas", WEB, "Go to Photos."),
    ('"Tell Cloud 2 explain Kafka"', WEB, "Tell Claude to explain Kafka."),
    ("Open CloudJet", WEB, "Open Claude chat."),
    ("Show me your diagram of how Kafka works.", WEB, "Show me a diagram of how Kafka works."),
])
def test_a_wrong_word_still_means_the_command(text, app, want):
    names = NAMES + ("Photos", "Visual Studio Code")
    assert lines(want, app, names) and lines(text, app, names) == lines(want, app, names)


@pytest.mark.parametrize("text, app", [
    ("Next time.", IDE), ("Last time.", WEB), ("Third time?", WEB), ("Previous time.", "Notes"), ("Open commit.", WEB), ("Open bugs.", WEB), ("Open local sales 2025.", WEB), ("Open local list 2025.", WEB),
    ("Go to the committee.", WEB), ("Open code and ask it to explain my project.", WEB), ("Open local history 20.", WEB), ("Go to Fatas.", IDE),
    ("The third time was better.", WEB),
])
def test_ordinary_words_stay_what_they_are(text, app):
    out = lines(text, app, NAMES + ("Photos", "Comet", "Books"))
    assert not out or out[0] in ('open "commit"', 'open "bugs"')


def test_a_message_to_claude_keeps_its_words():
    assert lines("Tell Claude to pip install devtools.", WEB)[0].endswith('install+devtools"')
