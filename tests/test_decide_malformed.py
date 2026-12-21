"""A malformed decision answer must be a ValueError, not KeyError/TypeError.

The deciders treat model output as untrusted input: every other bad value
(wrong type, out-of-range number, unknown choice) is already reported as
ValueError, which callers such as the control channel forward verbatim.
Missing or malformed fields escaped as KeyError/TypeError/AttributeError
instead, so the real reason was replaced by a generic failure message.
"""

import asyncio

import pytest

from freefall.decide.base import Question
from freefall.decide.structured import StructuredDecider, answers

Q = Question("done", "predicate", "Is it done?")


class Reply:
    name = "fixture"

    def __init__(self, raw):
        self.raw = raw

    async def stream(self, messages, *, images=(), max_tokens=0):
        yield self.raw


def decide(reply):
    return asyncio.run(StructuredDecider(Reply(reply)).decide([Q]))


@pytest.mark.parametrize(
    "reply",
    [
        '{"answers": [{"name": "done"}]}',  # no probability
        '{"answers": [{"name": "done", "type": "predicate"}]}',  # no probability
        '{"answers": [{"name": "done", "type": "predicate", "probabilities": "x"}]}',
        '{"answers": [{"name": "done", "type": "predicate", "probabilities": [{"value": "a"}]}]}',
        '{"answers": [42]}',  # a row that is not an object
        '{"answers": {"done": {"type": "predicate", "probability": 0.5}}}',  # not a list
        '{"no_answers": []}',  # no answers key
    ],
)
def test_malformed_decider_reply_is_a_value_error(reply):
    with pytest.raises(ValueError):
        decide(reply)


@pytest.mark.parametrize(
    "rows",
    [
        [{}],
        [{"name": "done"}],
        [{"name": "done", "type": "predicate"}],
        [{"name": "done", "type": "predicate", "probabilities": "x"}],
        [{"name": "done", "type": "predicate", "probabilities": [{"value": "a"}]}],
        ["not a row"],
    ],
)
def test_answers_rejects_malformed_rows_with_value_error(rows):
    with pytest.raises(ValueError):
        answers([Q], rows, "fixture", 0.0)


def test_answers_keeps_a_valid_answer():
    (answer,) = answers([Q], [{"name": "done", "type": "predicate", "probability": 0.25}], "fixture", 0.0)
    assert answer.probability == 0.25


GOOD = '{"answers": [{"name": "done", "type": "predicate", "probability": 0.25}]}'


@pytest.mark.parametrize(
    "reply",
    [
        GOOD,
        f"```json\n{GOOD}\n```",
        f"The sum is on screen.\n\n{GOOD}",
        f"{GOOD}\n\nThe display shows 9600.",
        f"The sum is on screen.\n```json\n{GOOD}\n```",
        f"```json\n{GOOD}\n```\nThe display shows 9600.",
    ],
)
def test_a_sentence_around_the_answers_is_ignored(reply):
    assert decide(reply)[0].probability == 0.25


@pytest.mark.parametrize(
    "reply",
    [
        "",
        "It is done.",
        f"{GOOD}\n{GOOD}",  # two answers
        f"The page says {GOOD} but it is not done.",  # quoted, not answered
        f"The page says {GOOD}. My answer: {GOOD}",
        GOOD[:-3],  # cut off
    ],
)
def test_an_unclear_reply_is_refused_and_says_only_its_shape(reply):
    with pytest.raises(ValueError, match="not a JSON answers object") as e:
        decide(reply)
    assert "page" not in str(e.value) and f"{len(reply)} characters" in str(e.value)
