"""Which recordings a local Whisper may read again with the known commands."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from freefall import apps
from freefall.audio import local_speech
from freefall.config import Config
from test_spoken import session

IDE = "IntelliJ IDEA Ultimate"


@pytest.fixture
def s(monkeypatch):
    monkeypatch.setattr(apps, "installed", lambda: (IDE, "Notes", "Claude"))
    s = session()
    s.cfg = Config(stt="whisper:small", stt_language="en")
    s.mode, s.platform, s.state = "drive", "macos", {"frontmost_app": IDE}
    return s


def test_a_request_gets_the_hint(s):
    hints = s.listener("whisper:small").hints
    assert hints.command("Find.") and hints.command("Step over.")
    assert not hints.command("Hello.") and not hints.command('Type "hunter2".')
    assert not hints.settled("Fine.") and not hints.settled("John.")


@pytest.mark.parametrize("text", ["Stop.", "Stop mic.", "Yes.", "No.", "Cancel.", "Click Run.", "Save.",
                                  "Type save.", "[music] Yes.", "[BLANK_AUDIO]", "(coughing)"])
def test_clear_words_stay(s, text):
    assert s.listener("whisper:small").hints.settled(text)


def test_only_in_drive_on_a_mac_with_a_local_whisper(s):
    s.mode = "guide"
    assert s.listener("whisper:small").hints is None
    s.mode, s.platform = "drive", "windows"
    assert s.listener("whisper:small").hints is None


def test_a_yes_or_no_never_gets_the_hint(s, monkeypatch):
    asked = []
    monkeypatch.setattr(local_speech, "_run", lambda *a: asked.append(a[4]) or "No.")
    asyncio.run(s.transcribe(b"\\0" * 9000))
    asyncio.run(s.transcribe(b"\\0" * 9000, request=True))
    assert asked[0] is None and asked[1] is not None


def test_nothing_is_reread_while_freefall_waits_for_an_answer(s):
    hints = s.listener("whisper:small").hints
    s.pending["q"] = AsyncMock()
    assert hints.settled("Fine.") and not hints.command("Find.")


def test_the_wake_phrase_itself_is_never_guessed(s):
    hints = s.listener("whisper:small", wake=True).hints
    assert hints.settled("Fine.") and hints.settled("Hey Freefall.")
    assert not hints.command("Find.") and hints.command("Hey Freefall, find.")
    assert not hints.settled("Hey Freefall, fine.")


def test_a_saved_routine_keeps_its_name(s):
    hints = s.listener("whisper:small").hints
    assert hints.command("Run the app.")
    s.routines = {"the app": object()}
    assert hints.settled("Run the app.") and not hints.command("Run the app.")
