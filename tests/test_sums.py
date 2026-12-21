"""Spoken sums go to Calculator without the model (sums.py)."""

import asyncio

import pytest
from test_instant import NoNetwork, ack, as_brain_host, client, send, until

from freefall import instant
from freefall.sums import answer, match_sum


@pytest.mark.parametrize(
    "text, keys",
    [
        ("Open Calculator and type 99 times 99 equals.", "99*99="),  # live
        ("Open Calculator and type 9999 times 999.", "9999*999="),  # live
        ("open calculator and type 12 * 34 =", "12*34="),
        ("Open the calculator app, and type 25x4", "25*4="),
        ("open calculator to calculate 1,250 divided by 5", "1250/5="),
        ("Open Calculator and type twenty-five times four equals", "25*4="),
        ("calculate two hundred and five plus three thousand forty minus 1.5", "205+3040-1.5="),
        ("type 7 minus 2 in calculator", "7-2="),
        ("calculate 8 ÷ 2 and press equals", "8/2="),
    ],
)
def test_a_plain_sum_becomes_calculator_keys(text, keys):
    assert match_sum(text) == keys
    assert instant.match(text, platform="macos") == instant.Intent("sum", text=keys)
    assert instant.match(text, platform="windows") != instant.Intent("sum", text=keys)


@pytest.mark.parametrize(
    "text",
    [
        "type 25 times 4",  # no Calculator named: literal text, as before
        "open Calculator",
        "open Calculator and type 25",
        "open Calculator and type 25 times 4 and copy the result",
        "open Calculator and type the total from the invoice",
        "open Calculator and type 20 percent of 80",
        "open Notes and type 25 times 4",
        "calculate my taxes",
        "calculate five twenty times 3",
        "calculate the time from 5 to 9",
        "open Calculator and type 2 times times 3",
        "calculate " + "1 plus " * 20 + "1",
    ],
)
def test_anything_else_is_not_a_sum(text):
    assert match_sum(text) is None


@pytest.mark.parametrize(
    "keys, shown",
    [
        ("25*4=", "25 × 4 = 100"),
        ("9999*999=", "9999 × 999 = 9,989,001"),
        ("0.1+0.2=", "0.1 + 0.2 = 0.3"),
        ("7-9=", "7 − 9 = -2"),
        ("10/4=", "10 ÷ 4 = 2.5"),
        ("10/3=", "10 ÷ 3 ≈ 3.33333333"),
        ("1/0=", None),
        ("2+3*4=", None),  # the order depends on the calculator
    ],
)
def test_the_answer_is_exact_or_left_out(keys, shown):
    assert answer(keys) == shown


@pytest.mark.parametrize("opens", [True, False])
def test_a_sum_is_typed_only_once_calculator_is_open(monkeypatch, opens):
    as_brain_host(monkeypatch, "macos")
    NoNetwork(monkeypatch)

    async def run():
        async with client("dry-run") as (ws, s):
            await send(ws, "input.text.append", text="open Calculator and type 25 times 4")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == 'open "Calculator"'
            if not opens:
                await ack(ws, c, ok=False, error="open_not_frontmost")
                await until(ws, "error", code="instant")
                await asyncio.wait_for(s.job, 1)
                return s
            await ack(ws, c)
            lines = []
            while not lines or not lines[-1].startswith("type"):
                c = (await until(ws, "computer.commands"))["cmds"][0]
                lines.append(c["line"])
                await ack(ws, c)
            assert lines == ["wait 400", "press escape", "press escape", 'type "25*4="']
            done = await until(ws, "task.updated", state="done")
            assert done["notes"][-1] == "25 × 4 = 100"
            await asyncio.wait_for(s.job, 1)
            return s

    s = asyncio.run(run())
    if not opens:
        assert s.serial == 1  # nothing after the failed open
