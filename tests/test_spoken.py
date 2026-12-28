"""In-memory microphone sessions and answers. No planner, device or socket."""

import asyncio
import base64
import json
from unittest.mock import AsyncMock, Mock

import pytest

from freefall.commands import parse_line
from freefall.config import Config
from freefall.safety.gate import Verdict
from freefall.server.dispatch import WireGate
from freefall.server.session import Session
from freefall.server.spoken import answer_verdict, voice_allowed, wake_request
from test_early_stt import HEADER, quiet, voiced


@pytest.mark.parametrize("line", ["click 10 20", 'type "hello"', 'open "Notes"', "press cmd+c"])
def test_ordinary_line(line):
    cmd = parse_line(line)
    assert voice_allowed(cmd, Verdict("confirm", "risk 0.90 >= 0.5"), "Notes")
    assert not voice_allowed(cmd, Verdict("confirm", "risk 0.90 >= 0.5", sensitive=True))
    assert not voice_allowed(cmd, Verdict("confirm", "unknown"))
    assert not voice_allowed(cmd, Verdict("confirm", "risk 0.90 >= 0.5"), "Terminal")


@pytest.mark.parametrize("line", [
    "press cmd+delete", "press return", "press cmd+return", "press cmd+w", "press cmd+q",
    'open "System Settings"', 'open "Terminal"', 'type "sudo ls"', 'type "brew install something"',
    'type "Submit"', 'type "Post"', 'type "Pay"', 'type "Buy"', 'type "Send"', 'type "Delete"',
    'type "password"', 'type "credentials"', 'type "permissions"', 'type "install"',
])
def test_click_only(line):
    assert not voice_allowed(parse_line(line), Verdict("confirm", "risk 0.90 >= 0.5"))


def test_quit_needs_a_named_open():
    cmd = parse_line("press cmd+q")
    verdict = Verdict("confirm", "quits or closes: cmd+q")
    assert not voice_allowed(cmd, verdict)
    cmd.quit_app = "Notes"
    assert voice_allowed(cmd, verdict)


def test_whole_utterance():
    for phrase in ("YES!", "yeah", "yep", "yes, please", "approve", "approved", "allow", "allow it",
                   "go ahead", "do it", "OK.", "okay"):
        assert answer_verdict(phrase) == "yes"
    for phrase in ("No.", "nope", "stop", "cancel", "don't", "don’t", "deny"):
        assert answer_verdict(phrase) == "no"
    for phrase in ("yes yes", "Yes, do it.", "okay go ahead", "sure", "yes, allow it", "yes yes yes"):
        assert answer_verdict(phrase) == "yes"
    for phrase in ("no no", "No, thanks.", "no, don't do it", "no stop", "cancel it"):
        assert answer_verdict(phrase) == "no"
    for phrase in ("yes but wait", "yes no", "no yes", "please", "yesterday", "now", "open Notes", "", "[silence]"):
        assert answer_verdict(phrase) == "unclear"


def session():
    s = Session(Config(stt="whisper-local", stt_early="off"))
    s.emit = AsyncMock()
    s.start = AsyncMock()
    s.capabilities = {"confirm.voice", "audio.session"}
    return s


@pytest.mark.parametrize("case", ["yes", "no", "yes later", "quiet", "old", "before", "foreign", "withdrawn", "click"])
def test_answer_never_becomes_a_task(case):
    async def run():
        s = session()
        s.transcribe = AsyncMock(return_value=case)
        s.pending["pill"] = asyncio.get_running_loop().create_future()
        if case == "old":
            s.capabilities.clear()
        if case not in {"before", "click"}:
            s.voice_confirm = "pill"
        await s.receive(HEADER.pack(2, 0, 1) + (quiet(600) if case == "quiet" else voiced(600)))
        if case == "before":
            s.voice_confirm = "pill"
        key = "other" if case == "foreign" else "pill"
        await s.receive(json.dumps({"type": "input.audio.end", "data": {"confirm_id": key, "recording": "r"}}))
        if case == "withdrawn":
            s.resolve("pill", False)
        if s.transcription:
            await s.transcription
        if case in {"yes", "no", "yes later", "quiet", "before"}:  # "before": sound from before the question is no answer
            result = case if case in {"yes", "no"} else "unclear"
            s.emit.assert_awaited_once_with("confirm.heard", confirm_id="pill", recording="r", verdict=result)
        else:
            s.emit.assert_not_awaited()
        assert not s.audio and not s.history
        s.start.assert_not_awaited()

    asyncio.run(run())


@pytest.mark.parametrize("case", ["typed", "spoken", "old", "routine", "live"])
def test_gate_offers_voice_only_to_the_current_spoken_job(case):
    async def run():
        s = session()
        s.job = asyncio.current_task()
        s.cmd_id = "cmd"
        if case != "typed":
            s.voice_task = s.job
        if case == "old":
            s.capabilities.clear()
        if case == "routine":
            s.voice_task = None
        if case == "live":
            s.live = object()
        s.request = AsyncMock(return_value=False)
        assert not await WireGate(s, None).ask(parse_line("click 10 20"), Verdict("confirm", "risk 0.90 >= 0.5"))
        assert s.request.await_args.kwargs.get("voice") == {"spoken": True, "old": None}.get(case, False)

    asyncio.run(run())


def test_a_quick_action_takes_a_spoken_yes_even_when_it_always_asks():
    async def run(quick, sensitive=False):
        s = session()
        s.job = s.voice_task = asyncio.current_task()
        s.cmd_id = "cmd"
        s.still_right = AsyncMock(return_value=None) if quick else None
        s.state["frontmost_app"] = "IntelliJ IDEA"
        s.request = AsyncMock(return_value=True)
        verdict = Verdict("confirm", "commits or pushes code: cmd+k", force=True, sensitive=sensitive)
        assert await WireGate(s, None).ask(parse_line("press cmd+k"), verdict)
        return s.request.await_args.kwargs["voice"], s.request.await_count

    assert asyncio.run(run(True)) == (True, 1)
    assert asyncio.run(run(False)) == (False, 1)  # the model's own line still needs a click
    assert asyncio.run(run(True, sensitive=True)) == (False, 1)


def test_spoken_answers_to_a_question_that_needs_a_click():
    async def run():
        s = session()
        s.stop = AsyncMock()
        s.click_confirm = "pill"
        await s.listen(b"", transcript="yes", continuous=True, busy=True)
        s.emit.assert_awaited_once_with("say", text="This one needs a click on Approve.")
        s.stop.assert_not_awaited()
        await s.listen(b"", transcript="no thanks", continuous=True, busy=True)
        s.stop.assert_awaited_once()
        s.start.assert_not_awaited()
        s.click_confirm = None
        s.emit.reset_mock()

        async def answered(kind, **data):
            assert s.click_confirm == "k"
            s.resolve("k", True)

        s.emit, s.click_confirm = answered, "k"
        assert await s.request("k", "confirm.request", 1) is True and s.click_confirm is None

    asyncio.run(run())


def test_session_controls_and_busy_speech():
    async def run():
        s = session()
        s.stop = AsyncMock()
        for text in ("cancel this", "mic off", "stop listening now", "open Notes", "[noise]"):
            s.emit.reset_mock()
            await s.listen(b"", transcript=text, continuous=True, busy=True)
            # The task ended meanwhile: a new request runs, a late "stop" has nothing to stop.
            assert [c.args[0] for c in s.emit.await_args_list] == (["audio.heard"] if text in ("mic off", "stop listening now", "open Notes") else [])
        s.start.assert_awaited_once_with("open Notes", user=True)
        s.start.reset_mock()
        s.emit.reset_mock()
        s.acting = True
        await s.listen(b"", transcript="open Notes", continuous=True, busy=True)
        s.acting = False
        s.emit.assert_not_awaited()
        s.start.assert_not_awaited()
        s.stop.assert_not_awaited()
        said = ("Stop!", "cancel", "stop, please", "Stop, stop.", "arrête", "रुको")
        for text in said:
            await s.listen(b"", transcript=text, continuous=True, busy=True)
        assert s.stop.await_count == len(said)
        await s.listen(b"", transcript="stop the timer", continuous=True, busy=True)
        assert s.stop.await_count == len(said)
        s.start.assert_awaited_once_with("stop the timer", user=True)
        s.start.reset_mock()
        for text in ("stop listening", "stop listening now", "mic off"):
            await s.listen(b"", transcript=text, continuous=True, busy=text == "stop listening")
            s.emit.assert_awaited_with("audio.heard", text="stop listening", close=True)
        s.memory = True
        s._history.append((s.clock.now(), s.mode, "open", "Which one?", True))
        await s.listen(b"", transcript="the first", continuous=True, busy=True)
        s.start.assert_awaited_once_with("the first", user=True)

    asyncio.run(run())


def test_high_score_does_not_hide_a_sensitive_target(monkeypatch):
    from brain_host import as_brain_host
    from freefall.decide.fake import FakeDecider
    from freefall.safety.gate import SafetyGate

    as_brain_host(monkeypatch, "macos")
    gate = SafetyGate(FakeDecider({"risk": 4}), platform="macos")
    click = parse_line("click 10 20")
    for target in ("Delete", "Submit", "Password", "Pay"):
        verdict = asyncio.run(gate.assess(click, under=f'button "{target}"'))
        assert verdict.action == "confirm" and not voice_allowed(click, verdict)



@pytest.mark.parametrize("line", ["click 10 20", 'type "hello"'])
def test_an_unknown_or_unlabelled_target_needs_a_click(monkeypatch, line):
    from brain_host import as_brain_host
    from freefall.decide.fake import FakeDecider
    from freefall.safety.gate import SafetyGate

    as_brain_host(monkeypatch, "macos")
    gate = SafetyGate(FakeDecider({"risk": 4}), platform="macos")
    cmd = parse_line(line)
    for under in ("", "button", 'button in "Toolbar"'):
        verdict = asyncio.run(gate.assess(cmd, under=under))
        assert verdict.action == "confirm" and not voice_allowed(cmd, verdict)
    verdict = asyncio.run(gate.assess(cmd, under='text field "Title"'))
    assert verdict.action == "confirm" and voice_allowed(cmd, verdict, "Notes")


def test_local_session_drops_empty_and_discarded_audio_then_accepts_a_command():
    async def run():
        s = session()
        s.transcribe = AsyncMock(side_effect=["[noise]", "open Notes"])
        for pcm, discard in [(voiced(500), True), (quiet(500), False), (voiced(500), False), (voiced(500), False)]:
            await s.receive(HEADER.pack(2, 0, 1) + pcm)
            await s.receive(json.dumps({"type": "input.audio.end", "data": {"hands_free": True, "discard": discard}}))
            if s.transcription:
                await s.transcription
            assert not s.audio
        s.emit.assert_awaited_once_with("audio.heard", text="open Notes", close=False)
        s.start.assert_awaited_once_with("open Notes", user=True)

    asyncio.run(run())


def test_volume_keys_do_not_wait_for_a_risk_score(monkeypatch):
    from brain_host import as_brain_host
    from freefall.safety.gate import SafetyGate

    as_brain_host(monkeypatch, "macos")
    gate = SafetyGate(None, platform="macos")
    for key in ("volumeup", "volumedown", "mute"):
        assert not gate.needs_risk_check(parse_line(f"press {key}"))
    assert gate.needs_risk_check(parse_line("press space"))


@pytest.mark.parametrize("phrase", [
    "hey freefall", "Hey Free Fall", "Hi Freefall", "okay freefall", "OK, Freefall", "HEY FREE FAULT", "hey freefal",
])
def test_wake_only_at_start(phrase):
    assert wake_request(phrase + "!") == ""
    assert wake_request(phrase + ", open Notes") == "open Notes"
    assert wake_request("I said " + phrase) is None
    assert answer_verdict(phrase + " yes") == "yes"
    assert answer_verdict(phrase) == "unclear"


@pytest.mark.parametrize("line", [
    "free fall", "Freefall open Notes", "hey freefalling", "yes", "stop", "hi free fault", "[noise] Hey Freefall",
])
def test_no_short_wake(line):
    assert wake_request(line) is None


def wake_frame(pcm, **extra):
    return json.dumps({"type": "input.audio.end", "data": {
        "wake_pcm": base64.b64encode(pcm).decode(), "recording": "r", **extra,
    }})


@pytest.mark.parametrize("case", [
    "miss", "failure", "quiet", "oversize", "cloud", "live", "old", "pill", "busy", "late pill", "match", "alone",
])
def test_private_wake_recording(monkeypatch, case):
    async def run():
        s = session()
        s.capabilities.add("audio.wake")
        text = {"miss": "a private conversation", "alone": "hey freefall", "pill": "hey freefall yes"}.get(
            case, "Hey Freefall, open Notes")
        local = AsyncMock()
        local.transcribe.return_value = text
        if case == "failure":
            local.transcribe.side_effect = RuntimeError(text)
        factory = Mock(return_value=local)
        log = Mock()
        monkeypatch.setattr("freefall.server.session.log", log)
        monkeypatch.setattr("freefall.server.session.make_stt", factory)
        s.transcribe = AsyncMock()
        s.feed_early = Mock()
        if case == "old":
            s.capabilities.remove("audio.wake")
        if case == "cloud":
            s.cfg.stt = "openai:whisper-1"
        if case == "live":
            s.live = Mock()
        if case == "busy":
            s.acting = True
        if case == "pill":
            s.voice_confirm = "pill"
            s.pending["pill"] = asyncio.get_running_loop().create_future()
        pcm = quiet(600) if case == "quiet" else voiced(4001 if case == "oversize" else 600)
        await s.receive(wake_frame(pcm))
        if case == "late pill":
            s.voice_confirm = "pill"
        if s.transcription:
            await s.transcription
        if case in {"match", "miss", "failure", "alone", "busy"}:  # busy: read only for a "stop"
            factory.assert_called_once_with("whisper-local", s.cfg)
            local.transcribe.assert_awaited_once_with(pcm, 24000)
        else:
            factory.assert_not_called()
        s.transcribe.assert_not_awaited()
        s.feed_early.assert_not_called()
        if s.live:
            s.live.feed_audio.assert_not_called()
        if case == "pill":
            assert not s.pending["pill"].done()
        log.assert_not_called()
        s.start.assert_not_awaited()
        assert not s.audio and not s.history
        if case in {"cloud", "old"}:
            s.emit.assert_not_awaited()
        elif case in {"match", "alone"}:
            request = "open Notes" if case == "match" else ""
            s.emit.assert_awaited_once_with("audio.wake", recording="r", request=request)
            if request:
                await s.receive(json.dumps({"type": "input.audio.end", "data": {"wake_request": request}}))
                await s.transcription
                s.emit.assert_awaited_with("audio.heard", text=request, close=False)
                s.start.assert_awaited_once_with(request, user=True)
        else:
            s.emit.assert_awaited_once_with("audio.wake", recording="r")

    asyncio.run(run())


def test_wake_drops_overlapping_and_excess_bursts(monkeypatch):
    async def run():
        s = session()
        s.capabilities.add("audio.wake")
        s.clock.now = Mock(return_value=0)
        local = AsyncMock()
        local.transcribe.return_value = "TV"
        monkeypatch.setattr("freefall.server.session.make_stt", lambda *_: local)
        frame = wake_frame(voiced(600))
        for _ in range(25):
            await s.receive(frame)
            task = s.transcription
            await s.receive(frame)
            assert s.transcription is task
            await task
        assert local.transcribe.await_count == 20
        s.clock.now.return_value = 60
        await s.receive(frame)
        await s.transcription
        assert local.transcribe.await_count == 21
        s.start.assert_not_awaited()

    asyncio.run(run())


@pytest.mark.parametrize("stt,capabilities,enabled", [
    ("whisper-local", ["audio.session", "audio.wake"], True),
    ("whisper-local", ["audio.session"], False),
    ("whisper-local", ["audio.wake"], False),
    ("openai:whisper-1", ["audio.session", "audio.wake"], False),
])
def test_wake_is_negotiated_only_for_local_speech(stt, capabilities, enabled):
    async def run():
        s = Session(Config(stt=stt, provider="fake"))
        s.emit = AsyncMock()
        await s.create({"capabilities": capabilities})
        created = s.emit.await_args_list[0]
        assert created.args == ("session.created",)
        assert ("wake" in created.kwargs) == enabled

    asyncio.run(run())


def test_hey_heard_as_here_still_wakes():
    assert wake_request("Here Free Fall") == ""
    assert wake_request("here is freefall") is None
