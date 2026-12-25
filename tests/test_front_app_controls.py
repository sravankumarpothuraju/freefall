"""Clicking by name in a normal Drive session: no shared app, so the client
reads the front app's controls when a task asks for them."""

import asyncio
from contextlib import asynccontextmanager

import pytest

from brain_host import as_brain_host
from freefall import named
from freefall.commands import parse_line
from freefall.config import Config
from freefall.decide.local import LocalDecider
from freefall.elements import parse_table
from freefall.providers.fake import FakeProvider
from freefall.server import Hub
from freefall.server.dispatch import PLAIN, WireGate
from test_elements import H, W
from test_server import frame, send, until
from ws_test_server import socket_dir, ws_connection

IDE = "IntelliJ IDEA"
RUN = dict(n=1, role="AXButton", title="Run", x=4, y=10, w=20, h=10)
STAGE = dict(n=2, role="AXButton", title="Show History", x=40, y=10, w=20, h=10)
SEND = dict(n=3, role="AXButton", title="Send", x=4, y=40, w=20, h=10)
SEARCH = dict(n=4, role="AXTextField", placeholder="Search", x=40, y=40, w=20, h=10)


@pytest.fixture(autouse=True)
def _mac_brain(monkeypatch):
    as_brain_host(monkeypatch, "macos")


def payload(*els, app=IDE, seq=17, table="t1"):
    return dict(table=table, frame_seq=seq, frame=[W, H], elements=[dict(e) for e in els], app=app)


@asynccontextmanager
async def client(monkeypatch, mode="drive", caps=("ax.query", "ax.elements", "ax.front"), script=(), front=IDE):
    planner = FakeProvider(script=list(script))
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)
    monkeypatch.setattr("freefall.server.session.Session.drive_consent", lambda self, asked: asked is True)
    monkeypatch.setattr("freefall.server.session.Session.require_key", lambda self, spec: None)
    hub = Hub(Config(provider="openai:x", decider="local", stt="fake:x"))
    with socket_dir() as tmp:
        async with ws_connection(hub.websocket, tmp + "/ws") as ws:
            await send(ws, "session.create", drive_consent=True, mode=mode, modes=["dry-run", "background", "drive"], capabilities=list(caps))
            await until(ws, "session.created")
            await ws.send(frame())
            await send(ws, "media.frame.meta", seq=17, display=7)
            s = next(iter(hub.sessions))
            await s.ring.wait_first()
            s.state["frontmost_app"] = front
            s.spoken = True
            yield ws, s


async def answer(ws, *els, **kw):
    q = await until(ws, "ax.query")
    assert q["table"] is True
    await send(ws, "ax.elements", **payload(*els, **kw))


async def done(ws, s, cmd, **result):
    await send(ws, "computer.command.results", results=[dict(cmd_id=cmd["cmd_id"], at=1, **(result or dict(ok=True)))])


def test_click_by_name_presses_that_control_without_a_model(monkeypatch):
    async def run():
        async with client(monkeypatch) as (ws, s):
            await s.start("Click Run.", user=True)
            await answer(ws, RUN, STAGE, SEND)
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == "press #1" and c["element"] == dict(table="t1", n=1) and c["mode"] == "drive"
            await done(ws, s, c)
            await s.job
            assert s.failed is None

    asyncio.run(run())


def test_a_risky_control_still_asks_and_no_means_no(monkeypatch):
    async def run():
        async with client(monkeypatch) as (ws, s):
            await s.start("Click the Send button.", user=True)
            await answer(ws, RUN, SEND)
            q = await until(ws, "confirm.request")  # asserts nothing was sent first
            assert 'button "Send"' in q["summary"]
            await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=False)
            await s.job
            assert s.failed

    asyncio.run(run())


def test_an_unclear_name_goes_to_the_model_with_the_list(monkeypatch):
    async def run():
        async with client(monkeypatch, script=['press #2\ndone "opened"\n']) as (ws, s):
            await s.start("Click the clock thing.", user=True)
            await answer(ws, RUN, STAGE)
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == "press #2"
            await s.stop()

    asyncio.run(run())


def test_another_apps_controls_are_never_used(monkeypatch):
    async def run():
        async with client(monkeypatch) as (ws, s):
            store = s.element_store()
            store.receive(payload(RUN, app="Mail"))
            assert store.for_frame(W, H) is None
            store.receive(payload(RUN, table="t2"))
            assert store.for_frame(W, H) is not None
            s.state["frontmost_app"] = "Mail"
            assert store.for_frame(W, H) is None

    asyncio.run(run())


@pytest.mark.parametrize("mode, caps", [("background", ("ax.front",)), ("dry-run", ("ax.front",)), ("drive", ())])
def test_only_drive_and_only_a_client_that_offers_it(monkeypatch, mode, caps):
    async def run():
        async with client(monkeypatch, mode=mode, caps=caps) as (_, s):
            assert s.element_store() is None

    asyncio.run(run())


def test_a_slow_app_does_not_hold_up_every_turn(monkeypatch):
    async def run():
        async with client(monkeypatch) as (_, s):
            store, loop = s.element_store(), asyncio.get_running_loop()
            t = loop.time()
            assert await store.wait_for(17, W, H) is None
            first, t = loop.time() - t, loop.time()
            assert await store.wait_for(17, W, H) is None
            assert loop.time() - t < 0.6 < first < 2

    asyncio.run(run())


@pytest.mark.parametrize("text, want", [
    ("Click Run", ("run", "")), ("Press the Save button.", ("save", "button")), ("Click on the Settings icon", ("settings", "icon")),
    ("Focus the search field", ("search", "field")), ("Go to the search box", ("search", "box")), ("Tap Sign in", ("sign in", "")),
    ("Click here", None), ("Click the first link", None), ("Click Run and then Debug", None), ("Click it", None),
    ("Click the button on the left", None), ("Go to work", None), ("Press the up key", None), ("Click Yes, then wait", None),
])
def test_what_counts_as_a_name(text, want):
    assert named.parse(text) == want


def find(text, *els):
    n = named.find(*named.parse(text), parse_table(payload(*els)).elements)
    return n


def test_only_one_clear_match_is_pressed():
    twin = dict(RUN, n=5, y=60)
    assert find("Click Run", RUN, STAGE) == 1
    assert find("Click Run", RUN, twin) is None  # two of them: the model decides
    assert find("Click Run", RUN, dict(twin, layer="menu")) == 5  # the open menu is on top
    assert find("Click Run", dict(RUN, enabled=False)) is None
    assert find("Click show histry", RUN, STAGE) == 2
    assert find("Click Delete", RUN, STAGE) is None
    assert find("Go to the search box", RUN, SEARCH, dict(SEARCH, n=6, placeholder="Address and search bar", y=70)) == 4
    assert find("Click the Run field", RUN) is None


@pytest.mark.parametrize("name, asks", [
    ("Close", True), ("Close tab", True), ("closeButton", True), ("Commit", True), ("Commit and Push…", True),
    ("Push", True), ("Discard", True), ("Send", True), ("Delete", True), ("Don't Save", True), ("Merge", True),
    ("✓ Commit", True), ("× Close", True), ("Git Commit…", True), ("Save and close", True),
    ("Run", False), ("Next", False), ("Sort by date", False), ("Closed issues", False),
])
@pytest.mark.parametrize("line", ["press #1", "click 10 15"])
@pytest.mark.parametrize("confirmations", [True, False])
def test_final_controls_ask_whatever_the_settings(monkeypatch, name, asks, line, confirmations):
    async def run():
        async with client(monkeypatch) as (ws, s):
            gate = WireGate(s, LocalDecider())
            gate.confirmations = confirmations
            el = dict(RUN, title=name)
            cmd = parse_line(line, width=W, height=H, elements=parse_table(payload(el)))
            targets = [] if line.startswith("press") else [el]
            v = await gate.assess(cmd, None, "", targets=targets)
            v = gate.ordered_verdict(cmd, v)
            assert (v.action != "allow") is asks, v
            assert not asks or v.force

    asyncio.run(run())


@pytest.mark.parametrize("said, button_name", [
    ("Publish", "Unpublish"), ("Archive", "Unarchive"), ("Subscribe", "Unsubscribe"), ("Install", "Uninstall"),
    ("Run", "Run All"), ("Save", "Save As"), ("Enable", "Disable"), ("Mark as Read", "Mark as Unread"),
])
def test_never_the_opposite_or_wider_control(said, button_name):
    assert named.find(said.lower(), "", {1: dict(RUN, title=button_name)}) is None


@pytest.mark.parametrize("line, plain", [
    ("press volumeup", True), ("press cmd+t", True), ("press cmd+shift+a", True), ("press f8", False),
    ("press cmd+v", False), ("press return", False), ("press cmd+return", False), ("click 1 2", False),
    ('type "a"', False), ("press #3", False), ("press cmd+delete", False),
])
def test_only_harmless_lines_skip_the_screen(line, plain):
    assert bool(PLAIN.fullmatch(line)) is plain


@pytest.mark.parametrize("line, el, asks", [
    ("click 10 15", dict(title="OK", dialog="Commit changes?"), True),
    ("click 10 15", dict(title="Confirm", dialog="Push changes?"), True),
    ("click 10 15", dict(title="Cancel", dialog="Commit changes?"), False),
    ("hold mouse", dict(title="Commit"), True),
    ("release mouse", dict(title="Commit"), True),
    ("release all", dict(title="Send"), True),
    ("drag 10 15 11 15", dict(title="Commit"), True),
    ("hold mouse", dict(title="Run"), False),
])
def test_no_way_around_the_question(monkeypatch, line, el, asks):
    async def run():
        async with client(monkeypatch) as (ws, s):
            gate = WireGate(s, LocalDecider())
            cmd = parse_line(line, width=W, height=H)
            assert bool(gate.final(cmd, [dict(RUN, **el)])) is asks

    asyncio.run(run())


@pytest.mark.parametrize("mode, seen, pinned", [
    ("drive", dict(role="AXTextField", title="Search"), True),
    ("drive", dict(role="AXTextArea", title="Message"), False),  # not what was checked
    ("background", dict(role="AXTextField", title="Search"), False),
])
def test_return_names_the_field_it_was_checked_for(monkeypatch, mode, seen, pinned):
    async def run():
        async with client(monkeypatch) as (ws, s):
            s.mode, s.state["ax_focus"] = mode, dict(seen, after_cmd="c_1")
            cmd = parse_line("press return")
            await WireGate(s, LocalDecider()).assess(cmd, None, "", targets=[dict(role="AXTextField", title="Search")])
            assert cmd.args.get("focus") == (dict(role="AXTextField", title="Search") if pinned else None)

    asyncio.run(run())


def test_a_yes_names_the_app_it_was_given_for(monkeypatch):
    async def run():
        async with client(monkeypatch) as (ws, s):
            gate = WireGate(s, LocalDecider())
            s.cmd_id, cmd = "c_1", parse_line("press cmd+w")
            s.state["frontmost_pid"] = 7
            asked = asyncio.create_task(gate.ask(cmd, await gate.assess(cmd, None, "")))
            q = await until(ws, "confirm.request")
            s.state |= {"frontmost_app": "Notes", "frontmost_pid": 8}  # switched while the question was up
            await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=True)
            assert await asked and (cmd.args["front"], cmd.args["front_pid"]) == (IDE, 7)

    asyncio.run(run())
