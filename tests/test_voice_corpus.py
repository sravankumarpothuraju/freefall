"""Every basic command, in eight ways of asking, does the one right thing."""

import pytest

import voice_corpus as corpus
from everyday_phrases import IDE, NOTES, TERM, WEB, run
from freefall import sounds


@pytest.mark.parametrize("frame", corpus.FRAMES)
def test_every_command(frame):
    assert len(corpus.CORPUS) > 900
    assert corpus.score((frame,)) == []


@pytest.mark.parametrize("app", [IDE, WEB, NOTES, TERM])
def test_ordinary_talk_does_nothing_at_once(app):
    talk = (
        "Next time.|Fine.|Thank you.|I'm back.|Go to sleep.|Read it.|Close call.|Close the deal.|Close.|"
        "Enter the building.|Find my phone.|Copy the file to Desktop.|Open the door.|Show me the money.|Lock the door.|"
        "Pull the data for March.|Push it to production.|Delete this.|Send it.|Send the email.|Submit.|Pay now.|Buy it.|"
        "Continue the story.|Generate a report.|Build a website.|Stop the music.|Minimize the risk.|Next question.|"
        "Open a ticket.|Go up to him.|Cancel my order.|Close all windows.|Close everything.|Quit.|Exit.|Lock my account.|"
        "Run away.|Shut down.|Log out.|Empty the trash.|Commit to it.|Rename the folder to work.|Format the disk.|"
        "Clear my history.|Reply to this.|Forward this email.|Post it.|Share this.|Accept.|Yes.|No.|Okay.|Hello."
    )
    assert [(s, got) for s in talk.split("|") if (got := run(s, app))] == []


def test_almost_right_words_still_work():
    # As Whisper wrote them from Indian English, Hindi and Telugu voices.
    for heard, app, want in [
        ("Goto Class", IDE, "press cmd+o"), ("Goto definition.", IDE, "press cmd+b"), ("Step in tool.", IDE, "press f7"),
        ("Add a break point.", IDE, "press cmd+f8"), ("Gota class.", IDE, "press cmd+o"), ("previous tag.", IDE, "press cmd+shift+["),
        ("Next Deb.", WEB, "press control+tab"), ("- Run.", IDE, "press control+r"), ("Re do.", NOTES, "press cmd+shift+z"),
    ]:
        assert run(heard, app) == [want], heard


@pytest.mark.parametrize("heard", ["Bush.", "comet.", "coming", "Close the top.", "Kommit changes"])
def test_a_commit_push_or_close_is_never_guessed(heard):
    got = run(heard, IDE)
    assert got in (None, ["press cmd+/"])
    assert sounds.command(heard, IDE, False) is None


@pytest.mark.parametrize("said", [
    "no lock screen", "no switch apps", "no hard refresh", "no pull changes", "no continue debugging", "don't refresh",
])
@pytest.mark.parametrize("app", [IDE, WEB, NOTES])
def test_no_is_never_a_command(said, app):
    assert run(said, app) is None


def test_addresses_and_searches_stay_as_said():
    from freefall import sounds

    for said in ("Open https://example.com/re-load", "Open re-load.com", "Open Chrome and search for re-load", "Type it’s fine"):
        assert sounds.joined(said) == said
