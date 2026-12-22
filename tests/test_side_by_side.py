"""Two apps side by side, from one spoken sentence, without a model call."""

import asyncio

import pytest

from freefall import instant
from freefall.side_by_side import match_side_by_side
from test_instant import NoNetwork, ack, as_brain_host, client, send, until


@pytest.mark.parametrize(
    "text",
    [
        "Claude on the left and Chrome on the right.",
        "Put Claude on the left side and Chrome on the right side",
        "I want Claude code in the left and Chrome in the right side.",
        "open Chrome on the right and Claude on the left",
        "Show me Claude and Chrome side by side",
        "Claude left, Chrome right",
        "move Claude to the left half and Google Chrome to the right half",
    ],
)
def test_two_named_apps_match(text):
    assert match_side_by_side(text) == ("Claude", "Google Chrome")


@pytest.mark.parametrize(
    "text",
    [
        "I want two windows, one is Claude code in the left and right side other window.",
        "Claude on the left and the other window on the right",
        "put it on the left and Chrome on the right",
        "Chrome on the left and Chrome on the right",
        "Claude on the left",
        "turn left and turn right",
        "Claude on the left and Chrome on the right and search for shoes",
        "x " * 200,
    ],
)
def test_anything_else_goes_to_the_model(text):
    assert match_side_by_side(text) is None


def test_it_is_for_macos_only():
    text = "Claude on the left and Notes on the right"
    assert instant.match(text, platform="macos").kind == "tile"
    assert instant.match(text, platform="windows") is None


@pytest.mark.parametrize("fails_at", [None, 'open "Notes"'])
def test_an_app_that_did_not_open_never_moves_another_window(monkeypatch, fails_at):
    as_brain_host(monkeypatch, "macos")
    NoNetwork(monkeypatch)

    async def run():
        async with client("dry-run") as (ws, s):
            await send(ws, "input.text.append", text="Claude on the left and Notes on the right")
            lines = []
            while len(lines) < 6:
                c = (await until(ws, "computer.commands"))["cmds"][0]
                lines.append(c["line"])
                if c["line"] == fails_at:
                    await ack(ws, c, ok=False, error="open_not_frontmost")
                    await until(ws, "error", code="instant")
                    break
                await ack(ws, c)
            else:
                await until(ws, "task.updated", state="done")
            await asyncio.wait_for(s.job, 1)
            return lines, s.serial

    lines, sent = asyncio.run(run())
    want = ['open "Claude"', "wait 400", "press control+fn+left", 'open "Notes"', "wait 400", "press control+fn+right"]
    assert lines == want[: len(lines)] and sent == len(lines)
    assert len(lines) == (6 if fails_at is None else 4)
