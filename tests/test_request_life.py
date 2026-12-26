"""One request after another in a session: what is said while another is heard, busy, or stopping."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from freefall.config import Config
from freefall.server import Hub, core_run
from freefall.server.core_run import CoreRun
from freefall.server.session import Session
from test_early_stt import HEADER, voiced


def session(heard):
    """Speech-to-text gives `heard` in turn, each only when `s.go` is set."""
    s = Session(Config(stt="whisper-local", stt_early="off"))
    s.capabilities = {"confirm.voice", "audio.session", "audio.wake"}
    s.emit, s.start, s.go, words = AsyncMock(), AsyncMock(), asyncio.Event(), list(heard)

    async def transcribe(pcm, *args, **kwargs):
        await s.go.wait()
        return words.pop(0)

    s.transcribe = transcribe
    return s


async def say(s, **end):
    await s.receive(HEADER.pack(2, 0, 1) + voiced(600))
    await s.receive(json.dumps({"type": "input.audio.end", "data": end}))
    await asyncio.sleep(0)


async def settle(s):
    for _ in range(50):
        await asyncio.sleep(0)
    if s.transcription:
        await asyncio.gather(s.transcription, return_exceptions=True)


def test_stop_said_while_the_last_words_are_still_transcribed():
    async def run():
        s = session(["open Notes", "stop"])
        s.job = asyncio.create_task(asyncio.sleep(60))
        await say(s, hands_free=True, busy=True)
        await say(s, hands_free=True, busy=True)
        s.go.set()
        await settle(s)
        await settle(s)
        assert s.job.cancelled()

    asyncio.run(run())


def test_nothing_waiting_runs_after_a_stop():
    async def run():
        s = session(["one", "two"])
        await say(s, hands_free=True)
        await say(s, hands_free=True)
        await s.stop()
        s.go.set()
        await settle(s)
        s.start.assert_not_awaited()
        assert not s.reading() and all(t.done() for t in s.hearing)

    asyncio.run(run())


def test_push_to_talk_is_not_lost_to_a_check_for_the_wake_phrase():
    async def run():
        s = session(["open Notes"])
        hold = asyncio.Event()

        async def check(recording, pcm):
            await hold.wait()

        s.listener = lambda *a, **k: type("L", (), {"transcribe": staticmethod(check)})
        s.hear(lambda: s.check_wake("w", voiced(600)))
        s.wake_check = s.transcription
        await asyncio.sleep(0)
        await say(s)
        s.go.set()
        await settle(s)
        s.start.assert_awaited_once_with("open Notes", user=True)
        # The app waits for this answer before it listens for the phrase again.
        s.emit.assert_any_await("audio.wake", recording="w")

    asyncio.run(run())


def test_stop_in_any_language_answers_a_question():
    async def run():
        s = session(["arrête"])
        s.go.set()
        s.pending["pill"] = asyncio.get_running_loop().create_future()
        s.voice_confirm = "pill"
        s.job = asyncio.create_task(asyncio.sleep(60))
        await s.receive(HEADER.pack(2, 0, 1) + voiced(600))
        await s.receive(json.dumps({"type": "input.audio.end", "data": {"confirm_id": "pill", "recording": "r"}}))
        await settle(s)
        assert s.job.cancelled()

    asyncio.run(run())


def test_a_yes_to_was_that_you_does_nothing_after_a_stop():
    async def run():
        s = session([])
        s.ask_who("open Notes")
        await asyncio.sleep(0)
        s.resolve(s.who[0], True)
        await s.stop()
        await settle(s)
        s.start.assert_not_awaited()

    asyncio.run(run())


def test_the_app_hears_of_a_stop_before_a_slow_cleanup():
    async def run():
        s = session([])
        cleaned = asyncio.Event()

        async def slow():
            try:
                await asyncio.sleep(60)
            finally:
                await cleaned.wait()

        s.job = asyncio.create_task(slow())
        await asyncio.sleep(0)
        stopping = asyncio.create_task(s.stop())
        await asyncio.sleep(0.01)
        try:
            s.emit.assert_any_await("computer.label.updated", label="Paused")
        finally:
            cleaned.set()
            await stopping

    asyncio.run(run())


@pytest.mark.parametrize("spoken", [True, False])
def test_a_request_while_another_runs_says_why_it_did_not_start(spoken):
    from freefall.server.session import Busy

    async def run():
        s = session([])
        del s.start
        s.job = asyncio.create_task(asyncio.sleep(60))
        if spoken:
            await s.listen(b"", transcript="open Notes")
            assert s.emit.await_args.kwargs["message"] == str(Busy())
        else:
            with pytest.raises(Busy):
                await s.receive(json.dumps({"type": "input.text.append", "data": {"text": "open Notes"}}))
        assert len(str(Busy())) <= 40  # the pill's line
        await s.stop()

    asyncio.run(run())


def test_two_requests_at_once_never_both_run(monkeypatch):
    """start() waits for the list of apps; another request may begin meanwhile."""
    from freefall.server.session import Busy

    async def run():
        s = session([])
        del s.start
        s.mode, s.spoken = "drive", True
        s.modes, s.consent, s.platform = {"drive"}, True, "macos"
        monkeypatch.setattr("freefall.apps.installed", lambda: ("Notes",))
        other = []

        async def thread(fn, *args):
            other.append(asyncio.create_task(asyncio.sleep(60)))
            s.job = other[0]

        monkeypatch.setattr("freefall.server.session.asyncio.to_thread", thread)
        with pytest.raises(Busy):
            await s.start("find the calendar", user=True)
        assert s.job is other[0]
        await s.stop()

    asyncio.run(run())


@pytest.mark.parametrize("open_then", [True, False])
def test_a_yes_said_while_earlier_words_are_transcribed_waits_for_them(open_then):
    async def run():
        s = session(["[noise]", "yes"])
        s.pending["pill"] = asyncio.get_running_loop().create_future()
        s.job = asyncio.create_task(asyncio.sleep(60))
        await say(s, hands_free=True, busy=True)
        s.voice_confirm = "pill"
        await say(s, confirm_id="pill", recording="r")
        if not open_then:
            s.resolve("pill", False)  # answered another way: the late yes is for nothing
        s.go.set()
        await settle(s)
        await settle(s)
        heard = [c for c in s.emit.await_args_list if c.args[0] == "confirm.heard"]
        assert [c.kwargs["verdict"] for c in heard] == (["yes"] if open_then else [])
        await s.stop()

    asyncio.run(run())


def test_a_yes_from_before_was_that_you_is_no_answer_to_it():
    async def run():
        s = session(["open Notes", "yes"])
        s.whose = AsyncMock(side_effect=["unsure", "me"])
        s.only_my_voice = True
        await say(s, hands_free=True)
        await say(s, hands_free=True)
        s.go.set()
        await settle(s)
        await settle(s)
        assert not s.pending[s.who[0]].done()
        s.start.assert_not_awaited()
        await s.stop()

    asyncio.run(run())


class Wire:
    """One connection of the app: hands over what it was given, keeps what came back."""

    def __init__(self, *events):
        self.request, self.events, self.sent = SimpleNamespace(path="/v1/session"), list(events), []

    async def recv(self):
        return self.events.pop(0)

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self.events:
            raise StopAsyncIteration
        return self.events.pop(0)

    async def send(self, raw):
        self.sent.append(json.loads(raw))

    async def close(self, *args):
        self.sent.append({"type": "closed", "data": args})


CREATE = json.dumps({"type": "session.create", "data": {}})


def test_one_failed_event_does_not_end_the_connection(monkeypatch):
    async def run():
        seen = []

        async def receive(self, msg):
            seen.append(msg)
            if msg == "bad":
                raise RuntimeError("no such model")

        monkeypatch.setattr(Session, "receive", receive)
        ws = Wire(CREATE, "bad", "good")
        await Hub(Config()).websocket(ws)
        assert seen == ["bad", "good"]
        assert ws.sent[-1]["data"]["code"] == "bad_event"

    asyncio.run(run())


@pytest.mark.parametrize("owner", [True, False])
def test_undo_that_still_means_the_last_request_after_a_reconnect(monkeypatch, owner):
    async def run():
        seen = []

        async def receive(self, msg):
            seen.append(CoreRun(self, None).history())
            self.core_history.append((core_run.real_now(), msg))

        monkeypatch.setattr(Session, "receive", receive)
        hub = Hub(Config())
        monkeypatch.setattr(hub, "owner_proof", lambda data: "proof" if owner else None)
        await hub.websocket(Wire(CREATE, "one"))
        await hub.websocket(Wire(CREATE, "two"))
        assert seen == [[], ["one"] if owner else []]

    asyncio.run(run())
