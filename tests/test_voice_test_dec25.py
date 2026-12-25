"""What failed when the user tested Freefall by voice on Dec 25."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from freefall import instant
from freefall.commands import parse_line
from freefall.safety.gate import Verdict
from freefall.server.dispatch import SessionBrain, WireGate
from freefall.server.spoken import voice_allowed, wake_request
from freefall.server.windows import same_app
from test_spoken import session

NAMES = ("Google Chrome", "Claude", "IntelliJ IDEA Ultimate", "ChatGPT", "Notes")
UNNAMED = Verdict("confirm", "risk 0.75 >= 0.6", sensitive=True, unnamed=True)
SENDS = Verdict("confirm", 'the focused element is text area "Message", where Return may send')


def said(text, app="Google Chrome"):
    i = instant.match(text, names=NAMES, spoken=True, drive=True, platform="macos", app=app)
    return i and (i.kind, i.keys, i.text)


@pytest.mark.parametrize("text, app, side", [
    ("So, I want a Claude code on the left.", "Claude", "left"),
    ("No, I want Chrome on the right.", "Google Chrome", "right"),
    ("I need the cloud code on the right side", "Claude", "right"),
    ("Now open IntelliJ on the right.", "IntelliJ IDEA Ultimate", "right"),
])
def test_one_window_on_one_side(text, app, side):
    assert said(text) == ("window", (app,), side)


@pytest.mark.parametrize("text", ["I want you to be on the right track", "I want a picture on the left", "No I did not"])
def test_talk_is_not_a_placement(text):
    assert said(text) is None


def test_an_app_that_shows_a_shorter_name_is_the_same_app():
    assert same_app("IntelliJ IDEA", "IntelliJ IDEA Ultimate") and same_app("notes", "Notes")
    for shown, wanted in (("Google", "Google Chrome"), ("Code", "Code Notes"), ("IntelliJ IDEA Ultimate", "IntelliJ IDEA"), ("", "Notes")):
        assert not same_app(shown, wanted)


def test_a_yes_types_text_into_an_editor_that_names_nothing():
    line = parse_line('type "public class OrderPilotApplication {"')
    assert voice_allowed(line, UNNAMED, "IntelliJ IDEA")
    assert not voice_allowed(line, UNNAMED)  # nobody knows where it goes
    assert not voice_allowed(line, UNNAMED, "Terminal")
    assert not voice_allowed(line, Verdict("confirm", "risk 0.75 >= 0.6", sensitive=True), "IntelliJ IDEA")
    assert not voice_allowed(parse_line('type "my password"'), UNNAMED, "IntelliJ IDEA")
    assert not voice_allowed(parse_line("click 10 20"), UNNAMED, "IntelliJ IDEA")


def test_a_yes_sends_a_prompt_only_in_an_assistant_app():
    send = Verdict("confirm", 'target is button "Send prompt"', force=True)
    assert voice_allowed(parse_line("click 10 20"), send, "ChatGPT")
    assert voice_allowed(parse_line("press return"), SENDS, "Claude")
    for app in ("Mail", "Messages", "Google Chrome", "Slack", "", None):
        assert not voice_allowed(parse_line("click 10 20"), send, app)
        assert not voice_allowed(parse_line("press return"), SENDS, app)
    for why in ('target is button "Delete chat"', 'target is button "Send payment"', "always asks: payment",
                "this would send again", 'target is button "Send" in dialog "Delete all?"'):
        assert not voice_allowed(parse_line("click 10 20"), Verdict("confirm", why, force=True), "ChatGPT")
        assert not voice_allowed(parse_line("press return"), Verdict("confirm", why, force=True), "ChatGPT")


@pytest.mark.parametrize("reason, voice", [('target is button "Send prompt"', True), ('target is button "Delete chat"', False)])
def test_the_question_still_comes_and_no_answer_is_a_no(reason, voice):
    async def run():
        s = session()
        s.job = s.voice_task = asyncio.current_task()
        s.cmd_id = "cmd"
        s.state["frontmost_app"] = "ChatGPT"
        s.request = AsyncMock(return_value=None)
        assert await WireGate(s, None).ask(parse_line("click 10 20"), Verdict("confirm", reason, force=True)) is False
        assert s.request.await_count == 1 and s.request.await_args.kwargs["voice"] is voice

    asyncio.run(run())


@pytest.mark.parametrize("line, app, refused", [
    ("press cmd+shift+/", "IntelliJ IDEA", True), ("press shift+cmd+/", "PyCharm", True),
    ("press cmd+shift+/", "Notes", False), ("press cmd+/", "IntelliJ IDEA", False), ("press cmd+shift+a", "IntelliJ IDEA", False),
])
def test_menu_search_never_comments_out_code(line, app, refused):
    done = []
    b = SimpleNamespace(
        executor=SimpleNamespace(s=SimpleNamespace(target_app=None, state={"frontmost_app": app})),
        confirmed=[], _log=lambda *a, **k: None, _refuse_turn=lambda *a: done.append(a[-1]),
    )
    assert SessionBrain.refuses_help_keys(b, parse_line(line), None, None) is refused
    assert bool(done) is refused and (not refused or "cmd+shift+a" in done[0])


@pytest.mark.parametrize("text", ["mic off", "Okay, fine. Stop mic.", "stop listening"])
def test_mic_off_leaves_hey_freefall_on(text):
    async def run():
        s = session()
        s.transcribe = AsyncMock(return_value=text)
        await s.listen(b"", transcript=text, continuous=True)
        # The app pauses "Hey Freefall" too when it reads "mic off" here.
        s.emit.assert_awaited_once_with("audio.heard", text="stop listening", close=True)

    asyncio.run(run())


@pytest.mark.parametrize("heard, logged", [
    ("Hey three fall, my secret", True), ("Hey freeform, my secret", True), ("A free fault. my secret", True),
    ("My secret plan", False), ("Hey mom, my secret", False), ("I had free time, my secret", False),
])
def test_only_a_near_miss_of_the_wake_phrase_is_logged_and_never_its_words(heard, logged, monkeypatch):
    async def run():
        lines = []
        monkeypatch.setattr("freefall.server.session.log", lambda *a, **k: lines.append(str(a[0])))
        monkeypatch.setattr("freefall.server.session.heard_speech", lambda *a: True)
        s = session()
        s.supports_wake = s.wake_idle = lambda: True
        s.listener = lambda *a, **k: SimpleNamespace(transcribe=AsyncMock(return_value=heard))
        await s.check_wake("r", b"\0\0" * 2400)
        s.emit.assert_awaited_once_with("audio.wake", recording="r")
        assert len(lines) == logged and "secret" not in "".join(lines)

    asyncio.run(run())


# What Whisper wrote for "Hey Freefall" in Telugu, Hindi and Indian English voices.
@pytest.mark.parametrize("heard, request_text", [
    ("Air Free Fall", ""), ("Air Free Fall, open Notes.", "open Notes."), ("Yeah, you're free fall.", ""),
    ("Yay Free Fall", ""), ("Hey, Free Paul.", ""), ("Hey Free Call Open Notes", "Open Notes"), ("air free call", ""),
    ("A free fall open notes.", "open notes."), ("Yeh free fall, close Notes", "close Notes"),
])
def test_the_wake_phrase_as_indian_voices_say_it(heard, request_text):
    assert wake_request(heard) == request_text


@pytest.mark.parametrize("heard", [
    "A free fall is dangerous", "He free falls from the plane", "Yeah, you're free now", "Air free of dust",
    "Free call centre", "A free call", "Free fallback plan", "Free falling", "Yeah, a free fall ride", "Air free callers",
    "The free fall, open Notes", "I like free fall", "Hey free callers", "Free Paul", "Freefall, open Notes",
])
def test_talk_with_free_fall_in_it_does_not_wake(heard):
    assert wake_request(heard) is None
