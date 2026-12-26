"""The first line of a reply, soon: whole lines as they are written, a thread
started ahead, and no wait for a busy model. No model, no network."""

import asyncio
import json
import time

import pytest
from test_chatgpt_provider import BUSY, MSGS, MemoryTransport
from test_core_session import lock, session  # noqa: F401 (lock is a fixture)

from freefall.brain import core
from freefall.providers import chatgpt
from freefall.providers.base import Delta, ProviderError, ReplyCut
from freefall.server import core_run


@pytest.fixture(autouse=True)
def nobody_is_busy(monkeypatch):
    monkeypatch.setattr(chatgpt, "_BUSY_UNTIL", {})


class Codex(MemoryTransport):
    """Answers like the app-server, with a new id for every thread. `turn` is
    called with (say, model, number of the turn)."""

    def __init__(self, turn):
        super().__init__()
        self.turn, self.models, self.turns = turn, {}, 0

    async def send(self, msg):
        self.sent.append(msg)
        method, rid, params = msg.get("method"), msg.get("id"), msg.get("params") or {}
        if rid is None or method is None:
            return
        result = {"account": {"type": "chatgpt"}, "data": [], "nextCursor": None}
        if method == "thread/start":
            tid = f"T{len(self.models) + 1}"
            self.models[tid] = params.get("model")
            result = {"thread": {"id": tid}}
        elif method == "turn/start":
            result = {"turn": {"id": "U"}}
        await self.from_codex.put({"id": rid, "result": result})
        if method == "turn/start":
            self.turns += 1
            tid = params["threadId"]

            async def say(method, **p):
                await self.from_codex.put({"method": method, "params": {"threadId": tid, "turnId": "U", **p}})

            await self.turn(say, self.models[tid], self.turns)

    def all(self, method):
        return [m["params"] for m in self.sent if m.get("method") == method]


def provider(t, model="gpt-6.1-terra", **kw):
    p = chatgpt.ChatGPTProvider(model, argv=["codex"], transport_factory=lambda argv, cwd: t, **kw)
    p.plain = p.live = True
    return p


def go(turn, use):
    async def main():
        t = Codex(turn)
        try:
            return await use(t)
        finally:
            await chatgpt.close_all()

    return asyncio.run(asyncio.wait_for(main(), 10))


async def write(say, text, item="a"):
    await say("item/agentMessage/delta", itemId=item, delta=text)


async def end(say, status="completed", **turn):
    await say("turn/completed", turn={"id": "U", "status": status, **turn})


async def lines_of(p):
    return [line async for line in core.lines(p.stream(MSGS))]


# ------------------------------------------------------------- lines as they are written


def test_a_line_runs_while_the_next_is_still_being_written():
    async def turn(say, model, n):
        await write(say, 'keys "cmd')
        await write(say, '+t"\ntype "hel')  # and nothing more for now

    async def use(t):
        p = provider(t)
        reply = core.lines(p.stream(MSGS))
        first = await anext(reply)
        await reply.aclose()  # Stop, while the reply is still being written
        await asyncio.sleep(0)
        return first, t.all("turn/interrupt")

    first, stopped = go(turn, use)
    assert first == 'keys "cmd+t"'
    assert [s["turnId"] for s in stopped] == ["U"]  # at once, not when garbage is collected


def test_the_last_line_comes_when_its_message_is_complete():
    async def turn(say, model, n):
        await write(say, "do")
        await say("item/completed", item={"type": "agentMessage", "id": "a", "text": "done"})  # the turn goes on

    async def use(t):
        return await anext(core.lines(provider(t).stream(MSGS)))

    assert go(turn, use) == "done"


def test_two_messages_are_two_lines_and_one_told_twice_runs_once():
    async def turn(say, model, n):
        for item, text in (("a", "press #1"), ("b", "done")):
            await write(say, text, item)
            for _ in range(2):
                await say("item/completed", item={"type": "agentMessage", "id": item, "text": text})
        await write(say, "press #1", "a")
        await end(say)

    assert go(turn, lambda t: lines_of(provider(t))) == ["press #1", "done"]


@pytest.mark.parametrize("how", ["retry", "error", "failed", "interrupted", "other text", "gone"])
def test_a_reply_that_breaks_off_runs_no_half_line_and_nothing_twice(how):
    async def turn(say, model, n):
        await write(say, "press #1\npress #12")  # it wanted to write #123
        if how == "retry":
            await say("error", error={"message": "stream reset"}, willRetry=True)
            await write(say, "press #1\npress #9\ndone", "b")
            await end(say)
        elif how == "error":
            await say("error", error={"message": "stream reset"}, willRetry=False)
        elif how == "other text":
            await say("item/completed", item={"type": "agentMessage", "id": "a", "text": "press #2\ndone"})
        elif how in ("failed", "interrupted"):
            await end(say, how, error={"message": "no"})

    async def use(t):
        if how == "gone":
            turn_ = t.turn

            async def die(*a):
                await turn_(*a)
                await t.from_codex.put(None)

            t.turn = die
        return await lines_of(provider(t))

    assert go(turn, use) == ["press #1"]


def test_a_retry_before_any_whole_line_starts_clean():
    async def turn(say, model, n):
        await write(say, "press #1")
        await say("error", error={"message": "stream reset"}, willRetry=True)
        await write(say, 'keys "a"\ndone', "b")
        await end(say)

    assert go(turn, lambda t: lines_of(provider(t))) == ['keys "a"', "done"]


@pytest.mark.parametrize("status", ["failed", "interrupted"])
def test_a_reply_that_ends_inside_its_first_line_is_an_error(status):
    async def turn(say, model, n):
        await write(say, "press #1")
        await end(say, status, error={"message": "no"})

    with pytest.raises(ProviderError):
        go(turn, lambda t: lines_of(provider(t)))


def test_the_time_a_line_takes_is_not_the_models_time():
    async def turn(say, model, n):
        await write(say, "press #1\ndone")
        await end(say)

    async def use(t):
        out = []
        async for line in core.lines(provider(t, turn_timeout_s=0.2).stream(MSGS)):
            out.append(line)
            await asyncio.sleep(0.3)  # the user is asked
        return out

    assert go(turn, use) == ["press #1", "done"]


def test_a_question_to_the_checker_still_comes_in_one_piece():
    async def turn(say, model, n):
        await write(say, '{"a":\n')
        await say("error", error={"message": "stream reset"}, willRetry=True)
        await write(say, '{"a":\n1}', "b")
        await end(say)

    async def use(t):
        p = provider(t)
        p.live = False
        return [str(d) async for d in p.stream(MSGS)], t.all("thread/start")

    out, threads = go(turn, use)
    assert out == ['{"a":\n1}\n'] and len(threads) == 1  # no thread ahead for it


def test_lines_drop_half_a_line_of_any_provider():
    closed = []

    async def cut():
        try:
            yield "press #1\npress #12"
            raise ReplyCut("the reply reached its length limit")
        finally:
            closed.append(1)

    async def gap():
        yield Delta("press #1\n", 0)
        yield Delta("pre", 9)
        yield Delta("#2", 14)

    async def all_of(s):
        return [x async for x in core.lines(s)]

    assert asyncio.run(all_of(cut())) == ["press #1"] and closed
    assert asyncio.run(all_of(gap())) == ["press #1"]


def test_a_reply_at_the_length_limit_runs_no_half_line(monkeypatch, lock):  # noqa: F811
    s = session(monkeypatch, "", [])

    class Long:
        class timing:
            truncated = True

        async def stream(self, messages, *, images=(), max_tokens=0):
            yield "press #1\npress #12"

    monkeypatch.setattr(core_run, "get_provider", lambda spec, cfg: Long())

    async def use():
        run = core_run.CoreRun(s, None)
        return [x async for x in core.lines(run.think("s", "u", []))]

    assert asyncio.run(use()) == ["press #1"]


# ------------------------------------------------------------------- the thread ahead


async def answer(say, model, n):
    await write(say, "done")
    await end(say)


def test_the_thread_ahead_is_used_once_and_holds_only_the_instructions():
    async def use(t):
        p = provider(t)
        await p.get_ready(MSGS[0].content)
        await p.get_ready(MSGS[0].content)  # still one
        await asyncio.sleep(0)
        ahead = t.all("thread/start")
        for _ in range(3):
            await lines_of(provider(t))
        await asyncio.sleep(0)
        return ahead, t.all("thread/start"), [x["threadId"] for x in t.all("turn/start")]

    ahead, threads, used = go(answer, use)
    assert len(ahead) == 1 and MSGS[1].content not in json.dumps(threads)
    assert all(th == ahead[0] for th in threads)
    assert used == ["T1", "T2", "T3"] and len(threads) == 4  # one more waits, never two
    assert ahead[0]["sandbox"] == "read-only" and ahead[0]["approvalPolicy"] == "never" and ahead[0]["dynamicTools"] == []


@pytest.mark.parametrize("change", ["model", "instructions", "tier", "age", "clock back", "failed"])
def test_a_thread_ahead_that_does_not_fit_is_dropped(change, monkeypatch):
    async def use(t):
        p = provider(t)
        await p.get_ready("older rules" if change == "instructions" else MSGS[0].content)
        await asyncio.sleep(0.01)
        q = provider(t, "gpt-6-luna" if change == "model" else "gpt-6.1-terra", service_tier="priority" if change == "tier" else "")
        now = time.time()
        if change in ("age", "clock back"):
            monkeypatch.setattr(chatgpt.time, "time", lambda: now + (chatgpt.SPARE_MAX_AGE_S if change == "age" else -60))
        client = await p._client()
        if change == "failed":
            bad = asyncio.get_running_loop().create_future()
            bad.set_exception(ProviderError("no"))
            client._spare = (*client._spare[:2], bad)
        await lines_of(q)
        await asyncio.sleep(0.01)
        return [x["threadId"] for x in t.all("turn/start")], [x["threadId"] for x in t.all("thread/unsubscribe")]

    used, dropped = go(answer, use)
    assert used == ["T2"] and dropped == ([] if change == "failed" else ["T1"])


def test_a_new_codex_never_gets_the_thread_of_the_old_one():
    async def use(t):
        p = provider(t)
        await p.get_ready(MSGS[0].content)
        await (await p._client()).close()
        t2 = Codex(answer)
        await lines_of(provider(t2))
        return t.all("turn/start"), [x["threadId"] for x in t2.all("turn/start")], t2.sent

    old, new, sent = go(answer, use)
    assert old == [] and new == ["T1"]
    order = [m.get("method") for m in sent]
    assert order.index("thread/start") < order.index("turn/start")


def test_the_first_sound_of_a_request_starts_the_thread(monkeypatch, lock):  # noqa: F811
    s = session(monkeypatch, "", [])
    asked = []

    class Ahead:
        plain = live = False

        async def get_ready(self, instructions):
            asked.append((instructions, self.plain, self.live))

    monkeypatch.setattr(core_run, "get_provider", lambda spec, cfg: Ahead())
    sound = a_sound()

    async def use():
        s.media(sound)
        s.media(sound)  # the same recording
        await s.readying
        s.drop_audio()
        s.mode = "background"  # the core does not run there
        s.media(sound)
        await asyncio.sleep(0)

    asyncio.run(use())
    assert asked == [(core.SYSTEM, True, True)]


def a_sound():
    from freefall.server.session import HEADER

    return HEADER.pack(2, 1.0, 1) + b"\0\0" * 240


# ------------------------------------------------------------------------ busy models


def busy_turn(busy, asked):
    async def turn(say, model, n):
        asked.append(model)
        if model in busy:
            await say("error", error=BUSY, willRetry=True)  # and then a long silence
        else:
            await answer(say, model, n)

    return turn


ALL = ["gpt-6.1-terra", *chatgpt.BUSY_FALLBACK["gpt-6.1-terra"]]


def test_two_busy_models_then_the_third_answers():
    asked = []
    out = go(busy_turn(ALL[:2], asked), lambda t: lines_of(provider(t)))
    assert out == ["done"] and asked == ALL[:3]


def test_when_all_are_busy_the_user_hears_it_soon():
    asked = []

    async def use(t):
        t0 = time.monotonic()
        with pytest.raises(ProviderError, match="busy right now"):
            await lines_of(provider(t))
        return time.monotonic() - t0

    assert go(busy_turn(ALL, asked), use) < 5
    assert asked == ALL  # each once


def test_while_all_rest_the_one_that_rested_longest_is_asked_first(monkeypatch):
    now, asked = time.monotonic(), []
    monkeypatch.setattr(chatgpt, "_BUSY_UNTIL", {m: now + 50 - i for i, m in enumerate(ALL)})
    assert go(busy_turn([], asked), lambda t: lines_of(provider(t))) == ["done"]
    assert asked == [ALL[-1]]


def test_a_stand_in_the_plan_does_not_offer_is_passed_over():
    asked = []

    async def turn(say, model, n):
        asked.append(model)
        if model == ALL[0]:
            await say("error", error=BUSY, willRetry=True)
        elif model == ALL[1]:
            await say("error", error={"message": "The model is not supported with this account"}, willRetry=False)
        else:
            await answer(say, model, n)

    assert go(turn, lambda t: lines_of(provider(t))) == ["done"] and asked == ALL[:3]


def test_a_model_that_gets_busy_after_a_line_is_not_replaced():
    asked = []

    async def turn(say, model, n):
        asked.append(model)
        await write(say, "press #1\npre")
        await say("error", error=BUSY, willRetry=True)

    assert go(turn, lambda t: lines_of(provider(t))) == ["press #1"] and asked == ALL[:1]
