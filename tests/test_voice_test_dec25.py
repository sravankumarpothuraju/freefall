"""What failed when the user tested Freefall by voice on Dec 25."""

import asyncio
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image, ImageDraw

from freefall import apps, instant
from freefall.commands import parse_line
from freefall.decide.structured import StructuredDecider
from freefall.providers.base import Message
from freefall.providers.chatgpt import ChatGPTProvider, build_input
from freefall.safety.gate import Verdict
from freefall.server.dispatch import SessionBrain, WireGate, stale
from freefall.server.session import answer_hint, earlier_words_hint
from freefall.server.spoken import voice_allowed, wake_request
from freefall.server.windows import same_app
from freefall.types import Frame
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
    """The user's wish: after "stop mic", "Hey Freefall" must start it again."""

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


def test_a_yes_quits_any_named_app_and_clicks_in_an_assistant():
    quits = Verdict("confirm", "quits or closes: cmd+q")
    assert voice_allowed(parse_line("press cmd+q"), quits, "Terminal")
    assert not voice_allowed(parse_line("press cmd+q"), quits)  # nobody knows which app
    assert not voice_allowed(parse_line("press cmd+q"), Verdict("confirm", quits.reason, force=True), "Terminal")
    click = parse_line("click 507 339")
    assert voice_allowed(click, UNNAMED, "ChatGPT")
    for app in ("Google Chrome", "Mail", "Terminal", ""):
        assert not voice_allowed(click, UNNAMED, app)
    assert not voice_allowed(click, Verdict("confirm", UNNAMED.reason, sensitive=True), "ChatGPT")
    assert not voice_allowed(click, Verdict("confirm", UNNAMED.reason, sensitive=True, unnamed=True, force=True), "ChatGPT")


DICTATED = "So currently I am using Samsung buds. What is the best other option for the gym and for my tab?"
ASKED = ("Type in the chat window.", "What would you like me to type in the chat?", True)


def test_a_dictated_answer_is_typed_and_not_answered():
    hint = answer_hint(DICTATED, [ASKED])
    assert "word for word" in hint and "Do not answer it" in hint and "do not send" in hint
    assert answer_hint(DICTATED, [("open Notes", "What would you like me to type?", True)]) is None
    assert answer_hint(DICTATED, [(ASKED[0], "Typed it.", True)]) is None
    assert answer_hint(DICTATED, [(ASKED[0], ASKED[1], False)]) is None


def test_that_means_what_the_user_dictated_before():
    history = [ASKED, (DICTATED, "Shared alternatives.", True)]
    first = "I don't want you to answer. I want Astra. Type that in now and I'll send it."
    assert DICTATED in earlier_words_hint(first, history)
    history.append((first, "Typed 41 characters.", True))
    assert DICTATED in earlier_words_hint("Whatever I asked earlier about the recommendation, paste that and send it", history)
    assert earlier_words_hint("open Notes", history) is None
    assert earlier_words_hint("type that", [(DICTATED, "x", False)]) is None  # not the user's words


@pytest.mark.parametrize("heard", ["Chargivity", "Chargipati", "charge GPT", "chart GPT", "Chat GPT", "chargpt"])
def test_chatgpt_as_it_is_heard(heard):
    assert apps.resolve(heard, NAMES) == "ChatGPT"
    assert "ChatGPT" in (apps.hint(f"go to the chat window of {heard}, please", NAMES) or "ChatGPT")


@pytest.mark.parametrize("heard", ["charity", "charging", "chariot", "chat", "chargeable", "charge"])
def test_other_words_are_not_chatgpt(heard):
    assert apps.resolve(heard, NAMES) is None


def test_close_the_other_apps_says_what_is_open(monkeypatch):
    listing = (' 1) "Dock" ASN:0x0-0x1: \n    pid = 1 type="UIElement" flavor=3\n 2) "Google Chrome" ASN:0x0-0x2: \n'
               '    pid = 2 type="Foreground" flavor=3\n 3) "Finder" ASN:0x0-0x3: \n    pid = 3 type="Foreground"\n'
               ' 4) "Notes" ASN:0x0-0x4: \n    pid = 4 type="Foreground"\n')
    monkeypatch.setattr(apps.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=listing))
    monkeypatch.setattr(apps.sys, "platform", "darwin")
    assert apps.open_now() == ["Google Chrome", "Notes"]
    hint = apps.others_hint("Keep Claude Code on the left, Chrome on the right and close the other apps.")
    assert "Google Chrome, Notes" in hint and "asks the user first" in hint
    assert apps.others_hint("Close other apps.") and apps.others_hint("quit everything else")
    for text in ("close the other tab", "close Notes", "open all my apps", "close all tabs"):
        assert apps.others_hint(text) is None


def picture(caret=None, text=None):
    im = Image.new("RGB", (200, 100), "white")
    d = ImageDraw.Draw(im)
    if caret:
        d.line((100, 40, 100, 60), fill="black")
    if text:
        d.rectangle((92, 42, 108, 58), fill="black")
    b = BytesIO()
    im.save(b, "JPEG", quality=90)
    return b.getvalue()


def test_an_approved_click_survives_a_blinking_cursor_but_not_a_change():
    then = Frame(jpeg=picture(), width=200, height=100, t=0.0, seq=1)
    blink = Frame(jpeg=picture(caret=True), width=200, height=100, t=20.0, seq=9)
    other = Frame(jpeg=picture(text=True), width=200, height=100, t=20.0, seq=9)
    plain, approved = parse_line("click 100 50"), parse_line("click 100 50")
    approved.args["confirmed"] = True
    assert stale(plain, then, blink, 20.0) and not stale(approved, then, blink, 20.0)
    assert stale(approved, then, other, 20.0) and stale(plain, then, other, 20.0)


def test_the_checker_asks_the_chatgpt_plan_a_plain_question():
    provider = ChatGPTProvider("gpt-6.1-terra", argv=["codex"])
    assert provider._thread_params("x")["dynamicTools"] and build_input([Message("system", "S")], ())[0] != "S"
    StructuredDecider(provider)
    assert provider._thread_params("x")["dynamicTools"] == [] and provider.effort == "none"
    assert build_input([Message("system", "S")], (), plain=True)[0] == "S"


def test_a_checker_that_never_answers_is_said_once():
    async def run():
        s = session()
        gate = WireGate(s, None)
        for _ in range(6):
            await gate.checker_failed("local (decider failed: ProviderError)")
        s.emit.assert_awaited_once()
        assert "safety checker" in s.emit.await_args.kwargs["text"]

    asyncio.run(run())


def test_mic_off_said_again_and_again():
    """Dec 27: "I told stop mic multiple times but it did not stop"."""
    from freefall.server.spoken import mic_off

    assert mic_off("stop mic stop mic stop the mic")
    assert mic_off("please stop mic now stop mic")
    assert not mic_off("stop mic and open notes")
    assert not mic_off("open notes stop mic")
