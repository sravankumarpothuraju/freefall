"""Only my voice: the profile, the check, and what hands-free does with it.
The voice model is a fake: no download, microphone or planner."""

import asyncio
import base64
import json
import stat
from unittest.mock import AsyncMock, Mock

import pytest

np = pytest.importorskip("numpy")

from freefall.audio import local_speech, my_voice  # noqa: E402
from freefall.config import Config  # noqa: E402
from freefall.server.session import HEARD_KEPT, Session  # noqa: E402
from test_early_stt import HEADER, quiet, tone, voiced  # noqa: E402

RATE = 24000


@pytest.fixture(autouse=True)
def rig(tmp_path, monkeypatch):
    """A "voice" is the pitch of a tone: 200 Hz is the user, 1000 Hz is not."""
    monkeypatch.setenv("FREEFALL_MY_VOICE", str(tmp_path / "my-voice.json"))
    monkeypatch.setattr(my_voice, "model_problem", lambda: None)

    def fake(wave):
        power = np.abs(np.fft.rfft(wave[:16000], 16000))
        me, other = power[150:250].max(), power[950:1050].max()
        if 0.5 < me / max(other, 1e-9) < 2:
            return np.array([0.4, 0.0, 0.917], np.float32)  # near both, sure of neither
        out = np.array([me, other, 0.0], np.float32)
        return out / np.linalg.norm(out)

    monkeypatch.setattr(my_voice, "_embedder", fake)


ME, OTHER = tone(3000, -20), tone(3000, -20, hz=1000)
BOTH = b"".join(  # as loud as each other
    ((a := int.from_bytes(ME[i : i + 2], "little", signed=True)) // 2 + int.from_bytes(OTHER[i : i + 2], "little", signed=True) // 2)
    .to_bytes(2, "little", signed=True) for i in range(0, len(ME), 2)
)


def learned():
    my_voice.learn(ME * 10, RATE)


def test_learn_check_and_forget():
    with pytest.raises(my_voice.MyVoiceError, match="does not know your voice"):
        my_voice.check(ME, RATE)
    learned()
    assert my_voice.check(ME, RATE) == "me"
    assert my_voice.check(OTHER, RATE) == "other"
    assert my_voice.check(ME[: RATE // 2], RATE) == "unsure"  # a quarter second says nothing
    assert my_voice.check(quiet(1000), RATE) == "unsure"
    my_voice.forget()
    my_voice.forget()
    assert not my_voice.path().exists()


def test_the_file_is_private_and_holds_no_recording():
    learned()
    assert stat.S_IMODE(my_voice.path().stat().st_mode) == 0o600
    saved = json.loads(my_voice.path().read_text())
    assert set(saved) == {"version", "model", "size", "voice"} and len(saved["voice"]) < 1000
    assert [p.name for p in my_voice.path().parent.iterdir()] == ["my-voice.json"]


def test_a_bad_recording_keeps_the_old_profile():
    learned()
    before = my_voice.path().read_bytes()
    with pytest.raises(my_voice.MyVoiceError, match="Only 3 s"):
        my_voice.learn(ME + quiet(30000), RATE)
    with pytest.raises(my_voice.MyVoiceError, match="more than one voice"):
        my_voice.learn((ME * 5 + OTHER * 5), RATE)
    assert my_voice.path().read_bytes() == before


@pytest.mark.parametrize("damage", ["{", "[]", '{"version": 1}', "old model"])
def test_a_damaged_or_old_profile_says_so(damage):
    learned()
    if damage == "old model":
        damage = json.dumps(json.loads(my_voice.path().read_text()) | {"model": "x"})
    my_voice.path().write_text(damage)
    with pytest.raises(my_voice.MyVoiceError, match="Record it again"):
        my_voice.check(ME, RATE)
    assert "Record it again" in my_voice.state()["problem"]


def test_state_and_missing_model(monkeypatch, tmp_path):
    monkeypatch.setattr(local_speech, "installed", lambda spec: True)
    assert my_voice.state() == {"model": True, "profile": False, "problem": my_voice.NO_PROFILE}
    learned()
    assert my_voice.state() == {"model": True, "profile": True}
    monkeypatch.undo()
    monkeypatch.setenv("FREEFALL_MODELS_DIR", str(tmp_path))
    monkeypatch.setattr(local_speech, "python_supported", lambda: True)
    monkeypatch.setattr(local_speech, "runtime_available", lambda: True)
    assert my_voice.model_problem() == my_voice.NO_MODEL


def test_the_voice_model_is_never_used_for_speech():
    assert my_voice.MODEL not in local_speech.MODELS and not local_speech.is_local(my_voice.MODEL)
    assert local_speech.model_dir(my_voice.MODEL).name == "wespeaker-voxceleb-resnet34"


# ------------------------------------------------------------------ in a session
def session(text, on=True):
    s = Session(Config(stt="whisper-local", stt_early="off"))
    s.capabilities = {"confirm.voice", "audio.session", "audio.wake"}
    s.sent = []

    async def emit(kind, **data):
        s.sent.append((kind, data))

    s.emit = emit
    s.start = AsyncMock()
    s.stop = AsyncMock()
    s.transcribe = AsyncMock(return_value=text)
    s.only_my_voice = on
    return s


async def say(s, pcm, **end):
    await s.receive(HEADER.pack(2, 0, 1) + pcm)
    await s.receive(json.dumps({"type": "input.audio.end", "data": {"hands_free": True, **end}}))
    await s.transcription


def kinds(s):
    return [k for k, _ in s.sent]


@pytest.mark.parametrize("pcm,on,starts", [(ME, True, True), (OTHER, True, False), (OTHER, False, True)])
def test_only_my_voice_starts_something(pcm, on, starts):
    learned()

    async def run():
        s = session("open Notes", on)
        await say(s, pcm)
        assert s.start.await_count == starts
        assert ("audio.heard" in kinds(s)) is starts
        assert starts or not s.sent  # another voice changes nothing on screen

    asyncio.run(run())


@pytest.mark.parametrize("text", ["stop", "cancel", "stop, please", "mic off"])
def test_stop_works_from_any_voice_and_without_a_profile(text):
    async def run():
        for ready in (False, True):
            if ready:
                learned()
            s = session(text)
            await say(s, OTHER)
            assert s.stop.await_count == (text != "mic off")
            assert text != "mic off" or s.sent == [("audio.heard", {"text": "stop listening", "close": True})]
            s.start.assert_not_awaited()

    asyncio.run(run())


def test_held_talk_keys_are_not_checked():
    async def run():
        s = session("open Notes")
        await say(s, OTHER, hands_free=False)
        s.start.assert_awaited_once()

    asyncio.run(run())


def test_no_profile_is_said_once_and_starts_nothing():
    async def run():
        s = session("open Notes")
        await say(s, ME)
        await say(s, ME)
        s.start.assert_not_awaited()
        assert kinds(s) == ["say"] and "Record it in Settings" in s.sent[0][1]["text"]

    asyncio.run(run())


@pytest.mark.parametrize("answer", ["click", "cancel", "my yes", "another yes", "any no", "newer"])
def test_unsure_asks_and_waits(answer):
    learned()

    async def run():
        s = session("save")
        await say(s, BOTH)
        await asyncio.sleep(0)
        s.start.assert_not_awaited()
        kind, asked = s.sent[-1]
        assert kind == "confirm.request" and asked["who"] is True and asked["summary"] == "save"
        assert "voice" not in asked
        key = asked["confirm_id"]
        if answer in ("click", "cancel"):
            await s.receive(json.dumps({"type": "confirm.reply", "data": {"confirm_id": key, "approved": answer == "click"}}))
        else:
            s.transcribe.return_value = {"any no": "no", "newer": "open Notes"}.get(answer, "yes")
            await say(s, OTHER if answer in ("another yes", "any no") else ME)
        for _ in range(5):
            await asyncio.sleep(0)
        await s.transcription
        started = [c.args[0] for c in s.start.await_args_list]
        assert started == {"click": ["save"], "my yes": ["save"], "newer": ["open Notes"]}.get(answer, [])
        assert (s.who is None) is (answer != "another yes")
        s.drop_who()
        await asyncio.sleep(0)

    asyncio.run(run())


@pytest.mark.parametrize("said,pcm,verdict", [
    ("yes", ME, "yes"), ("yes", OTHER, "unclear"), ("yes", BOTH, "unclear"), ("no", OTHER, "no"),
])
def test_only_my_yes_approves(said, pcm, verdict):
    learned()

    async def run():
        s = session(said)
        s.pending["pill"] = asyncio.get_running_loop().create_future()
        s.voice_confirm = "pill"
        await s.answer_audio("pill", "r", pcm)
        assert s.sent[0] == ("confirm.heard", {"confirm_id": "pill", "verdict": verdict, "recording": "r"})
        told = [d["text"] for kind, d in s.sent[1:] if kind == "say"]
        assert len(s.sent) == 1 + len(told) and len(told) == (verdict == "unclear")
        assert not any("yes" in t.lower() for t in told)  # read aloud beside an open microphone

    asyncio.run(run())


def test_unsure_yes_goes_through_the_same_start():
    """"Was that you?" only says who spoke: start() still asks its own questions."""
    learned()

    async def run():
        s = session("quit Notes")
        s.ask_who("quit Notes")
        await asyncio.sleep(0)
        s.resolve(s.who[0], True)
        for _ in range(5):
            await asyncio.sleep(0)
        await s.transcription
        s.start.assert_awaited_once_with("quit Notes", user=True)

    asyncio.run(run())


@pytest.mark.parametrize("pcm,said,request_", [
    (ME, "Hey Freefall, open Notes", "open Notes"), (OTHER, "Hey Freefall, open Notes", None),
    (BOTH, "Hey Freefall, open Notes", ""), (BOTH, "Hey Freefall", ""),
])
def test_wake_phrase(pcm, said, request_):
    learned()

    async def run():
        s = session("")
        s.listener = lambda *a, **k: type("STT", (), {"transcribe": AsyncMock(return_value=said)})()
        await s.check_wake("r", pcm)
        await asyncio.sleep(0)
        assert s.sent[0] == ("audio.wake", {"recording": "r", **({} if request_ is None else {"request": request_})})
        assert ("confirm.request" in kinds(s)) is (pcm is BOTH and "open" in said)
        s.drop_who()
        await asyncio.sleep(0)

    asyncio.run(run())


def test_settings_events():
    async def run():
        s = session("", on=False)
        sample = base64.b64encode(ME * 10).decode()

        async def send(**data):
            await s.receive(json.dumps({"type": "my_voice.set", "data": data}))
            await s.voice_setup
            return s.sent[-1][1]

        with pytest.raises(ValueError, match="only the app"):
            await send(learn=sample)
        for bad in ({"on": 1}, {"learn": 3}, {"learn": "A" * 6_000_001}):
            with pytest.raises(ValueError):
                await send(**bad)
        s.owner = True
        assert (await send(learn=base64.b64encode(ME).decode()))["failed"].startswith("Only 3 s")
        got = await send(learn=sample)
        assert got["profile"] and "failed" not in got and got["on"] is False
        assert (await send(on=True))["on"] and s.only_my_voice
        assert not (await send(forget=True))["profile"]
        assert sample[:200] not in json.dumps(s.sent)

    asyncio.run(run())


@pytest.mark.parametrize("pcm, verdict", [
    (ME + OTHER, "unsure"), (OTHER + ME + ME, "other"), (ME + ME + OTHER[: len(OTHER) * 3 // 4], "unsure"),
    (ME + ME + ME, "me"), (OTHER + OTHER, "other"),
])
def test_another_voice_in_the_same_recording_counts(pcm, verdict, monkeypatch):
    """A call's voice right before or after the user's own words."""
    learned()
    said, how = my_voice.measure(pcm, RATE)
    assert said == verdict
    assert ("lowest part" in how) is (verdict == "unsure" and "match" in how)


def test_a_mixed_recording_starts_nothing_and_asks_who(monkeypatch):
    learned()
    lines = []
    monkeypatch.setattr("freefall.server.session.log", lambda *a, **k: lines.append(str(a[0])))
    # The fake voice model hears the loudest pitch, so the user sounds loudest overall.
    real = my_voice._embedder
    monkeypatch.setattr(my_voice, "_embedder", lambda w: real(w) if len(w) <= 2 * my_voice.RATE else np.array([1, 0, 0], np.float32))

    async def run():
        s = session("Freefall has reopened and this call is also on.")
        # Without the other voice, its words are gone too.
        said = iter(["Freefall has reopened and this call is also on.", "Freefall has reopened"])
        s.transcribe = AsyncMock(side_effect=lambda *a, **k: next(said))
        await say(s, ME + OTHER)
        await asyncio.sleep(0)
        s.start.assert_not_awaited()
        assert "confirm.request" in kinds(s)
        s.drop_who()
        await asyncio.sleep(0)
        assert "not sure who spoke" in lines[-2] and "other words" in lines[-1] and "reopened" not in "".join(lines)

    asyncio.run(run())


@pytest.mark.parametrize("reply", ["yes", "Yes, that was me"])
def test_identity_retries_use_only_same_question_audio(reply):
    async def run():
        s = session("add three blank lines")
        s.ask_who("add three blank lines")
        await asyncio.sleep(0)
        s.transcribe.return_value = reply
        s.whose = AsyncMock(side_effect=["unsure"] * 2 + ["other"] + ["unsure"] * 4 + ["me"])  # an unsure yes is compared with earlier ones too
        await say(s, ME)
        await say(s, OTHER)
        await say(s, ME)
        s.start.assert_not_awaited()
        assert s.whose.await_count == 5
        await say(s, ME)
        s.whose.assert_awaited_with(ME + ME, confirmed=False)
        for _ in range(5):
            await asyncio.sleep(0)
        await s.transcription
        s.start.assert_awaited_once_with("add three blank lines", user=True)
        assert s.unsure_yes == ("", [])

    asyncio.run(run())


@pytest.mark.parametrize("late, discard, key, told", [
    ("early audio", False, "pill", True),
    ("line full", False, "pill", True), ("line full", True, "pill", False), ("line full", False, "other", False),
])
def test_an_answer_that_was_not_transcribed_is_said_to_be_unclear(late, discard, key, told):
    """Or the app waits for its result and takes no second answer."""

    async def run():
        s = session("yes", on=False)
        pending = s.pending["pill"] = asyncio.get_running_loop().create_future()
        if late == "line full":
            s.voice_confirm = "pill"
            s.hearing = [asyncio.create_task(asyncio.sleep(60)) for _ in range(HEARD_KEPT)]
            s.transcription = s.hearing[-1]
        before = s.transcription
        await s.receive(HEADER.pack(2, 0, 1) + ME)
        s.voice_confirm = "pill"
        end = {"confirm_id": key, "recording": "r", "discard": discard}
        await s.receive(json.dumps({"type": "input.audio.end", "data": end}))
        assert s.sent == ([("confirm.heard", {"confirm_id": "pill", "verdict": "unclear", "recording": "r"})] if told else [])
        assert s.transcription is before and not s.audio and not pending.done()
        for t in s.hearing:
            t.cancel()
        await asyncio.gather(*s.hearing, return_exceptions=True)
        await s.receive(HEADER.pack(2, 0, 2) + ME)
        await s.receive(json.dumps({"type": "input.audio.end", "data": {"confirm_id": "pill", "recording": "r2"}}))
        await s.transcription
        assert s.sent[-1] == ("confirm.heard", {"confirm_id": "pill", "verdict": "yes", "recording": "r2"})

    asyncio.run(run())


@pytest.mark.parametrize("again, starts", [("Open the calculator.", True), ("Open the calculator and buy it now", False), ("", False)])
def test_a_noise_beside_the_users_words_does_not_drop_them(again, starts, monkeypatch):
    """Dec 26: "not sure who spoke, nothing started (match 0.73, lowest part 0.05)" for the user's own request."""
    learned()
    real = my_voice._embedder
    monkeypatch.setattr(my_voice, "_embedder", lambda w: real(w) if len(w) <= 2 * my_voice.RATE else np.array([1, 0, 0], np.float32))
    mine = my_voice.without_others(ME + OTHER, RATE)
    left = np.frombuffer(mine, "<i2")
    assert abs(len(mine) - len(ME + OTHER)) < RATE // 10 and np.abs(left[-RATE:]).max() == 0 and np.abs(left[:RATE]).max() > 1000
    assert my_voice.without_others(ME + ME, RATE) is None

    async def run():
        s = session("Open the calculator")
        said = iter(["Open the calculator", again])
        s.transcribe = AsyncMock(side_effect=lambda *a, **k: next(said))
        await say(s, ME + OTHER)
        await asyncio.sleep(0)
        assert s.start.await_count == (1 if starts else 0)
        assert ("confirm.request" in kinds(s)) is not starts
        s.drop_who()
        await asyncio.sleep(0)

    asyncio.run(run())


def test_a_short_yes_is_known_by_an_earlier_one():
    """Dec 26: every first "Yes." (0.5 s, match 0.24 to 0.41) had to be said again."""
    learned()
    kept = my_voice._profile().copy()
    assert my_voice.measure_yes(BOTH, RATE)[0] == "unsure"  # nothing known yet
    with pytest.raises(my_voice.MyVoiceError):
        my_voice._profile("answers")
    assert my_voice.measure_yes(ME[:RATE * 2], RATE)[0] == "me"
    assert len(my_voice._profile("answers")) == 1 and (my_voice._profile() == kept).all()
    real = my_voice._embedder
    quick = ME[:RATE]  # half a second
    for near, whose in ((0.6, "me"), (0.5, "unsure")):  # 0.4 by the profile: unsure
        my_voice._save(kept, answers=np.array([[0.0, 1.0, 0.0]], np.float32))
        my_voice._embedder = lambda w, n=near: np.array([0.4, n, (1 - 0.16 - n * n) ** 0.5], np.float32)
        assert my_voice.measure_yes(quick, RATE)[0] == whose
        assert len(my_voice._profile("answers")) == 1  # only a yes the profile knows is learned from
    my_voice._embedder = real
    assert my_voice.measure_yes(OTHER[:RATE * 2], RATE)[0] == "other"
    learned()  # a new recording starts over
    with pytest.raises(my_voice.MyVoiceError):
        my_voice._profile("answers")


@pytest.mark.parametrize("said,pcm,starts", [
    ("scroll down a little instead", ME, True), ("scroll down a little instead", OTHER, False),
    ("yes but wait a moment", ME, False), ("why now", ME, False),
])
def test_something_else_said_to_a_question_declines_it_and_is_done(said, pcm, starts):
    learned()

    async def run():
        s = session(said)
        s.stop = AsyncMock()
        s.pending["pill"] = asyncio.get_running_loop().create_future()
        s.voice_confirm = "pill"
        await s.answer_audio("pill", "r", pcm)
        assert s.sent[0][1]["verdict"] == "unclear"  # never a yes
        assert [c.args[0] for c in s.start.await_args_list] == ([said] if starts else [])
        assert s.stop.await_count == int(starts)

    asyncio.run(run())


def test_a_recording_the_user_said_yes_to_is_known_next_time():
    """Dec 26: with music taken out, the user's own requests matched 0.42 to 0.46."""
    learned()
    kept = my_voice._profile().copy()
    real = my_voice._embedder
    try:
        my_voice._embedder = lambda w: np.array([0.45, 0.0, 0.893], np.float32)
        assert my_voice.check(ME, RATE) == "unsure"
        assert my_voice.remember(ME, RATE)
        assert my_voice.check(ME, RATE) == "me" and (my_voice._profile() == kept).all()
        assert my_voice.measure_yes(ME[: RATE * 2], RATE)[0] == "unsure"  # a yes to a question is judged as before
        my_voice._embedder = lambda w: np.array([0.05, 0.0, 0.999], np.float32)
        assert not my_voice.remember(OTHER, RATE)  # a song
        for _ in range(9):
            my_voice._embedder = lambda w: np.array([0.45, 0.0, 0.893], np.float32)
            my_voice.remember(ME, RATE)
        assert len(my_voice._profile("confirmed")) == my_voice.CONFIRMED_KEPT
    finally:
        my_voice._embedder = real
    assert my_voice.check(OTHER, RATE) == "other"


def test_what_was_learned_later_settles_a_doubt_and_nothing_else(monkeypatch):
    """A review found: a voice far from the profile passed beside one remembered
    recording, and two unsure answers approved an action through it."""
    learned()
    rows, near = my_voice._profile(), np.array([[0.4, 0.0, 0.917]], np.float32)
    my_voice._save(rows, confirmed=near)
    assert my_voice.measure(BOTH, RATE)[0] == "me"  # unsure alone, and the user said it was them
    assert my_voice.measure(BOTH, RATE, confirmed=False)[0] == "unsure"
    monkeypatch.setattr(my_voice, "_embedder", lambda w: np.array([0.1, 0.0, 0.995], np.float32))
    assert my_voice.measure(ME, RATE)[0] == "other"

    async def run():
        s = session("yes")
        monkeypatch.setattr(my_voice, "_embedder", lambda w: near[0])
        assert not await s.yes_is_mine("k", ME) and not await s.yes_is_mine("k", ME) and not await s.yes_is_mine("k", ME, "me")

    asyncio.run(run())


def test_a_forgotten_profile_does_not_come_back(monkeypatch):
    import threading

    learned()
    real, busy, go = my_voice._embedder, threading.Event(), threading.Event()

    def slow(wave):
        busy.set()
        go.wait(5)
        return real(wave)

    monkeypatch.setattr(my_voice, "_embedder", slow)
    learning = threading.Thread(target=my_voice.remember, args=(ME, RATE))
    learning.start()
    assert busy.wait(5)
    forgetting = threading.Thread(target=my_voice.forget)
    forgetting.start()
    go.set()
    learning.join(5), forgetting.join(5)
    assert not my_voice.path().exists()


@pytest.mark.parametrize("reply, starts", [("Maybe it was me", False), ("Not that was me", False), ("is that was me.", True), ("Yeah it was me", True), ("It was me", True)])
def test_only_a_clear_answer_says_who_it_was(reply, starts):
    learned()

    async def run():
        s = session("open Notes")
        s.ask_who("open Notes")
        await asyncio.sleep(0)
        key, s.resolve = s.who[0], Mock()
        s.transcribe.return_value = reply
        s.whose = AsyncMock(return_value="me")
        await say(s, ME)
        assert (((key, True),) in s.resolve.call_args_list) is starts
        s.drop_who()

    asyncio.run(run())


def test_a_short_unclear_answer_keeps_the_question():
    """Dec 27: it was asked again about the answer, and the request was lost."""
    learned()

    async def run():
        s = session("open Notes")
        s.ask_who("open Notes")
        await asyncio.sleep(0)
        first = s.who
        s.transcribe.return_value = "That was mean."
        s.whose = AsyncMock(return_value="unsure")
        await say(s, ME)
        assert s.who is first and "say" in kinds(s)
        s.transcribe.return_value = "Open the calendar for next week"
        await say(s, ME)
        assert s.who is not None and s.who is not first  # something new to ask about
        s.drop_who()

    asyncio.run(run())


@pytest.mark.parametrize("text, starts", [("name free form", []), ("Name free form open notes", ["open Notes."]), ("make a new note", ["make a new note"]), ("stop", [])])
def test_the_phrase_to_an_open_microphone_counts_by_its_sound(text, starts):
    """Dec 27: "Hey Freefall" was heard as "name free form", and Freeform was meant to be asked about."""

    async def run():
        s = session(text, on=False)
        if text != "make a new note":
            s.hear_called(text, "Hey Freefall, open Notes." if starts else "Hey Freefall")
        await say(s, ME)
        assert [c.args[0] for c in s.start.await_args_list] == starts
        assert s.called == ("", "")

    asyncio.run(run())


@pytest.mark.parametrize("text, whose, asked", [
    ("Hey Freephones.", "me", ""), ("Hey Free Fond, open Notes.", "me", "open Notes."), ("Hey free phone open notes", "me", ""),
    ("Hey Freephones.", "other", None), ("Hey Freephones.", "unsure", ""), ("He feels better now.", "me", None),
    ("A free ticket for the show.", "me", None), ("Okay, three more minutes.", "me", None), ("Hey, please follow me.", "me", None),
    ("Hey fresh coffee", "me", None),
])
def test_a_name_garbled_by_music_counts_in_the_users_voice(text, whose, asked):
    """Dec 27: said twice over music, "almost the wake phrase" twice."""

    async def run():
        s = session(text)
        s.supports_wake = lambda: True
        s.read, s.whose = AsyncMock(return_value=text), AsyncMock(return_value=whose)
        await s.check_wake("r", ME)
        assert s.sent[0] == ("audio.wake", {"recording": "r", **({} if asked is None else {"request": asked})})
        s.only_my_voice, s.sent = False, []
        await s.check_wake("r", ME)
        assert "request" not in s.sent[0][1]  # without a voice to check it stays strict

    asyncio.run(run())
