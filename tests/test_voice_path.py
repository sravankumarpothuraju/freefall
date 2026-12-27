"""The daily hands-free flow, one state after the other: what is said while
something else is being read, stop words, answers, and things that never come.
No microphone, model or planner."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from freefall.audio.utterance import is_stop
from freefall.server import session as server
from freefall.server.spoken import answer_verdict, stops_task
from test_early_stt import HEADER, voiced
from test_spoken import session, wake_frame


async def record(s, **end):
    await s.receive(HEADER.pack(2, 0, 1) + voiced(600))
    await s.receive(json.dumps({"type": "input.audio.end", "data": end}))


def sent(s, kind):
    return [c.kwargs for c in s.emit.await_args_list if c.args[0] == kind]


def reads(s, *texts):
    """Speech-to-text that takes the texts in turn, each once it is let through."""
    gates, left = [asyncio.Event() for _ in texts], list(range(len(texts)))

    async def transcribe(pcm, **_):
        i = left.pop(0)
        await gates[i].wait()
        return texts[i]

    s.transcribe = transcribe
    return gates


async def running(s):
    """A task that acts until it is stopped."""
    s.job = asyncio.create_task(asyncio.sleep(60))
    await asyncio.sleep(0)


# ---------------------------------------------------------------- stop


@pytest.mark.parametrize("said", [
    "Stop.", "stop stop stop stop", "Hey Freefall, stop", "Hey free fall, stop.", "stop this", "Wait!", "wait, stop", "no no stop",
    "never mind", "stop it now", "stop the task", "okay stop", "Stop scrolling.", "stop scrolling now", "please stop doing that", "He was in the car. Stop. And then they",
    "रुको", "arrête",
])
def test_said_during_a_task_it_stops_it(said):
    async def run():
        s = session()
        await running(s)
        await s.listen(b"", transcript=said, continuous=True, busy=True)
        assert s.job.cancelled() and not s.turn_busy()
        s.start.assert_not_awaited()

    asyncio.run(run())


@pytest.mark.parametrize("said", [
    "stop the timer", "stop the music", "open Notes", "the bus stop is near", "do not stop", "don't stop", "cancel my order", "no", "yes",
    "stop listening to the radio",
])
def test_other_words_do_not_stop_a_task_or_start_another(said):
    async def run():
        s = session()
        await running(s)
        await s.listen(b"", transcript=said, continuous=True, busy=True)
        assert s.turn_busy() and not stops_task(said)
        s.start.assert_not_awaited()
        s.job.cancel()

    asyncio.run(run())


def test_a_request_during_a_task_is_answered_once():
    """It was dropped without a word: the user waited for something that never came."""
    async def run():
        s = session()
        await running(s)
        for said in ("no", "yes please", "open Notes and write milk", "then open the calendar too"):
            await s.listen(b"", transcript=said, continuous=True, busy=True)
        assert [m["text"] for m in sent(s, "say")] == ["I am still working. Say stop, or ask again when I am done."]
        s.start.assert_not_awaited()
        s.job.cancel()

    asyncio.run(run())


def test_a_stop_is_found_while_a_video_never_pauses():
    async def run():
        s = session()
        await running(s)
        reads_ = ["and then he said open Notes", "Stop! And more"]
        s.transcribe = AsyncMock(side_effect=reads_)
        second = HEADER.pack(2, 0, 1) + voiced(1000)
        for i in range(6):
            assert not s.job.done()
            await s.receive(second)
            if s.looking:
                await s.looking
        assert s.transcribe.await_count == 2 and s.job.cancelled()
        assert len(s.transcribe.await_args.args[0]) == server.STOP_TAIL  # one second is heard twice
        await s.receive(second)  # the end of that sentence is not a request
        await s.receive(json.dumps({"type": "input.audio.end", "data": {"hands_free": True}}))
        assert not s.audio and s.transcription is None and not sent(s, "audio.heard")
        s.transcribe = AsyncMock(return_value="open Notes")
        await record(s, hands_free=True)
        await s.transcription
        s.start.assert_awaited_once_with("open Notes", user=True)

    asyncio.run(run())


@pytest.mark.parametrize("why", ["no task", "cloud", "short"])
def test_nothing_is_searched_for_a_stop_without_need(why):
    async def run():
        s = session()
        if why != "no task":
            await running(s)
        if why == "cloud":
            s.cfg.stt = "openai:whisper-1"
        for _ in range(2 if why == "short" else 8):
            await s.receive(HEADER.pack(2, 0, 1) + voiced(1000))
        assert s.looking is None
        await s.stop()

    asyncio.run(run())


def test_a_stop_said_while_the_last_words_are_read_is_kept():
    async def run():
        s = session()
        first, second = reads(s, "open Notes", "stop")

        async def start(text, user):
            await running(s)

        s.start = AsyncMock(side_effect=start)
        await record(s, hands_free=True)
        await record(s, hands_free=True)
        second.set()
        await asyncio.sleep(0)
        first.set()
        await s.transcription
        s.start.assert_awaited_once_with("open Notes", user=True)
        assert not s.turn_busy() and s.job.cancelled()

    asyncio.run(run())


def test_a_spoken_stop_keeps_what_was_said_after_it():
    async def run():
        s = session()
        first, second = reads(s, "stop", "open Notes")
        await running(s)
        await record(s, hands_free=True)
        await record(s, hands_free=True)
        await s.receive(HEADER.pack(2, 0, 1) + voiced(300))  # and the user goes on talking
        first.set()
        second.set()
        await s.transcription
        s.start.assert_awaited_once_with("open Notes", user=True)
        assert s.audio

    asyncio.run(run())


def test_escape_drops_everything_in_line():
    async def run():
        s = session()
        reads(s, "open Notes", "open Mail", "open Safari")
        for _ in range(3):
            await record(s, hands_free=True)
        await s.receive(json.dumps({"type": "computer.input.nack", "data": {"scope": "escape"}}))
        assert all(t.cancelled() for t in s.hearing) and len(s.hearing) == 3
        s.start.assert_not_awaited()

    asyncio.run(run())


def test_the_line_has_an_end():
    async def run():
        s = session()
        reads(s, *["noise"] * 20)
        for _ in range(20):
            await record(s, hands_free=True)
        assert len(s.hearing) == server.HEARD_KEPT and not s.audio
        await s.stop()

    asyncio.run(run())


def test_a_task_that_does_not_end_does_not_hold_the_stop_back(monkeypatch):
    monkeypatch.setattr(server, "STOP_WAIT_S", 0.05)

    async def run():
        s = session()
        done = asyncio.Event()

        async def stubborn():
            while not done.is_set():
                try:
                    await done.wait()
                except asyncio.CancelledError:
                    pass

        s.job = asyncio.create_task(stubborn())
        await asyncio.sleep(0)
        await asyncio.wait_for(s.stop(), 2)
        assert not s.stopping and sent(s, "computer.label.updated")[-1] == {"label": "Paused"}
        done.set()
        await s.job

    asyncio.run(run())


# ---------------------------------------------------------------- answers


@pytest.mark.parametrize("said, verdict", [
    ("Yes, delete it", "yes"), ("yes delete the notes", "yes"), ("okay, delete them", "unclear"), ("ok delete", "yes"), ("Yeah.", "yes"),
    ("yes, empty the trash", "unclear"), ("yes but wait", "unclear"), ("delete", "unclear"), ("no yes", "unclear"),
    ("No, leave it.", "no"), ("don't delete it", "no"), ("not now", "no"), ("nah", "no"), ("now", "unclear"), ("", "unclear"),
])
def test_an_answer_may_repeat_the_question(said, verdict):
    assert answer_verdict(said, 'Delete "Notes 2"?') == verdict


def test_words_that_turn_a_yes_around_are_never_taken_from_the_question():
    assert answer_verdict("yes, don't save", "Close without saving, don't save?") == "unclear"
    # Without an open question a request may begin like that.
    for request in ("no, open Notes instead", "don't send it", "cancel my order", "yes, delete it"):
        assert answer_verdict(request) == "unclear"


def test_the_brain_judges_an_answer_by_its_own_question(monkeypatch):
    monkeypatch.setattr(server, "PILL_SLACK_S", 0)

    async def run():
        s = session()
        s.transcribe = AsyncMock(return_value="Yes, delete it")
        for summary, yes in (("Delete 3 files?", True), ("Quit Notes?", None)):
            asked = asyncio.create_task(s.request("pill", "confirm.request", 0.3, confirm_id="pill", summary=summary))
            s.voice_confirm = "pill"
            await asyncio.sleep(0)
            await record(s, confirm_id="pill", recording="r")
            await s.transcription
            assert sent(s, "confirm.heard")[-1]["verdict"] == ("yes" if yes else "unclear")
            if yes:
                s.resolve("pill", True)
            assert await asked is yes
            assert not s.questions

    asyncio.run(run())


@pytest.mark.parametrize("said", ["stop", "stop, please", "arrête", "Hey Freefall, stop", "stop stop stop stop"])
def test_stop_as_an_answer_stops_the_task(said):
    async def run():
        s = session()
        await running(s)
        s.whose = AsyncMock(return_value="other")  # from any voice
        s.only_my_voice = True
        s.transcribe = AsyncMock(return_value=said)
        s.pending["pill"] = asyncio.get_running_loop().create_future()
        s.voice_confirm = "pill"
        await record(s, confirm_id="pill", recording="r")
        await s.transcription
        assert sent(s, "confirm.heard") == [{"confirm_id": "pill", "verdict": "no", "recording": "r"}]
        assert s.job.cancelled()
        s.whose.assert_not_awaited()

    asyncio.run(run())


def test_a_yes_said_while_noise_is_read_waits_its_turn_and_counts_once():
    async def run():
        s = session()
        noise, answer = reads(s, "[noise]", "yes")
        await record(s, hands_free=True, busy=True)
        pending = s.pending["pill"] = asyncio.get_running_loop().create_future()
        s.voice_confirm = "pill"
        await record(s, confirm_id="pill", recording="r")
        assert not sent(s, "confirm.heard")
        answer.set()
        noise.set()
        await s.transcription
        assert sent(s, "confirm.heard") == [{"confirm_id": "pill", "verdict": "yes", "recording": "r"}]
        assert not pending.done()  # the app answers, once

    asyncio.run(run())


def test_a_yes_that_waited_is_not_for_the_next_question():
    async def run():
        s = session()
        noise, answer = reads(s, "[noise]", "yes")
        await record(s, hands_free=True, busy=True)
        s.pending["one"] = asyncio.get_running_loop().create_future()
        s.voice_confirm = "one"
        await record(s, confirm_id="one", recording="r")
        s.pending.pop("one")
        s.pending["two"] = asyncio.get_running_loop().create_future()
        s.voice_confirm = "two"
        noise.set()
        answer.set()
        await s.transcription
        assert not sent(s, "confirm.heard") and not s.pending["two"].done()

    asyncio.run(run())


# ---------------------------------------------------------------- the wake phrase


def test_the_wake_phrase_to_an_open_microphone_is_no_task():
    async def run():
        s = session()
        await s.listen(b"", transcript="Hey Freefall", continuous=True)
        s.start.assert_not_awaited()
        assert sent(s, "audio.heard") == [{"text": "", "close": False}]
        await s.listen(b"", transcript="Hey free fall, open Notes", continuous=True)
        s.start.assert_awaited_once_with("open Notes", user=True)
        await s.listen(b"", transcript="Hey Freefall, mic off", continuous=True)
        assert sent(s, "audio.heard")[-1] == {"text": "stop listening", "close": True}

    asyncio.run(run())


@pytest.mark.parametrize("overflow", [False, True])
def test_sound_left_by_live_does_not_deafen_the_wake_phrase(monkeypatch, overflow):
    async def run():
        s = session()
        s.capabilities.add("audio.wake")
        stt = AsyncMock()
        stt.transcribe.return_value = "Hey Freefall"
        monkeypatch.setattr("freefall.server.session.make_stt", lambda *_: stt)
        s.live = Mock()
        s.live, _ = None, s.media(HEADER.pack(2, 0, 1) + voiced(100))
        s.media(HEADER.pack(2, 0, 2) + voiced(100))  # still on its way when Live ended here
        s.audio_overflow = overflow
        assert s.audio
        await s.receive(wake_frame(voiced(600)))
        await s.transcription
        assert sent(s, "audio.wake") == [{"recording": "r", "request": ""}]

    asyncio.run(run())


def test_speech_to_text_that_never_answers_ends(monkeypatch):
    monkeypatch.setattr(server, "STT_WAIT_S", 0.05)
    monkeypatch.setattr(server, "WAKE_WAIT_S", 0.05)

    async def run():
        s = session()
        s.capabilities.add("audio.wake")
        stt = Mock(transcribe=lambda *a: asyncio.sleep(60))
        monkeypatch.setattr("freefall.server.session.make_stt", lambda *_: stt)
        monkeypatch.setattr("freefall.server.session.local_speech.downloaded", lambda **_: None)
        await s.receive(wake_frame(voiced(100)))
        await asyncio.wait_for(s.transcription, 5)
        assert sent(s, "audio.wake") == [{"recording": "r"}]
        await record(s, recording="talk")
        await asyncio.wait_for(s.transcription, 5)
        (error,) = sent(s, "error")
        assert error["code"] == "audio" and error["speech_fallback"] is True
        assert error["recording"] == "talk"  # the app gives Apple's speech this one and no other

    asyncio.run(run())


def test_is_stop_stays_a_whole_utterance():
    assert is_stop("stop stop stop stop stop") and is_stop("Hey free fall stop")
    assert not is_stop("stop the timer") and not is_stop("stop stop the timer")


def test_what_is_said_next_never_overtakes_what_waits():
    """The recording before it has just ended and the waiting one has not begun."""
    async def run():
        s = session()
        order = []

        async def one(name):
            order.append(name)

        s.hear(lambda: one("first"))
        s.hear(lambda: one("second"))
        s.hearing[0].add_done_callback(lambda _: s.hear(lambda: one("third")))
        await s.hearing[1]
        await s.transcription
        assert order == ["first", "second", "third"]

    asyncio.run(run())


def test_each_recording_keeps_its_own_pointer():
    async def run():
        s = session()
        first, second = reads(s, "click", "click")
        at = []
        s.start = AsyncMock(side_effect=lambda *a, **k: at.append(s.request_pointer))
        await record(s, hands_free=True, pointer={"x": 1, "y": 2})
        await record(s, hands_free=True, pointer={"x": 3, "y": 4})
        first.set()
        second.set()
        await s.transcription
        assert len(at) == 2 and at[0] != at[1]

    asyncio.run(run())


@pytest.mark.parametrize("said, stops", [
    ("Hey Freefall, stop.", True), ("Stop!", True), ("Hey Freefall, open Notes", False), ("Hey Freefall", False), ("don't stop now", False),
])
def test_only_a_stop_is_taken_while_the_app_waits_and_a_task_runs(said, stops):
    async def run():
        s = session()
        s.capabilities.add("audio.wake")
        await running(s)
        s.whose = AsyncMock(return_value="other")  # any voice may stop
        s.listener = lambda *a, **k: SimpleNamespace(transcribe=AsyncMock(return_value=said))
        await s.receive(wake_frame(voiced(600)))
        await s.transcription
        assert s.job.cancelled() is stops
        assert sent(s, "audio.wake") == [{"recording": "r"}]  # never opens the microphone or starts anything
        s.start.assert_not_awaited()
        await s.stop()

    asyncio.run(run())


# ---------------------------------------------------------------- names on the screen


@pytest.mark.parametrize("case", ["request", "a task runs", "an answer", "cloud speech", "just looked"])
def test_the_screen_is_looked_at_when_a_request_begins(case):
    """The names for the speech model were those of the last request's screen."""

    async def run():
        s = session()
        s.capabilities.add("core")
        s.mode, s.local, s.core_names, s.platform = "drive", False, "OldPage", "macos"  # the hints are for the Mac
        s.cfg.stt = "openai:x" if case == "cloud speech" else "whisper:small"
        if case == "a task runs":
            await running(s)
        if case == "an answer":
            s.voice_confirm = "pill"
        if case == "just looked":
            s.ahead = ("ahead_x", s.clock.now() - 1)
        await s.receive(HEADER.pack(2, 0, 1) + voiced(100))
        await s.receive(HEADER.pack(2, 0, 2) + voiced(100))
        await asyncio.sleep(0)
        looks = sent(s, "core.step")
        assert len(looks) == (case == "request")
        assert not s.pending  # nobody waits for it, so "Hey Freefall" and answers go on
        if looks:
            assert set(looks[0]) == {"query_id"}  # a look, never a step
            state = {"window": "", "text": {"lines": ["class StockPracticeOne {"]}, "elements": []}
            await s.receive(json.dumps({"type": "core.result", "data": {"query_id": "ahead_of_another_time", "ok": True, "state": state}}))
            assert s.core_names == "OldPage"
            hints = s.listener("whisper:small").hints
            await s.receive(json.dumps({"type": "core.result", "data": {**looks[0], "ok": True, "state": state}}))
            assert hints.names() == "StockPracticeOne"  # also for a reading that began before
        if s.job:
            s.job.cancel()

    asyncio.run(run())
