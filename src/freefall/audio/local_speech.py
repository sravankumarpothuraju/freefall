"""Speech-to-text on this computer: a small catalog of open models, run by
ONNX Runtime on the CPU through onnx-asr.

Specs: `parakeet:v3`, `canary:180m-flash`, `whisper:small`, `whisper:turbo`.
A model is fetched once with `freefall speech-model install <spec>`, pinned to
one revision and checked against the hashes below. After that nothing leaves
the machine to transcribe.

Needs the `local-stt` extra (onnx-asr, onnxruntime, numpy). Freefall.dmg's
brain ships with it (hashed in scripts/brain-lock.txt) and install.sh adds it
on Python 3.12 or 3.13. Nothing installs Python packages at runtime: only
the model files are downloaded, each checked against its SHA-256.
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib.metadata
import os
import re
import shutil
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from pathlib import Path
from typing import Callable, Iterable

import httpx

from .utterance import clean_transcript

RATE = 16_000
THREADS = 4  # more is slower for Parakeet on the machines measured
CHUNK = 1 << 20


UNSUPPORTED = (
    "On-device speech needs Python 3.12 or 3.13; Freefall runs on "
    f"{sys.version_info[0]}.{sys.version_info[1]} here. Install Python 3.13, delete the .venv folder in the Freefall folder, then run: make app"
)


NO_RUNTIME = (
    "On-device speech is not part of this brain (the local-stt extra). Freefall.dmg includes it; "
    "for a source install with Python 3.12 or 3.13, run in the Freefall folder: make app"
)


class LocalSpeechError(RuntimeError):
    """The local model cannot run. The message is for the user.

    `detail`: the whole reason, for brain.log, when the message is the short
    line push to talk shows (the app's overlay fits 40 characters)."""

    def __init__(self, message: str, detail: str | None = None):
        super().__init__(message)
        self.detail = detail or message


@dataclass(frozen=True)
class LocalModel:
    folder: str
    repo: str
    revision: str
    files: dict[str, tuple[str, int, str]]  # saved name: (name in the repo, bytes, sha256)
    kind: str  # onnx-asr's model type
    variant: str  # the file name suffix onnx-asr looks for
    languages: tuple[str, ...] = ()  # must be told the language, one of these; () detects it
    # Older revisions that also serve some of these exact files, tried in order
    # when `revision` answers 404 or other bytes: upstream repos rewrite their
    # history, and the hashes, not the revision, decide what is installed.
    older: tuple[str, ...] = ()


MODELS = {
    # 0.3.0 pinned 36f28a2, which upstream removed on 17 Dec 2026. 676e7df
    # serves the same four files byte for byte.
    "parakeet:v3": LocalModel(
        "parakeet-tdt-0.6b-v3-int8",
        "istupakov/parakeet-tdt-0.6b-v3-onnx",
        "676e7dfc730a954fba4463b3c03611ab513fa273",
        {
            "config.json": ("config.json", 131, "7bca5613d27a6afbd685bc7fed04a216e75370c5e62db1d14dbd97bbdc8b29cd"),
            "vocab.txt": ("vocab.txt", 93939, "d58544679ea4bc6ac563d1f545eb7d474bd6cfa467f0a6e2c1dc1c7d37e3c35d"),
            "decoder_joint-model.int8.onnx": (
                "decoder_joint-model.int8.onnx",
                18202004,
                "eea7483ee3d1a30375daedc8ed83e3960c91b098812127a0d99d1c8977667a70",
            ),
            "encoder-model.int8.onnx": (
                "encoder-model.int8.onnx",
                652183999,
                "6139d2fa7e1b086097b277c7149725edbab89cc7c7ae64b23c741be4055aff09",
            ),
        },
        "nemo-conformer-tdt",
        "int8",
        older=(
            "52f237ef8ceb35228717b31a9f689eec2b5d704b",  # config.json and vocab.txt
            "30888a17aa193ffcca9f8c9348bc03cee370bcc5",  # vocab.txt and both weights
        ),
    ),
    # The int8 encoder invents text on CPUs without VNNI (Intel Macs), so this
    # pairs the full-precision encoder with the int8 decoder. 0.3.0 pinned
    # a9b578f, which upstream removed; no revision left serves its weights, so
    # these are a5a8427's re-exported weights (checked by transcribing).
    "canary:180m-flash": LocalModel(
        "canary-180m-flash-mix",
        "istupakov/canary-180m-flash-onnx",
        "a5a8427ca53ed2a2f3e7ef61b7bb5fe9c77b50cb",
        {
            "config.json": ("config.json", 193, "9aaa81c1b2c812b338e9ad4fbe008ce5e8f0dea54adcf7730b5409af0e494734"),
            "vocab.txt": ("vocab.txt", 53555, "2dae6fc7815f9640645e0c765522b278ee0cef49b482d91f6913e334628d3e77"),
            "decoder-model.mix.onnx": (
                "decoder-model.int8.onnx",
                85230868,
                "ee46ef52e0c998483814808e6fac5e7bb004e1356aadd478b237fb15798fc5bd",
            ),
            "encoder-model.mix.onnx": (
                "encoder-model.onnx",
                497185209,
                "26bb3b5d51019dc52ab2896204e39544b1df38612c36a9f653db44380fa37bff",
            ),
        },
        "nemo-conformer-aed",
        "mix",
        ("en", "de", "es", "fr"),
    ),
    "whisper:small": LocalModel(
        "whisper-small-quantized",
        "onnx-community/whisper-small",
        "36050c46d777d46dc4b5f43f6d90574fc38f8732",
        {
            "config.json": ("config.json", 2227, "457854d452f17661e197d74aee12b8e74fb75ba30ebfaa7426d0d61ea1e08a18"),
            "vocab.json": ("vocab.json", 1036584, "50d6a919f0a0601d56a04eb583c780d18553aa388254ba3158eb6a00f13e2c1a"),
            "added_tokens.json": (
                "added_tokens.json",
                34604,
                "9715fd2243b6f06a5858b5e32950d2853f73dd5bc201aafcf76f5082a2d8acd1",
            ),
            "encoder_model_quantized.onnx": (
                "onnx/encoder_model_quantized.onnx",
                92326160,
                "a43a83f3c5361cd591cfa7c36f14b43cf7cb22f47a415cc14a8d557be800fa92",
            ),
            "decoder_model_merged_quantized.onnx": (
                "onnx/decoder_model_merged_quantized.onnx",
                156750845,
                "ec07c3cbb64172c39791e26ee870a65ac22b458c36722bfe2776b3dbf741e0c9",
            ),
        },
        "whisper",
        "quantized",
    ),
    "whisper:turbo": LocalModel(
        "whisper-large-v3-turbo-quantized",
        "onnx-community/whisper-large-v3-turbo",
        "360ebcde2559d60bb474678be3c1de9ef347d01a",
        {
            "config.json": ("config.json", 1332, "35cd83669f75bc2867f3b3a4461850392d5e308cd6ea951c3700539883c28df1"),
            "vocab.json": ("vocab.json", 1036558, "e2aa043ef015641d363d8288e7c241c85e36a5c761fb303598e0710233344387"),
            "added_tokens.json": (
                "added_tokens.json",
                34648,
                "3c51f66c4c21f9e126970078f11ae77a78c74aee8df606ee9daba86e467108e0",
            ),
            "encoder_model_quantized.onnx": (
                "onnx/encoder_model_quantized.onnx",
                644822195,
                "d2f853dc3254fdc0079f55dd4433ea716ac98ec5574d3b475f288f2a77cebba9",
            ),
            "decoder_model_merged_quantized.onnx": (
                "onnx/decoder_model_merged_quantized.onnx",
                439936716,
                "61481bd3be3a445d5a4b9070e8f8b2c6cc4fbbbbdc9f0e7ed048a132b8b84e0d",
            ),
        },
        "whisper",
        "quantized",
    ),
}
DEFAULT = "parakeet:v3"

# Not speech-to-text: tells voices apart for "Only my voice" (audio/my_voice.py).
# WeSpeaker ResNet34, trained on VoxCeleb (CC BY 4.0); the repo is Apache-2.0.
OTHERS = {
    "my-voice": LocalModel(
        "wespeaker-voxceleb-resnet34",
        "Wespeaker/wespeaker-voxceleb-resnet34",
        "ff1ac5bca8ef11e90662b879aa923979e0bd277b",
        {
            "voxceleb_resnet34.onnx": (
                "voxceleb_resnet34.onnx",
                26534127,
                "9fea6516d7ad6bf0a76c7689f5a49b65d330fad6dde96c91bb4435ffbfe056a1",
            ),
        },
        "wespeaker",
        "",
    ),
}


def model(spec: str) -> LocalModel:
    return MODELS.get(spec) or OTHERS[spec]


def is_local(spec: str) -> bool:
    return spec in MODELS


def models_root() -> Path:
    root = os.environ.get("FREEFALL_MODELS_DIR")
    if root:
        return Path(root).expanduser()
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/Freefall/models"
    return Path.home() / ".freefall/models"


def model_dir(spec: str) -> Path:
    return models_root() / model(spec).folder


def other_copies() -> list[Path]:
    """Model folders of another app that may hold the same files (Handy)."""
    return [Path.home() / "Library/Application Support/com.pais.handy/models"] if sys.platform == "darwin" else []


def python_supported() -> bool:
    """The versions the extra's pins have wheels for (pyproject.toml)."""
    return (3, 12) <= sys.version_info[:2] < (3, 14)


def runtime_available() -> bool:
    """Whether the `local-stt` extra is installed. pip and uv write INSTALLER
    after a package's files, so an interrupted install does not count."""
    try:
        return all(
            importlib.metadata.distribution(d).read_text("INSTALLER") for d in ("onnx-asr", "onnxruntime", "numpy")
        )
    except importlib.metadata.PackageNotFoundError:
        return False


def problem(spec: str) -> str | None:
    """Why this model cannot run now and what to do about it, or None."""
    fix = f"Download it in Settings > Voice, or run: freefall speech-model install {spec}"
    if not python_supported():
        return UNSUPPORTED
    if not runtime_available():
        return NO_RUNTIME
    if not installed(spec):
        return f"The speech model {spec} is not downloaded. {fix}"
    return None


def downloaded(exclude: str = "") -> str | None:
    """A speech model on this computer that can run now, other than `exclude`:
    push to talk's fallback when the configured speech-to-text cannot work."""
    for spec in MODELS:
        if spec != exclude and problem(spec) is None:
            return spec
    return None


def installed(spec: str) -> bool:
    """Sizes only: the hashes were checked when the files were written."""
    folder = model_dir(spec)
    return all(
        (folder / n).is_file() and (folder / n).stat().st_size == size for n, (_, size, _) in model(spec).files.items()
    )


def install(
    spec: str,
    progress: Callable[[float], None] = lambda _: None,
    *,
    copies: Iterable[Path] | None = None,
    http: httpx.Client | None = None,
) -> Path:
    """Copy or download the model. A file appears under its name only after
    its hash matched, so a stopped download never looks installed."""
    chosen = model(spec)
    folder = model_dir(spec)
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise LocalSpeechError(f"Cannot create the speech model folder: {exc.strerror or exc}") from exc
    total = sum(size for _, size, _ in chosen.files.values())
    done = 0
    client = http or httpx.Client(follow_redirects=True, timeout=httpx.Timeout(30.0))
    try:
        for name, (remote, size, sha) in chosen.files.items():
            target = folder / name

            # The helper runs within this iteration with these file values.
            def save(chunks: Iterable[bytes], target=target, size=size, sha=sha, done=done) -> bool:
                digest, got = hashlib.sha256(), 0
                fd, temp_path = tempfile.mkstemp(prefix=f"{target.name}.", suffix=".part", dir=folder)
                part = Path(temp_path)
                try:
                    with os.fdopen(fd, "wb") as f:
                        for chunk in chunks:
                            got += len(chunk)
                            if got > size:
                                return False
                            f.write(chunk)
                            digest.update(chunk)
                            progress(min(1.0, (done + got) / total))
                    if digest.hexdigest() != sha:
                        return False
                    part.replace(target)
                    return True
                finally:
                    part.unlink(missing_ok=True)

            def read(path: Path) -> Iterable[bytes]:
                with path.open("rb") as f:
                    while chunk := f.read(CHUNK):
                        yield chunk

            sources = [target, *(d / chosen.folder / remote for d in (other_copies() if copies is None else copies))]
            gone = 0
            revisions = (chosen.revision, *chosen.older)
            try:
                ok = any(p.is_file() and p.stat().st_size == size and save(read(p)) for p in sources)
                for revision in () if ok else revisions:
                    with client.stream(
                        "GET", f"https://huggingface.co/{chosen.repo}/resolve/{revision}/{remote}"
                    ) as resp:
                        if resp.status_code == 404:
                            gone += 1
                            continue
                        resp.raise_for_status()
                        if ok := save(resp.iter_bytes(CHUNK)):
                            break
            except httpx.HTTPError as exc:
                raise LocalSpeechError(
                    f"Download failed ({type(exc).__name__}). Check your connection and try again."
                ) from exc
            if not ok and gone == len(revisions):
                raise LocalSpeechError(
                    f"The file {name} of {spec} is no longer where this version of Freefall downloads it from "
                    "(the model's publisher moved it). Update Freefall, or pick another speech model."
                )
            if not ok:
                raise LocalSpeechError(f"The downloaded file {name} is not the expected one. Try again.")
            done += size
    except OSError as exc:
        raise LocalSpeechError(f"Cannot save the speech model: {exc.strerror or exc}") from exc
    finally:
        if http is None:
            client.close()
    return folder


def remove(spec: str) -> None:
    folder = model_dir(spec)
    try:
        shutil.rmtree(folder)
    except OSError as exc:
        if isinstance(exc, FileNotFoundError) and not folder.exists():
            return
        raise LocalSpeechError(f"Cannot remove the speech model: {exc.strerror or exc}") from exc


def language(supported: tuple[str, ...]) -> str:
    """The user's first preferred language the model knows, else its first."""
    wanted = [os.environ.get("FREEFALL_SPEECH_LANGUAGE", "")]
    if sys.platform == "darwin":
        try:
            from Foundation import NSLocale

            wanted += list(NSLocale.preferredLanguages())
        except ImportError:
            pass
    wanted.append(os.environ.get("LANG", ""))
    for tag in wanted:
        code = tag.replace("_", "-").split("-")[0].lower()
        if code in supported:
            return code
    return supported[0]


def token_limit(seconds: float) -> int:
    """The most tokens a recording this long can need. Whisper never ends its
    answer on audio without words: it wrote its full 448 tokens, 6 s for a 2 s
    clip, and the real request waited behind it. 20 a second is well above fast
    speech, also in scripts that take several tokens per letter."""
    return min(448, 24 + int(seconds * 20))


def limit_decoding(asr, seconds, last=None) -> None:
    """Caps onnx-asr's Whisper decoder at token_limit(seconds()). The library
    (pinned in pyproject.toml) has no option for it; without its `_decoding`
    nothing changes. `last` is told what the decoder heard and wrote, so
    second_look can read the same sound again."""
    inner = getattr(asr, "asr", asr)
    decode = getattr(inner, "_decoding", None)
    if decode is None:
        return

    def capped(features, tokens, max_length=448):
        out = decode(features, tokens, min(max_length, token_limit(seconds())))
        if last is not None and max_length == 448:  # not language detection
            last[:] = [decode, features, tokens, out]
        return out

    inner._decoding = capped


@dataclass(frozen=True)
class Hints:
    """Short commands Whisper may be listening to. It mishears one short word
    ("Fine." for "Find.") that it gets right when it knows what is usual."""

    words: str  # said to Whisper as the text before this recording
    settled: Callable[[str], bool]  # these words are already clear: no second look
    command: Callable[[str], bool]  # a command to run at once
    # The commands most like these words: how each is written, what it does,
    # and whether it may be taken on its sound alone.
    near: Callable[[str], list[tuple[str, object, bool]]] | None = None
    request: Callable[[str], str | None] = clean_transcript  # without a wake phrase
    # Ways to write the wake phrase, when `request` needs one: see wake_by_sound.
    wake: tuple[str, ...] = ()
    # Names on the screen, and who is told how the same sound reads with them in
    # mind: "Stop practice one." is "StockPracticeOne." beside such a class.
    names: str | Callable[[], str] = ""
    also: Callable[[str, str], None] | None = None
    # With the microphone open already, the phrase alone or before a few words:
    # its spellings, what follows it in a text, and who is told how the sound reads then.
    called: tuple[tuple[str, ...], Callable[[str], str | None], Callable[[str, str], None]] | None = None


HINT_WORDS = 8  # longer than this is a sentence, not a misheard command
# How much less likely (log) the command may sound than the first text. More
# words are better proof than one. An ordinary word heard clearly ("Fine.",
# "Bush.") needs the most: it sounds like Find or Push and was likely meant.
HINT_GAP, HINT_GAP_WORD, HINT_GAP_CLEAR = 10.5, 8.0, 3.0
_ASKS = re.compile(r"(?:why|what(?!\W?s)|how|when|where|who|which|did|do|does|is|are|was|should|would|will)\b", re.I)
_NOT = re.compile(r"\b(?:no|not|never|cannot|without|dont|doesnt|didnt|wont|cant|\w+n['\u2019]t)\b", re.I)


def _whisper_ids(inner, text: str) -> list[int]:
    """`text` as Whisper tokens: the longest known piece first."""
    to_piece = {byte: piece for piece, byte in inner._byte_decoder.items()}
    rest, ids = "".join(to_piece[b] for b in text.encode()), []
    while rest:
        n = next(n for n in range(len(rest), 0, -1) if rest[:n] in inner._tokens)
        ids.append(inner._tokens[rest[:n]])
        rest = rest[n:]
    return ids


def _likelihood(np, inner, features, start, written) -> float:
    """How well `written` fits the sound, without any hint."""
    ids = [int(t) for t in written]
    while len(ids) > 1 and ids[-1] == ids[-2] == inner._eos_token_id:
        ids.pop()
    logits, _ = inner._decode(np.array([[*start, *ids]], dtype=np.int64), inner._create_state(), features)
    scores = logits[0, len(start) - 1 : -1].astype(np.float64)
    scores -= scores.max(axis=-1, keepdims=True)
    scores -= np.log(np.exp(scores).sum(axis=-1, keepdims=True))
    return float(scores[np.arange(len(ids)), ids].sum())


# Text Whisper was sure of (a high score of its own) needs a closer match:
# "New chat." is not "New tab."
SOUND_GAP, SOUND_GAP_SURE, SOUND_SURE, SOUND_LEAD = 8.0, 5.0, -3.0, 3.0


# How much less likely (log) the wake phrase may sound than what Whisper wrote.
# Measured on Indian English, Telugu and Hindi voices, clean and in noise: the
# phrase itself stays within 6, other talk ("Every fall is dangerous.") starts at 10.
WAKE_GAP = 7.0
CALL_WORDS = 6


def wake_by_sound(np, inner, last, text: str, hints: Hints, limit: int) -> str:
    """`text`, or the same sound written with the wake phrase in front.
    Whisper does not know the name and writes "Here if we fall" or "If we
    call" for it, a new way for each voice. So the sound is weighed, not the
    spelling. Leaves `last` as if Whisper had written the answer itself."""
    if not text or not last or not hints.wake or hints.request(text) is not None:
        return text
    decode, features, tokens, out = last
    start = [int(t) for t in tokens[0]]
    fits = lambda ids: _likelihood(np, inner, features, start, ids)
    first = fits(out[0][len(start) :])
    fit, ids = max((fits(ids), ids) for ids in (_whisper_ids(inner, " " + w) for w in hints.wake))
    if first - fit > 2 * WAKE_GAP:  # far off: most talk ends here, before the slow part
        return text
    again = decode(features, np.array([[*start, *ids]], dtype=np.int64), min(448, len(start) + limit))
    if first - fits(again[0][len(start) :]) > WAKE_GAP:
        return text
    found = clean_transcript(inner._decode_tokens(again[0][len(start) :]).text)
    if looped(found) or hints.request(found) is None:
        return text
    last[3] = again
    return found


def drops(hints: Hints, text: str, found: str) -> bool:
    """`found` leaves out words of `text` ("Save us." is not "Save.") or turns
    a question about something into the command for it."""
    was, now = (re.findall(r"(?!(?:a|an|the|my)\b)\b[\w']+", (hints.request(t) or "").lower()) for t in (text, found))
    fewer = 2 * len(now) < len(was) or (len(now) < len(was) and set(now) <= set(was))
    return fewer or bool(was and _ASKS.match(was[0]) and was[:1] != now[:1])


def second_look(np, inner, last, text: str, hints: Hints, limit: int) -> str:
    """The command `text` was misheard from, or `text`: first what Whisper
    writes with the usual commands in mind, then the command that fits best."""
    found = with_hint(np, inner, last, text, hints, limit)
    return found if found != text or not hints.near else by_sound(np, inner, last, text, hints)


NAME_GAP = 10.0  # as HINT_GAP, and a little more for each word
NAME_TOKENS = 160  # Whisper takes 224 before the recording
NAME_WORDS = 12  # in a long sentence the reader has enough around the name
NAME_LIKE = 0.65  # how much the letters of a name and of what was heard must agree


def names_like(text: str, names: str) -> list[str]:
    """The names something in `text` may be a mishearing of, the most alike
    first: "stop practice" beside StockPracticeOne. Most requests have none,
    and then the sound is read once. A name that was heard needs nothing."""
    words = re.findall(r"[a-z0-9]+", _said(text).lower())
    heard = "".join(words)
    found = []
    for name in dict.fromkeys(n.strip() for n in names.split(",")):
        parts = re.findall(r"[a-z0-9]+", _said(name).lower())
        whole = "".join(parts)
        if len(whole) < 4 or whole in heard:
            continue
        best = 0.0
        for size in range(max(1, len(parts) - 1), len(parts) + 2):
            for at in range(len(words) - size + 1):
                match = SequenceMatcher(None, whole, "".join(words[at : at + size]), autojunk=False)
                if match.quick_ratio() > best:
                    best = max(best, match.ratio())
        if best >= NAME_LIKE:
            found.append((best, name))
    return [name for _, name in sorted(found, key=lambda x: -x[0])[:8]]


def in_place(text: str, name: str) -> str:
    """`text` with the name in the place of the words most like it. A name
    much longer or shorter than those was not said: `text` stays."""
    whole, words = "".join(re.findall(r"[a-z0-9]+", _said(name).lower())), text.split()
    n, best, at = len(_said(name).split()), 0.0, (0, 0)
    for size in range(max(1, n - 1), n + 2):
        for i in range(len(words) - size + 1):
            there = "".join(re.findall(r"[a-z0-9]+", "".join(words[i : i + size]).lower()))
            if abs(len(there) - len(whole)) > 0.3 * len(whole):
                continue
            like = SequenceMatcher(None, whole, there, autojunk=False).ratio()
            if like > best:
                best, at = like, (i, i + size)
    if best < NAME_LIKE:
        return text
    end = re.search(r"[.,?!]*$", words[at[1] - 1])[0]
    return " ".join([*words[: at[0]], name + end, *words[at[1] :]])


def _said(text: str) -> str:
    """A name in code as it is spoken: "StockPracticeOne" is "Stock practice one"."""
    return re.sub(r"(?<=[a-z0-9])[A-Z]", lambda m: " " + m[0].lower(), text)


def _word_set(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", _said(text).lower()))


def read_with_names(np, inner, last, text: str, hints: Hints, limit: int) -> None:
    """Never changes `text`: the reader of both, who sees the screen, judges."""
    if not text or not last or hints.also is None or not hints.names or len(text.split()) > NAME_WORDS:
        return
    on_screen = hints.names() if callable(hints.names) else hints.names
    like = names_like(text, on_screen)
    if not like:
        return
    decode, features, tokens, out = last
    start = [int(t) for t in tokens[0]]
    # The others show it what kind of words these are; the last ones count most.
    rest = [n for n in (n.strip() for n in on_screen.split(",")) if n and n not in like]
    names = _whisper_ids(inner, " " + ", ".join([*rest, *reversed(like)]) + ".")[-NAME_TOKENS:]
    ids = [inner._tokens["<|startofprev|>"], *names, *start]
    again = decode(features, np.array([ids], dtype=np.int64), min(448, len(ids) + limit))[0][len(ids) :]
    found = clean_transcript(inner._decode_tokens(again).text)
    fits = lambda ids: _likelihood(np, inner, features, start, ids)
    spoken = lambda t: fits([*_whisper_ids(inner, " " + _said(t)), inner._eos_token_id])
    new = lambda t: t and t != text and bool(_NOT.search(t)) == bool(_NOT.search(text)) and (_word_set(t) - _word_set(text)) & _word_set(on_screen)
    first = fits(out[0][len(start) :])
    if new(found) and not looped(found):
        if first - max(fits(again), spoken(found)) <= NAME_GAP + len(_said(found).split()):
            hints.also(text, found)
        return
    if _word_set(found) != _word_set(text):
        return
    # It read the same again, as "open to some" sounds like "open two sum":
    # then the names are weighed where they may have been said.
    tried = [(spoken(t), t) for t in (in_place(text, name) for name in like[:3]) if new(t)]
    if tried and first - max(tried)[0] <= NAME_GAP + len(text.split()):
        hints.also(text, max(tried)[1])


def by_sound(np, inner, last, text: str, hints: Hints) -> str:
    """Weigh the sound itself against the commands most like `text`. One
    counts when it fits almost as well as `text` does and clearly better than
    every command that does something else."""
    if not text or not last or len(text.split()) > HINT_WORDS or hints.settled(text) or _NOT.search(text):
        return text
    near = [(phrase, does, may and not drops(hints, text, phrase)) for phrase, does, may in hints.near(text)]
    if not any(may for _, _, may in near):
        return text
    _, features, tokens, out = last
    start = [int(t) for t in tokens[0]]
    fits = lambda ids: _likelihood(np, inner, features, start, ids)
    first = fits(out[0][len(start) :])
    ranked = sorted(((fits([*_whisper_ids(inner, " " + phrase), inner._eos_token_id]), phrase, does, may)
                     for phrase, does, may in near), key=lambda row: -row[0])
    best, phrase, does, may = ranked[0]
    rival = max((fit for fit, _, other, _ in ranked if other != does), default=-1e9)
    return phrase if may and first - best <= (SOUND_GAP_SURE if first > SOUND_SURE else SOUND_GAP) and best - rival >= SOUND_LEAD else text


def with_hint(np, inner, last, text: str, hints: Hints, limit: int) -> str:
    """`text`, or the command it was misheard from. The same sound is read
    again with the hint. That answer counts only when it is a command, fits
    the sound almost as well, and says "not" where the first one did.
    Anything else keeps the first text, so dictation and questions never change."""
    if not text or len(text.split()) > HINT_WORDS or not last or hints.settled(text):
        return text
    decode, features, tokens, out = last
    start = [int(t) for t in tokens[0]]
    ids = [inner._tokens["<|startofprev|>"], *_whisper_ids(inner, hints.words), *start]
    again = decode(features, np.array([ids], dtype=np.int64), min(448, len(ids) + limit))[0][len(ids) :]
    found = clean_transcript(inner._decode_tokens(again).text)
    if drops(hints, text, found):
        return text
    if found == text or bool(_NOT.search(found)) != bool(_NOT.search(clean_transcript(text))) or not hints.command(found):
        return text
    first = _likelihood(np, inner, features, start, out[0][len(start) :])
    gap = first - _likelihood(np, inner, features, start, again)
    return found if gap <= hint_gap(inner, clean_transcript(text), found) else text


def hint_gap(inner, text: str, found: str) -> float:
    if len(found.split()) > 1:
        return HINT_GAP
    word = "\u0120" + text.strip(" .,!?")  # Whisper's own spelling of a word it knows whole
    return HINT_GAP_CLEAR if word in inner._tokens else HINT_GAP_WORD


def whisper_languages(asr) -> tuple[str, ...]:
    """The languages a loaded Whisper can be told, from its own token list
    ("<|en|>"); () for another kind of model."""
    tokens = getattr(getattr(asr, "asr", asr), "_tokens", None) or {}
    return tuple(t[2:-2] for t in tokens if re.fullmatch(r"<\|[a-z]{2,3}\|>", t))


def looped(text: str) -> bool:
    """Whisper stuck on one syllable, not words: live, an English request came
    out as 50 times the same Hindi letters. One piece with a letter in it,
    10 or more times in a row, over at least half the text."""
    m = re.search(r"(?=\S*[^\W\d_])(\S{1,12}?\s?)\1{9,}", text)
    return m is not None and any(c.isalpha() for c in m[1]) and 2 * len(m[0]) >= len(text)


class Job:
    """One transcription that can be dropped while it runs. The model does one
    at a time, so a run nobody needs any more (the speaker went on) would keep
    the real request waiting behind it."""

    def __init__(self):
        self.dropped = False
        self.options = None  # of the model call running now

    def drop(self) -> None:
        self.dropped = True
        options = self.options
        if options is not None:
            options.terminate = True  # ONNX Runtime stops at its next step

    def call(self, make_options, run):
        self.options = make_options()
        try:
            if self.dropped:  # also when drop() came just before the options were set
                raise LocalSpeechError("This transcription was dropped.")
            return run(self.options)
        finally:
            self.options = None


class Droppable:
    """An ONNX session whose calls stop when the current job is dropped."""

    def __init__(self, session, make_options, job: Callable[[], Job | None]):
        self._session, self._make_options, self._job = session, make_options, job

    def __getattr__(self, name):
        return getattr(self._session, name)

    def run(self, names, feed, run_options=None):
        job = self._job()
        if job is None or run_options is not None:
            return self._session.run(names, feed, run_options)
        return job.call(self._make_options, lambda options: self._session.run(names, feed, options))

    def run_with_iobinding(self, binding, run_options=None):
        job = self._job()
        if job is None or run_options is not None:
            return self._session.run_with_iobinding(binding, run_options)
        return job.call(self._make_options, lambda options: self._session.run_with_iobinding(binding, options))


class Model:
    def __init__(self, spec: str):
        import numpy as np
        import onnx_asr
        import onnxruntime as ort

        m = MODELS[spec]
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = min(THREADS, os.cpu_count() or 1)
        opts.log_severity_level = 3
        self.np, self.spec = np, spec
        self.options = {"language": language(m.languages)} if m.languages else {}
        self.asr = onnx_asr.load_model(
            m.kind, str(model_dir(spec)), quantization=m.variant, sess_options=opts, providers=["CPUExecutionProvider"]
        )
        self.job: Job | None = None  # the transcription running now (_run holds the lock)
        inner = getattr(self.asr, "asr", self.asr)
        for name, value in list(getattr(inner, "__dict__", {}).items()):
            if hasattr(value, "run_with_iobinding"):  # an ONNX session
                setattr(inner, name, Droppable(value, ort.RunOptions, lambda: self.job))
        self.seconds = 0.0  # length of the recording being transcribed (_run holds the lock)
        self.last: list = []  # what second_look needs of this recording
        if spec.startswith("whisper:"):
            limit_decoding(self.asr, lambda: self.seconds, self.last)
        # Models that must be told the language, and Whisper, which can be.
        self.languages = m.languages or whisper_languages(self.asr)

    def transcribe(self, pcm: bytes, rate: int, language_hint: str = "", hints: Hints | None = None) -> str:
        self.last.clear()
        try:
            text = self._transcribe(pcm, rate, language_hint)
            if hints is None or not self.last:
                return text
            try:
                inner = getattr(self.asr, "asr", self.asr)
                text = wake_by_sound(self.np, inner, self.last, text, hints, token_limit(self.seconds))
                plain, woken = text, text
                if hints.called and len(text.split()) <= CALL_WORDS:
                    calling = replace(hints, wake=hints.called[0], request=hints.called[1])
                    woken = wake_by_sound(self.np, inner, [*self.last], text, calling, token_limit(self.seconds))
                text = second_look(self.np, inner, self.last, text, hints, token_limit(self.seconds))
                if woken != plain == text:
                    hints.called[2](text, woken)
                read_with_names(self.np, inner, self.last, text, hints, token_limit(self.seconds))
                return text
            except Exception:  # the first text is still good
                return text
        finally:
            self.last.clear()

    def _transcribe(self, pcm: bytes, rate: int, language_hint: str) -> str:
        np = self.np
        wave = np.frombuffer(pcm[: len(pcm) // 2 * 2], np.int16).astype(np.float32) / 32768
        if rate != RATE and len(wave):
            at = np.arange(int(len(wave) * RATE / rate)) * rate / RATE
            wave = np.interp(at, np.arange(len(wave)), wave).astype(np.float32)
        if len(wave) < RATE // 10:
            return ""
        self.seconds = len(wave) / RATE
        # The loaded model is shared. Override its default only for this utterance.
        options = {"language": language_hint} if language_hint in self.languages else self.options
        text = str(self.asr.recognize(wave, sample_rate=RATE, **options)).strip()
        if not looped(text):
            return text
        # Most likely the wrong language was detected: once more in the
        # user's own. Still stuck, or it was told the language: no words.
        if options or not self.languages:
            return ""
        text = str(self.asr.recognize(wave, sample_rate=RATE, language=language(self.languages))).strip()
        return "" if looped(text) else text


_model: Model | None = None
_lock = threading.Lock()  # one load, and one utterance at a time


def _run(
    spec: str, pcm: bytes | None, rate: int = RATE, language_hint: str = "", hints: Hints | None = None,
    job: Job | None = None,
) -> str:
    global _model
    with _lock:
        if _model is None or _model.spec != spec:
            if why := problem(spec):
                raise LocalSpeechError(why)
            _model = None  # free the other one first
            _model = Model(spec)
        if pcm is None or (job is not None and job.dropped):  # dropped while it waited for the lock
            return ""
        _model.job = job
        try:
            return _model.transcribe(pcm, rate, language_hint, hints)
        finally:
            _model.job = None


def preload(spec: str) -> None:
    """Load the model in the background, so the first request does not wait."""
    if problem(spec) is None:
        threading.Thread(target=_run, args=(spec, None), name="speech-model", daemon=True).start()


class LocalTranscription:
    def __init__(self, spec: str, language_hint: str = ""):
        self.name = spec
        self.language_hint = language_hint
        self.hints: Hints | None = None  # commands to listen for; only Whisper takes them
        self.last_ms = 0.0

    async def warm(self) -> None:
        """Load the model now (seconds), so the first request does not wait."""
        await asyncio.to_thread(_run, self.name, None)

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        t0 = time.perf_counter()
        job = Job()
        try:
            text = await asyncio.to_thread(_run, self.name, pcm, rate, self.language_hint, self.hints, job)
        except asyncio.CancelledError:
            job.drop()  # cancelling the await alone leaves the thread working
            raise
        self.last_ms = (time.perf_counter() - t0) * 1000
        return text
