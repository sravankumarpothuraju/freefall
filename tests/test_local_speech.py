"""On-device speech-to-text: catalog and install, offline."""

import ast
import asyncio
import dataclasses
import hashlib
import os
import re
import subprocess
import tomllib
from pathlib import Path

import httpx
import pytest

from freefall.audio import local_speech
from freefall.audio.stt import make_stt
from freefall.cli import main
from freefall.config import Config

SPEC = "whisper:small"


@pytest.fixture
def files(monkeypatch, tmp_path):
    data = {"a.onnx": b"a" * 5000, "vocab.txt": b"b" * 10}
    remote = {"a.onnx": "onnx/a.onnx", "vocab.txt": "vocab.txt"}
    files = {n: (remote[n], len(d), hashlib.sha256(d).hexdigest()) for n, d in data.items()}
    monkeypatch.setitem(
        local_speech.MODELS, SPEC, local_speech.LocalModel("tiny", "org/tiny", "abc123", files, "whisper", "int8")
    )
    monkeypatch.setattr(local_speech, "other_copies", lambda: [])
    monkeypatch.setenv("FREEFALL_MODELS_DIR", str(tmp_path / "models"))
    return data


def web(data, seen=None):
    def handler(request):
        name = request.url.path.rsplit("/", 1)[-1]
        if seen is not None:
            seen.append(str(request.url))
        return httpx.Response(200, content=data[name]) if name in data else httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_install_downloads_a_pinned_revision_and_reports_progress(files):
    seen, steps = [], []
    assert not local_speech.installed(SPEC)
    folder = local_speech.install(SPEC, steps.append, http=web(files, seen))
    assert local_speech.installed(SPEC) and (folder / "a.onnx").read_bytes() == files["a.onnx"]
    assert all(u.startswith("https://huggingface.co/org/tiny/resolve/abc123/") for u in seen)
    assert steps == sorted(steps) and steps[-1] == 1.0
    local_speech.remove(SPEC)
    assert not local_speech.installed(SPEC)


def test_overlapping_speech_installs_keep_each_download_intact(files):
    second_folder = None

    def progress(_):
        nonlocal second_folder
        if second_folder is None:
            # Pause the first write while the other installer completes.
            with web(files) as other_client:
                second_folder = local_speech.install(SPEC, http=other_client)

    with web(files) as client:
        folder = local_speech.install(SPEC, progress, http=client)

    assert folder == second_folder
    assert all((folder / name).read_bytes() == data for name, data in files.items())
    assert not list(folder.glob("*.part"))


def test_a_wrong_or_failed_download_never_looks_installed(files):
    with pytest.raises(local_speech.LocalSpeechError, match="not the expected"):
        local_speech.install(SPEC, http=web({**files, "a.onnx": b"x" * 5000}))
    with pytest.raises(local_speech.LocalSpeechError, match="no longer"):
        local_speech.install(SPEC, http=web({"a.onnx": files["a.onnx"]}))
    down = httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(503)))
    with pytest.raises(local_speech.LocalSpeechError, match="Download failed.*Check your connection"):
        local_speech.install(SPEC, http=down)
    assert not local_speech.installed(SPEC) and not list(local_speech.model_dir(SPEC).glob("*.part"))


def by_revision(served, seen):
    """Hugging Face by revision: served maps a revision to its files."""

    def handler(request):
        rev, name = request.url.path.split("/resolve/", 1)[1].split("/", 1)
        seen.append(rev)
        data = served.get(rev, {})
        key = name.rsplit("/", 1)[-1]
        return httpx.Response(200, content=data[key]) if key in data else httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(handler))


def with_older(monkeypatch, *older):
    model = local_speech.MODELS[SPEC]
    monkeypatch.setitem(local_speech.MODELS, SPEC, dataclasses.replace(model, older=older))


def test_a_revision_gone_upstream_falls_back_to_an_older_one_with_the_same_files(files, monkeypatch):
    # Upstream rewrote its history: the pinned revision answers 404, and an
    # older revision still serves the very same bytes (the hashes decide).
    with_older(monkeypatch, "old1", "old2")
    seen = []
    served = {"old1": {"vocab.txt": files["vocab.txt"], "a.onnx": b"x" * 5000}, "old2": files}
    local_speech.install(SPEC, http=by_revision(served, seen))
    assert local_speech.installed(SPEC)
    assert (local_speech.model_dir(SPEC) / "a.onnx").read_bytes() == files["a.onnx"]
    assert seen == ["abc123", "old1", "old2", "abc123", "old1"]


def test_files_gone_upstream_say_so_instead_of_blaming_the_connection(files, monkeypatch):
    with_older(monkeypatch, "old1")
    with pytest.raises(local_speech.LocalSpeechError) as err:
        local_speech.install(SPEC, http=by_revision({}, []))
    message = str(err.value)
    assert "no longer" in message and "another speech model" in message
    assert "connection" not in message
    assert not local_speech.installed(SPEC) and not list(local_speech.model_dir(SPEC).glob("*.part"))


def test_no_model_is_pinned_to_a_revision_upstream_removed():
    # 0.3.0's Parakeet and Canary pins answer 404 since upstream rewrote both
    # repos (public issues: Parakeet v3 and Canary downloads fail).
    gone = {"36f28a2de19134f6ff12d6fe9da639041b92ae7f", "a9b578f6113a23995e1e75224ead44db1582e74b"}
    for m in local_speech.MODELS.values():
        assert not gone & {m.revision, *m.older}


def test_install_reuses_a_verified_copy(files, tmp_path):
    other = tmp_path / "other"
    (other / "tiny/onnx").mkdir(parents=True)
    (other / "tiny/onnx/a.onnx").write_bytes(files["a.onnx"])
    (other / "tiny/vocab.txt").write_bytes(b"z" * 10)  # right size, wrong content
    seen = []
    local_speech.install(SPEC, copies=[other], http=web(files, seen))
    assert local_speech.installed(SPEC) and [u.rsplit("/", 1)[-1] for u in seen] == ["vocab.txt"]


def test_speech_model_command(files, monkeypatch, capsys):
    monkeypatch.setattr(local_speech, "python_supported", lambda: True)
    monkeypatch.setattr(local_speech, "runtime_available", lambda: True)
    assert main(["speech-model", "status"]) == 0
    out = capsys.readouterr().out
    assert f"{SPEC} missing\n" in out and "needs-runtime" not in out
    monkeypatch.setattr(local_speech, "installed", lambda spec: True)
    monkeypatch.setattr(local_speech, "runtime_available", lambda: False)
    assert main(["speech-model", "status"]) == 0
    out = capsys.readouterr().out  # a model without the extra cannot run, so it is offered again
    assert out.startswith("needs-runtime\n") and f"{SPEC} missing\n" in out
    monkeypatch.setattr(local_speech, "python_supported", lambda: False)
    assert main(["speech-model", "status"]) == 0 and capsys.readouterr().out == "unavailable\n"
    assert (
        main(["speech-model", "install", SPEC]) == 1
        and "error On-device speech needs Python 3.12" in capsys.readouterr().out
    )


@pytest.fixture
def no_extra(monkeypatch):
    """A brain without the local-stt extra. Any attempt to install Python
    packages at runtime fails the test: the extra ships with the brain."""
    monkeypatch.setattr(local_speech, "python_supported", lambda: True)
    monkeypatch.setattr(local_speech, "runtime_available", lambda: False)
    for module, name in (
        (subprocess, "run"),
        (subprocess, "Popen"),
        (subprocess, "call"),
        (subprocess, "check_call"),
        (subprocess, "check_output"),
        (os, "system"),
        (asyncio, "create_subprocess_exec"),
        (asyncio, "create_subprocess_shell"),
    ):
        monkeypatch.setattr(module, name, lambda *a, _n=name, **k: pytest.fail(f"{_n} ran {a[:1]!r} at runtime"))


def test_without_the_extra_install_says_so_and_installs_nothing(files, no_extra, monkeypatch, capsys):
    monkeypatch.setattr(local_speech, "install", lambda *a: pytest.fail("downloaded a model that cannot run"))
    assert main(["speech-model", "install", SPEC]) == 1
    out = capsys.readouterr().out
    assert out.startswith("error On-device speech is not part of this brain") and "make app" in out


def test_nothing_installs_python_packages_at_runtime():
    for name in ("install_runtime", "runtime_pins", "_installer"):
        assert not hasattr(local_speech, name), name


# An installer in an argv list ("pip", "-m", "ensurepip", "uv") or a shell
# command line that starts with one. Hints such as "... needs pip install ..."
# in an error message are words in a sentence and do not match.
INSTALLER_ARG = {"pip", "pip3", "uv", "ensurepip", "get-pip.py"}
INSTALLER_SHELL = re.compile(r"^\s*(\S*/)?(pip3?|uv|python3?\s+-m\s+(pip|ensurepip))(\s|$)")


def installer_uses(source: str) -> list[str]:
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import | ast.ImportFrom):
            names = [a.name for a in node.names] + [getattr(node, "module", None) or ""]
            found += [f"import {n}" for n in names if n.split(".")[0] in {"pip", "ensurepip"}]
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if node.value in INSTALLER_ARG or INSTALLER_SHELL.match(node.value):
                found.append(repr(node.value))
    return found


def test_the_guard_catches_an_installer_in_code_and_skips_hints():
    assert installer_uses('subprocess.run([sys.executable, "-m", "pip", "install", "x"])') == ["'pip'"]
    assert installer_uses('os.system("uv pip install x")') == ["'uv pip install x'"]
    assert installer_uses("import ensurepip") == ["import ensurepip"]
    assert installer_uses('raise RuntimeError("needs the extra: pip install x")') == []


def test_no_brain_code_runs_an_installer():
    # The brain ships its extras; no code path may install packages at
    # runtime, whatever it would call (subprocess, os.system, asyncio).
    src = Path(__file__).parents[1] / "src"
    hits = [
        f"{p.relative_to(src)}: {u}"
        for p in sorted(src.rglob("*.py"))
        for u in installer_uses(p.read_text(encoding="utf-8"))
    ]
    assert hits == []


def test_a_missing_extra_is_explained(files, no_extra, capsys):
    with pytest.raises(local_speech.LocalSpeechError, match="not part of this brain .the local-stt extra."):
        local_speech._run(SPEC, b"")
    assert main(["run", "--voice-file", "x.wav", "--stt", SPEC, "--provider", "fake:demo"]) == 2


def test_the_extra_stays_out_of_the_default_install():
    project = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    extra = {p.split("==")[0] for p in project["optional-dependencies"]["local-stt"]}
    assert {"onnx-asr", "onnxruntime", "numpy"} <= extra
    assert not extra & {p.split("==")[0] for p in project["dependencies"]}


def test_local_speech_needs_no_key():
    from freefall.cli import serve_notes

    cfg = Config(provider="fake:demo", decider="local", stt="parakeet:v3")
    assert serve_notes(cfg) == [] and cfg.stt == "parakeet:v3"


def test_the_catalog_is_pinned_and_each_spec_makes_a_recognizer():
    for spec, m in local_speech.MODELS.items():
        assert all(len(r) == 40 for r in (m.revision, *m.older))
        assert all(len(sha) == 64 and size > 0 for _, size, sha in m.files.values())
        assert make_stt(spec, Config()).name == spec
    assert len({m.folder for m in local_speech.MODELS.values()}) == len(local_speech.MODELS)


def test_language_follows_the_user(monkeypatch):
    monkeypatch.setenv("FREEFALL_SPEECH_LANGUAGE", "fr-FR")
    assert local_speech.language(("en", "de", "es", "fr")) == "fr"


def test_whisper_decoding_is_capped_by_the_length_of_the_recording():
    from types import SimpleNamespace

    asked = []
    inner = SimpleNamespace(_decoding=lambda features, tokens, max_length=448: asked.append(max_length))
    now = [2.0]
    local_speech.limit_decoding(SimpleNamespace(asr=inner), lambda: now[0])
    inner._decoding(None, None)
    inner._decoding(None, None, 3)  # language detection keeps its own, smaller limit
    now[0] = 60.0
    inner._decoding(None, None)
    assert asked == [64, 3, 448]
    local_speech.limit_decoding(SimpleNamespace(), lambda: 1.0)  # another model kind: left alone


LOOP = "\u0905\u092a\u0928\u094d" + "\u091f\u094d" * 52  # live: an English request


def test_a_stuck_syllable_is_not_words():
    for text in (LOOP, "the " * 12, "ha" * 30):
        assert local_speech.looped(text), text
    for text in (
        "",
        "Open Calculator and type 100x96=",
        "type 1000000000000",
        "no no no no, open Notes",
        "scroll down, scroll down, scroll down",
        "write hahahahahahahahahahaha in the note called jokes for my sister",
    ):
        assert not local_speech.looped(text), text


def whisper(replies, tokens=("<|en|>", "<|hi|>", "<|transcribe|>")):
    """A Model around a fake Whisper: `replies` maps the language it was told
    (None: detect) to its text."""
    from types import SimpleNamespace

    np = pytest.importorskip("numpy")
    asked = []

    def recognize(wave, sample_rate, language=None):
        asked.append(language)
        return replies[language]

    m = object.__new__(local_speech.Model)
    m.np, m.spec, m.options, m.seconds = np, "whisper:small", {}, 0.0
    m.last = []
    m.asr = SimpleNamespace(recognize=recognize, asr=SimpleNamespace(_tokens=dict.fromkeys(tokens, 1)))
    m.languages = local_speech.whisper_languages(m.asr)
    return m, asked


def test_whisper_is_told_the_language_from_settings():
    m, asked = whisper({None: "detected", "en": "open notes"})
    second = b"\x00\x10" * 16000
    assert m.languages == ("en", "hi")
    assert m.transcribe(second, 16000, "en") == "open notes"
    assert m.transcribe(second, 16000) == "detected"  # no setting: it still detects
    assert m.transcribe(second, 16000, "xx") == "detected"  # one it does not know
    assert asked == ["en", None, None]


def test_a_stuck_transcript_is_tried_once_in_the_users_language(monkeypatch):
    monkeypatch.setenv("FREEFALL_SPEECH_LANGUAGE", "en-US")
    second = b"\x00\x10" * 16000
    m, asked = whisper({None: LOOP, "en": "open calculator"})
    assert m.transcribe(second, 16000) == "open calculator" and asked == [None, "en"]
    m, asked = whisper({None: LOOP, "en": LOOP})
    assert m.transcribe(second, 16000) == "" and asked == [None, "en"]
    assert m.transcribe(second, 16000, "en") == "" and asked == [None, "en", "en"]  # told already: no retry


class Ear:
    """A fake Whisper decoder: writes `plain`, or `hinted` once it was told the commands."""

    _eos_token_id = 0

    def __init__(self, plain, hinted, gap=0.0):
        self.words, self.gap, self.asked = [plain, hinted], gap, 0
        self._tokens = {"<|startofprev|>": 9, "x": 8}
        self._byte_decoder = {"x": ord("x")}

    def _decoding(self, features, tokens, max_length=448):
        import numpy as np

        self.asked += 1
        return np.array([[*tokens[0], 1 if tokens[0][0] != 9 else 2, 0]])

    def _decode_tokens(self, tokens):
        from types import SimpleNamespace

        return SimpleNamespace(text=self.words[int(tokens[0]) - 1])

    def _create_state(self):
        return {}

    def _decode(self, tokens, state, features):
        import numpy as np

        logits = np.zeros((1, tokens.shape[1], 10), dtype=np.float32)
        logits[..., 1] = self.gap
        return logits, state


COMMANDS = {"Find.", "Save.", "Don't save.", "Add a breakpoint."}


def look(plain, hinted, gap=0.0, settled=lambda text: text in COMMANDS):
    np = pytest.importorskip("numpy")
    ear, last = Ear(plain, hinted, gap), []
    local_speech.limit_decoding(ear, lambda: 1.0, last)
    ear._decoding(None, np.array([[5, 6]]))
    hints = local_speech.Hints("x", settled=settled, command=COMMANDS.__contains__)
    return local_speech.second_look(np, ear, last, plain, hints, 44), ear.asked


def test_a_misheard_command_is_read_again_with_the_hint():
    assert look("Fine.", "Find.") == ("Find.", 2)


@pytest.mark.parametrize("plain, hinted, gap, why", [
    ("Hello.", "Hello there.", 0.0, "not a command"),
    ("Thank you.", "Save.", 30.0, "does not sound like it"),
    ("Don't save it.", "Save.", 0.0, "lost the not"),
    ("Save us.", "Don't save.", 0.0, "gained a not"),
    ("Can you find it for me?", "Find.", 0.0, "dropped most of it"),
    ("Save us.", "Save.", 0.0, "dropped a word"),
    ("Why close tabs?", "Close tab.", 0.0, "dropped the question"),
    ("Don't save it.", "[no] Save.", 0.0, "a tag is no not"),
    ("Don't add a breakpoint now.", "Add a breakpoint.", 0.0, "a word ending in nt is no not"),
])
def test_the_first_text_stays(plain, hinted, gap, why):
    assert look(plain, hinted, gap)[0] == plain, why


@pytest.mark.parametrize("plain", ["Save.", "", "I will find the report and send it to you on Monday."])
def test_clear_empty_and_long_text_is_not_read_again(plain):
    assert look(plain, "Find.") == (plain, 1)


def test_a_failing_second_look_keeps_the_first_text():
    m, _ = whisper({None: "Fine."})
    m._transcribe = lambda *a: m.last.append("broken") or "Fine."
    hints = local_speech.Hints("x", settled=lambda text: False, command=lambda text: True)
    assert m.transcribe(b"", 16000, hints=hints) == "Fine."
    assert m.last == []  # nothing of the recording is kept


@pytest.mark.parametrize("text, found, gap", [
    ("Fine.", "Find.", local_speech.HINT_GAP_CLEAR),  # a word of its own, heard well
    ("Mude.", "Mute.", local_speech.HINT_GAP_WORD),
    ("Previous time.", "Previous tab.", local_speech.HINT_GAP),
])
def test_a_clear_word_needs_more_proof(text, found, gap):
    ear = Ear(text, found)
    ear._tokens["\u0120Fine"] = 7
    assert local_speech.hint_gap(ear, text, found) == gap


def weigh(fits, may=True, text="Switch X", first=0.0):
    """by_sound with made-up fits: {phrase: (how it fits, what it does)}."""
    from unittest.mock import patch

    import numpy as np

    ear, last = Ear(text, text), []
    local_speech.limit_decoding(ear, lambda: 1.0, last)
    ear._decoding(None, np.array([[5, 6]]))
    values = iter([first, *(fit for fit, _ in fits.values())])
    near = [(phrase, does, may) for phrase, (_, does) in fits.items()]
    hints = local_speech.Hints("x", settled=lambda text: False, command=lambda text: False, near=lambda text: near)
    with patch.object(local_speech, "_likelihood", lambda *a: next(values)), patch.object(local_speech, "_whisper_ids", lambda *a: [1]):
        return local_speech.by_sound(np, ear, last, text, hints)


def test_the_command_that_fits_the_sound_wins():
    assert weigh({"Switch apps.": (-1.0, "a"), "Next tab.": (-9.0, "b")}) == "Switch apps."
    assert weigh({"Switch apps.": (-1.0, "a"), "Switch app.": (-1.5, "a")}) == "Switch apps."  # the same action is no rival
    assert weigh({"Switch apps.": (-1.0, "a"), "Next tab.": (-2.0, "b")}) == "Switch X"  # too close to call
    assert weigh({"Switch apps.": (-6.0, "a")}) == "Switch X"  # Whisper was sure of its words
    assert weigh({"Switch apps.": (-6.0, "a")}, first=-4.0) == "Switch apps."
    assert weigh({"Switch apps.": (-20.0, "a"), "Next tab.": (-40.0, "b")}) == "Switch X"  # does not sound like it
    assert weigh({"Close window.": (-1.0, "a")}, may=False) == "Switch X"
    assert weigh({"Switch apps.": (-1.0, "a")}, text="Don't switch it") == "Don't switch it"


def wake_look(text, prefix, whole, found="Hey Freefall, open Notes.", wake=("Hey Freefall",)):
    """wake_by_sound with made-up fits; what Whisper wrote itself fits at 0."""
    from unittest.mock import patch

    import numpy as np

    from freefall.server.spoken import wake_request

    ear, last = Ear(text, found), []
    local_speech.limit_decoding(ear, lambda: 1.0, last)
    ear._decoding(None, np.array([[5, 6]]))
    values = iter([0.0, prefix, whole])
    ear._decode_tokens = lambda tokens: type("T", (), {"text": found})
    hints = local_speech.Hints("x", settled=lambda t: True, command=lambda t: False, request=wake_request, wake=wake)
    with patch.object(local_speech, "_likelihood", lambda *a: next(values)), patch.object(local_speech, "_whisper_ids", lambda *a: [1]):
        return local_speech.wake_by_sound(np, ear, last, text, hints, 44), ear.asked


# How Whisper wrote "Hey Freefall, ..." for Telugu, Hindi and Indian English voices.
@pytest.mark.parametrize("text", [
    "Here if we fall, open notes.", "If we call", "He creeped on.", "Hit Refall, open notes.", "Be freeful.",
    "Hey Free Phone Open Notes",
])
def test_the_wake_phrase_counts_by_its_sound(text):
    assert wake_look(text, -4.0, -5.0) == ("Hey Freefall, open Notes.", 2)


def test_other_talk_does_not_become_the_wake_phrase():
    far = "Every fall is dangerous."
    assert wake_look(far, -10.8, -10.3) == (far, 2)
    assert wake_look("They really feel fine.", -31.0, -33.0) == ("They really feel fine.", 1)  # no second reading
    assert wake_look("Hey, please follow me.", -5.0, -5.0, found="Hey free fallow me") == ("Hey, please follow me.", 2)
    assert wake_look("If we call", 0.0, 0.0, wake=()) == ("If we call", 1)  # a request needs no wake phrase
    assert wake_look("Hey Freefall, open Notes", 0.0, 0.0) == ("Hey Freefall, open Notes", 1)
    assert wake_look("", 0.0, 0.0) == ("", 1)


def test_an_answer_or_push_to_talk_never_listens_for_the_wake_phrase():
    from test_spoken import session

    s = session()
    s.mode, s.platform = "drive", "macos"
    assert s.listener("whisper:small", wake=True).hints.wake
    assert s.listener("whisper:small").hints.wake == ()


def test_the_second_reading_with_names_never_replaces_the_first(monkeypatch):
    told, written = [], {"plain": "Stop practice one.", "named": "StockPracticeOne."}
    np = pytest.importorskip("numpy")

    class Inner:
        _tokens = {"<|startofprev|>": 9}
        _eos_token_id = 0

        def _decode_tokens(self, ids):
            return type("T", (), {"text": written["named"]})()

    monkeypatch.setattr(local_speech, "_whisper_ids", lambda inner, text: [5] * 300 if "," in text else [5] * 5)
    fit = {}
    monkeypatch.setattr(local_speech, "_likelihood", lambda np, inner, f, start, ids: fit[len(ids)])
    fed = []

    def decode(features, ids, most):
        fed.append(ids.shape[1])
        return np.concatenate([ids, np.array([[1, 2, 3]])], axis=1)

    last = [decode, None, np.array([[7, 8]]), np.array([[7, 8, 4, 4]])]
    hints = local_speech.Hints("x", settled=lambda t: True, command=lambda t: False, names="StockPracticeOne, Cart", also=lambda a, b: told.append((a, b)))
    read = lambda: local_speech.read_with_names(np, Inner(), last, written["plain"], hints, 40)
    fit.update({2: -1.0, 3: -40.0, 6: -8.0})  # as one word it looks unlikely, as spoken it fits
    read()
    assert told == [("Stop practice one.", "StockPracticeOne.")] and fed == [1 + local_speech.NAME_TOKENS + 2]
    n = len(fed)
    local_speech.read_with_names(np, Inner(), last, "Go to Chrome.", hints, 40)
    assert len(fed) == n  # nothing like a name of the screen: the sound is read once
    fit[6] = -30.0  # the names are on the screen, but nobody said them
    read()
    fit[6] = -2.0
    for other in ("Do not stop.", "Stop practise one."):  # turned around; nothing of the screen in it
        written["named"] = other
        read()
    assert len(told) == 1


@pytest.mark.parametrize(
    "text, name, there",
    [
        ("Open to some.", "TwoSum", "Open TwoSum."), ("Click on Core Schedule, please.", "CourseSchedule", "Click on CourseSchedule, please."),
        ("What is the total price?", "finalTotal", None), ("Stop the music.", "TwoSum", None), ("", "TwoSum", None),
    ],
)
def test_a_name_stands_where_it_was_misheard(text, name, there):
    assert local_speech.in_place(text, name) == (there or text)


def test_the_same_sound_read_twice_is_weighed_with_the_name(monkeypatch):
    """Dec 27: "open two sum" stayed "Open to some." with the names in mind too."""
    np, told = pytest.importorskip("numpy"), []

    class Inner:
        _tokens, _eos_token_id = {"<|startofprev|>": 9}, 0
        _decode_tokens = staticmethod(lambda ids: type("T", (), {"text": "Open to some."})())

    monkeypatch.setattr(local_speech, "_whisper_ids", lambda inner, text: [5] * 40 if "," in text else [5] * 5)
    decode = lambda features, ids, most: np.concatenate([ids, np.array([[1, 2, 3]])], axis=1)
    hints = local_speech.Hints("x", settled=lambda t: True, command=lambda t: False, names=lambda: "TwoSum, Cart", also=lambda a, b: told.append((a, b)))
    for score in (-10.0, -40.0):  # it sounds the same; nobody said it
        monkeypatch.setattr(local_speech, "_likelihood", lambda np, inner, f, start, ids: score if len(ids) == 6 else -1.6)
        local_speech.read_with_names(np, Inner(), [decode, None, np.array([[7, 8]]), np.array([[7, 8, 4, 4]])], "Open to some.", hints, 40)
    assert told == [("Open to some.", "Open TwoSum.")]
