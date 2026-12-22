"""In-memory microphone sessions and answers. No planner, device or socket."""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from freefall.commands import parse_line
from freefall.config import Config
from freefall.safety.gate import Verdict
from freefall.server.dispatch import WireGate
from freefall.server.session import Session
from freefall.server.spoken import answer_verdict, voice_allowed
from test_early_stt import HEADER, quiet, voiced


@pytest.mark.parametrize("line", ["click 10 20", 'type "hello"', 'open "Notes"', "press cmd+c"])
def test_ordinary_line(line):
    cmd = parse_line(line)
    assert voice_allowed(cmd, Verdict("confirm", "risk 0.90 >= 0.5"))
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
    for phrase in ("yes but wait", "yes yes", "no thanks", "okay go ahead", "", "[silence]"):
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
        if case in {"yes", "no", "yes later", "quiet"}:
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


def test_session_controls_and_busy_speech():
    async def run():
        s = session()
        s.stop = AsyncMock()
        for text in ("cancel this", "stop please", "mic off", "stop listening now", "open Notes", "[noise]"):
            s.emit.reset_mock()
            await s.listen(b"", transcript=text, continuous=True, busy=True)
            # The task ended meanwhile: never run late, but never dropped in silence.
            assert [c.args[0] for c in s.emit.await_args_list] == ([] if text == "[noise]" else ["say"])
        s.emit.reset_mock()
        s.acting = True
        await s.listen(b"", transcript="open Notes", continuous=True, busy=True)
        s.acting = False
        s.emit.assert_not_awaited()
        s.start.assert_not_awaited()
        s.stop.assert_not_awaited()
        for text in ("Stop!", "cancel"):
            await s.listen(b"", transcript=text, continuous=True, busy=True)
        assert s.stop.await_count == 2
        for text in ("stop listening", "stop listening now", "mic off"):
            await s.listen(b"", transcript=text, continuous=True, busy=text == "stop listening")
            s.emit.assert_awaited_with("audio.heard", text=text, close=True)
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
    assert verdict.action == "confirm" and voice_allowed(cmd, verdict)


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
