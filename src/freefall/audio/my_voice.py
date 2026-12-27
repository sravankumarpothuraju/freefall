"""Only my voice: does a recording sound like the person who set Freefall up?

A convenience filter for hands-free listening, so another person, a video or
a song does not start a task. It is not security: a recording of the user can
pass. It never answers an approval by itself and never skips one.

  state()            what is ready: the model, the voice profile, and why not
  learn(pcm, rate)   make the profile from about a minute of the user's speech
  check(pcm, rate)   "me", "other" or "unsure" for one recording
  forget()           delete the profile

The profile is a list of numbers made by the voice model. It stays in one
file only this user can read. The recordings are never saved or logged.
"""

from __future__ import annotations

import base64
import json
import os
import sys
import tempfile
import threading
from pathlib import Path

from . import local_speech
from .local_speech import RATE
from .utterance import SILENCE_DBFS

MODEL = "my-voice"
VERSION = 1
FRAME = RATE * 30 // 1000
DROP_DB = 30.0  # quieter than the loud parts by more than this is not the voice
GAP = 10  # frames of quiet kept inside a sentence (0.3 s)
PIECE_S = 2.5  # the profile is made of pieces about as long as a request
LEARN_S = 20.0  # speech needed for a profile
SAME = 0.5  # a piece of the setup recording this close to the rest is the same voice
SHORT_S = 0.25  # less speech than this is never enough to tell

# (speech in seconds, "me" at or above, "other" below); between them is "unsure".
# Set on 11 computer voices (clean, far, soft, over music). A short clip says
# less about a voice, so it is called "other" less easily.
LIMITS = ((0.0, 0.50, 0.22), (0.7, 0.50, 0.27), (1.0, 0.50, 0.30), (1.5, 0.50, 0.33))

# One recording can hold two people: the user, and a call or a video that talks
# right after. Judged as a whole it still sounded like the user, 48 times of 48.
# So each piece counts too: one that is clearly not the user makes it "unsure".
PIECE_CHECK_S = 2.0
PIECE_OTHER = 0.35

# "Yes" is half a second: too little to know a voice by a profile of long
# sentences. Beside an earlier yes that was surely the user's it is enough.
# On 10 computer voices: the user's own 95% (before 60%), another's 0 of 360.
ANSWER_SAME = 0.55
ANSWER_S = 2.0  # longer answers are judged by the profile alone
ANSWERS_KEPT = 6

# Music taken out of the microphone, or a cold, changes the voice a little: the
# user was asked "Was that you?" each time. A recording they said yes to is kept
# as one more piece of the profile for requests. Never for a yes to a question.
CONFIRMED_KEPT = 6
CONFIRMED_FROM = 0.40


class MyVoiceError(RuntimeError):
    """Cannot check or learn a voice. The message is for the user."""


NO_MODEL = "The voice model is not downloaded. Download it in Settings > Voice."
NO_PROFILE = "Freefall does not know your voice yet. Record it in Settings > Voice."
OLD_PROFILE = "Your voice profile was made with another model. Record it again in Settings > Voice."


def path() -> Path:
    named = os.environ.get("FREEFALL_MY_VOICE")
    if named:
        return Path(named).expanduser()
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/Freefall/my-voice.json"
    return Path.home() / ".freefall/my-voice.json"


def model_problem() -> str | None:
    if not local_speech.python_supported():
        return local_speech.UNSUPPORTED
    if not local_speech.runtime_available():
        return local_speech.NO_RUNTIME
    return None if local_speech.installed(MODEL) else NO_MODEL


def state() -> dict:
    """What Settings shows. Never holds the profile itself."""
    problem = model_problem()
    profile = path().is_file()
    if problem is None:
        try:
            _profile()
        except MyVoiceError as exc:
            problem = str(exc)
    return {"model": local_speech.installed(MODEL), "profile": profile, **({"problem": problem} if problem else {})}


def _digest() -> str:
    return next(iter(local_speech.model(MODEL).files.values()))[2]


def _profile(part="voice"):
    """The pieces of the user's voice, one unit row each. `part`: "answers" for
    the short answers that were surely the user's."""
    import numpy as np

    try:
        saved = json.loads(path().read_text(encoding="utf-8"))
        if saved["version"] != VERSION or saved["model"] != _digest():
            raise MyVoiceError(OLD_PROFILE)
        rows = np.frombuffer(base64.b64decode(saved[part], validate=True), "<f4").reshape(-1, saved["size"])
        if not len(rows) or not np.isfinite(rows).all():
            raise ValueError
        return rows
    except FileNotFoundError:
        raise MyVoiceError(NO_PROFILE) from None
    except (OSError, ValueError, KeyError, TypeError):
        raise MyVoiceError("Your voice profile cannot be read. Record it again in Settings > Voice.") from None


def forget() -> None:
    try:
        with _lock:  # not while something heard is being added to it
            path().unlink(missing_ok=True)
    except OSError as exc:
        raise MyVoiceError(f"Cannot delete your voice profile: {exc.strerror or exc}") from exc


def speech(pcm: bytes, rate: int):
    """The spoken parts as 16 kHz float samples, without the quiet around them."""
    frames, keep = _spoken(pcm, rate)
    return frames[keep].reshape(-1)


def _spoken(pcm: bytes, rate: int):
    """All of it in frames of 16 kHz samples, and which of them are speech."""
    import numpy as np

    wave = np.frombuffer(pcm[: len(pcm) // 2 * 2], np.int16).astype(np.float32) / 32768
    if rate != RATE and len(wave):
        at = np.arange(int(len(wave) * RATE / rate)) * rate / RATE
        wave = np.interp(at, np.arange(len(wave)), wave).astype(np.float32)
    count = len(wave) // FRAME
    if not count:
        return wave[:0].reshape(0, FRAME), np.zeros(0, bool)
    frames = wave[: count * FRAME].reshape(count, FRAME)
    level = 20 * np.log10(np.sqrt((frames**2).mean(axis=1)) + 1e-9)
    loud = level > max(SILENCE_DBFS, float(np.percentile(level, 95)) - DROP_DB)
    keep, last = loud.copy(), None
    for i in np.flatnonzero(loud):
        if last is not None and i - last <= GAP:
            keep[last:i] = True
        last = i
    return frames, keep


class Embedder:
    """The voice model: samples in, one unit vector out."""

    def __init__(self):
        import numpy as np
        import onnxruntime as ort
        from onnx_asr.preprocessors.numpy_preprocessor import KaldiPreprocessorNumpy

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        opts.log_severity_level = 3
        name = next(iter(local_speech.model(MODEL).files))
        self.np = np
        self.features = KaldiPreprocessorNumpy("wespeaker")
        self.net = ort.InferenceSession(
            str(local_speech.model_dir(MODEL) / name), opts, providers=["CPUExecutionProvider"]
        )

    def __call__(self, wave):
        np = self.np
        feats, _ = self.features(wave[None].astype(np.float32), np.array([len(wave)], np.int64))
        feats = (feats - feats.mean(axis=1, keepdims=True)).astype(np.float32)
        out = self.net.run(None, {self.net.get_inputs()[0].name: feats})[0][0]
        return out / max(float(np.linalg.norm(out)), 1e-9)


_embedder = None
_lock = threading.Lock()  # one load, and one recording at a time


def _embed(wave):
    global _embedder
    if _embedder is None:
        if why := model_problem():
            raise MyVoiceError(why)
        try:
            _embedder = Embedder()
        except Exception as exc:
            raise MyVoiceError("The voice model cannot start. Download it again in Settings > Voice.") from exc
    return _embedder(wave)


def unload() -> None:
    global _embedder
    with _lock:
        _embedder = None


def _kept(part):
    try:
        return _profile(part)
    except MyVoiceError:
        return None  # none yet


def _score(rows, vector) -> float:
    """Closeness to the whole profile, or to its nearest pieces (soft speech
    sits apart from normal speech), whichever fits better."""
    import numpy as np

    middle = rows.mean(axis=0)
    middle = middle / max(float(np.linalg.norm(middle)), 1e-9)
    near = np.sort(rows @ vector)[-3:]
    return float(max(middle @ vector, near.mean()))


def verdict(value: float, seconds: float) -> str:
    if seconds < SHORT_S:
        return "unsure"
    me, other = next((m, o) for at, m, o in reversed(LIMITS) if seconds >= at)
    return "me" if value >= me else "other" if value < other else "unsure"


def check(pcm: bytes, rate: int) -> str:
    return measure(pcm, rate)[0]


def measure(pcm: bytes, rate: int, *, confirmed: bool = True) -> tuple[str, str]:
    """The verdict, and how close and how long it was, for the log. These
    numbers say nothing about the voice itself or what was said.
    `confirmed`: also beside what the user said yes to, "Was that you?". That
    settles a doubt; a voice the profile knows as another one stays another."""
    rows, more = _profile(), _kept("confirmed") if confirmed else None
    wave = speech(pcm, rate)
    seconds = len(wave) / RATE
    if len(wave) < FRAME * 4:
        return "unsure", f"{seconds:.1f} s of speech"
    size = int(PIECE_CHECK_S * RATE)
    with _lock:
        one = _embed(wave)
        value = _score(rows, one)
        whose, lowest = verdict(value, seconds), value
        near = -1.0 if more is None or whose != "unsure" or seconds < SHORT_S else float((more @ one).max())
        if near >= ANSWER_SAME:
            whose = "me"
        if whose == "me" and len(wave) >= size * 3 // 2:
            starts = [*range(0, len(wave) - size, size // 2), len(wave) - size]
            lowest = min(_score(rows, _embed(wave[i : i + size])) for i in starts)
            if lowest < PIECE_OTHER:
                whose = "unsure"
    also = f", lowest part {lowest:.2f}" if lowest < value else ""
    also += f", beside your confirmed ones {near:.2f}" if near > -1 else ""
    return whose, f"match {value:.2f}{also}, {seconds:.1f} s of speech"


def measure_yes(pcm: bytes, rate: int) -> tuple[str, str]:
    """`measure` for a yes to a question. One that the profile itself knows as
    the user's is kept (its vector, no sound) to know the next, shorter one."""
    import numpy as np

    whose, how = measure(pcm, rate, confirmed=False)
    wave = speech(pcm, rate)
    if whose == "other" or not RATE * SHORT_S <= len(wave) <= RATE * ANSWER_S:
        return whose, how
    known = _kept("answers")
    try:
        with _lock:
            one = np.asarray(_embed(wave), "<f4")
    except MyVoiceError:
        return whose, how  # the profile's word stands
    if whose == "me":
        kept = one[None] if known is None else np.concatenate([known, one[None]])[-ANSWERS_KEPT:]
        try:
            with _lock:
                _save(_profile(), answers=kept, confirmed=_kept("confirmed"))
        except MyVoiceError:
            pass  # only the next short yes is harder
        return whose, how
    near = -1.0 if known is None else float((known @ one).max())
    return "me" if near >= ANSWER_SAME else whose, f"{how}, beside earlier answers {near:.2f}"


def remember(pcm: bytes, rate: int) -> bool:
    """The user said yes, that was them: know this sound next time. Not when a
    part of it was someone else, or a song would be taken for the user."""
    import numpy as np

    wave = speech(pcm, rate)
    size = int(PIECE_CHECK_S * RATE)
    if len(wave) < RATE:
        return False
    with _lock:
        rows = _profile()  # as it is now: forgotten or recorded again counts
        one = np.asarray(_embed(wave), "<f4")
        starts = [*range(0, len(wave) - size, size // 2), len(wave) - size] if len(wave) >= size * 3 // 2 else []
        lowest = min([_score(rows, _embed(wave[i : i + size])) for i in starts], default=1.0)
        if _score(rows, one) < CONFIRMED_FROM or lowest < PIECE_OTHER:
            return False
        known = _kept("confirmed")
        kept = one[None] if known is None else np.concatenate([known, one[None]])[-CONFIRMED_KEPT:]
        _save(rows, answers=_kept("answers"), confirmed=kept)
    return True


def without_others(pcm: bytes, rate: int) -> bytes | None:
    """A recording that is the user's as a whole but not in every part: the
    same with those parts silent, or None when that is not the case. A part
    can be another person, or a noise in the room; who hears no other words
    without it knows that it was a noise."""
    import numpy as np

    rows = _profile()
    frames, keep = _spoken(pcm, rate)
    wave = frames[keep].reshape(-1)
    size = int(PIECE_CHECK_S * RATE)
    if len(wave) < size * 3 // 2:
        return None
    with _lock:
        if verdict(_score(rows, _embed(wave)), len(wave) / RATE) != "me":
            return None
        starts = [*range(0, len(wave) - size, size // 2), len(wave) - size]
        mine = [_score(rows, _embed(wave[i : i + size])) >= PIECE_OTHER for i in starts]
    other = np.zeros(len(wave), bool)
    for good in (False, True):  # what a good part covers stays
        for i, ok in zip(starts, mine):
            if ok is good:
                other[i : i + size] = not good
    if not other.any() or other.all():
        return None
    wave = np.where(other, 0, wave)
    frames = frames.copy()
    frames[keep] = wave.reshape(-1, FRAME)
    out = frames.reshape(-1)
    at = np.arange(int(len(out) * rate / RATE)) * RATE / rate
    return (np.clip(np.interp(at, np.arange(len(out)), out), -1, 1) * 32767).astype("<i2").tobytes()


def learn(pcm: bytes, rate: int) -> None:
    """Replace the profile. The old one stays if this recording is not usable."""
    import numpy as np

    wave = speech(pcm, rate)
    if len(wave) < LEARN_S * RATE:
        raise MyVoiceError(f"Only {len(wave) / RATE:.0f} s of speech was heard. Please read for the whole minute.")
    size = int(PIECE_S * RATE)
    with _lock:
        rows = np.stack([_embed(wave[i : i + size]) for i in range(0, len(wave) - size + 1, size)]).astype("<f4")
    # Each piece against the others: music or a second person stands out.
    near = rows @ rows.T
    np.fill_diagonal(near, np.nan)
    same = np.nanmedian(near, axis=1) >= SAME
    if same.mean() < 0.7:
        raise MyVoiceError("I heard more than one voice, or music. Please try again in a quiet room.")
    with _lock:
        _save(rows[same])


def _save(rows, **parts) -> None:
    saved = {
        "version": VERSION,
        "model": _digest(),
        "size": int(rows.shape[1]),
        "voice": base64.b64encode(rows.tobytes()).decode(),
        **{k: base64.b64encode(v.astype("<f4").tobytes()).decode() for k, v in parts.items() if v is not None},
    }
    target = path()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, part = tempfile.mkstemp(prefix=".my-voice.", dir=target.parent)  # readable by this user only
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(saved, f)
            os.replace(part, target)
        finally:
            Path(part).unlink(missing_ok=True)
    except OSError as exc:
        raise MyVoiceError(f"Cannot save your voice profile: {exc.strerror or exc}") from exc
