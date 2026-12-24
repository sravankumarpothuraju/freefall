"""Drive quit, from a client acknowledgement through the planner's done check."""

import asyncio
from dataclasses import replace
from unittest.mock import AsyncMock, Mock

import pytest

from freefall.config import Config
from freefall.server.dispatch import WireGate, WireSink

from brain_host import as_brain_host
from test_brain import make


@pytest.fixture(autouse=True)
def macos(monkeypatch):
    as_brain_host(monkeypatch, "macos")


def run_quit(script, observed, *, kind="app", front="Claude", delayed=False, approve=True):
    brain, provider, _, decider = make(
        script, platform="macos", app_client=True, max_turns=len(script), app_response_timeout_s=0.01
    )
    brain.cfg.dry_run = False
    brain.frontmost_app = lambda: front
    sent, approvals = [], []

    async def request(key, event, timeout, **data):
        if event == "confirm.request":
            approvals.append(data["summary"])
            return approve
        cmds = data["cmds"]
        line = cmds[0]["line"]
        sent.append(line)
        if line.startswith("open"):
            return dict(ok=True, observed={"open": kind, "opened_app": "Notes"})
        if delayed and line == "press cmd+q":
            # After a long approval the new front app can appear before the ack.
            brain.ring.push(replace(brain.ring.newest(), t=brain.clock.now() + 2))
            await asyncio.sleep(0.15)
        return dict(ok=True, observed=observed)

    session = Mock(
        clock=brain.clock, ring=brain.ring, mode="drive", local=False, still_right=None, must_ask="",
        request=request, label=AsyncMock(),
    )
    session.cfg = Config(provider="fake:demo", decider="fake")
    session.platform, session.held, session.typed_line, session.state = "macos", set(), brain.gate.line, {}
    session.confirmations, session.capabilities = True, set()
    session.frame_hold.return_value = None
    session.emit = AsyncMock()
    brain.executor = WireSink(session)
    brain.gate = WireGate(session, decider)
    result = asyncio.run(brain.run("Close notes."))
    questions = [q for call in decider.calls for q in call["questions"]]
    return result, sent, approvals, questions, provider


OPEN = 'open "notes"\n'
QUIT = "press cmd+q\n"
DONE = 'done "Closed Notes."\n'


def test_confirmed_exit_finishes_once_even_with_claude_in_front():
    plan = OPEN + QUIT + DONE
    result, sent, approvals, questions, _ = run_quit([plan, plan], {"quit": "done"}, delayed=True)
    assert result.status == "done" and result.turns == 1
    assert sent.count('open "notes"') == sent.count("press cmd+q") == 1
    assert approvals == ["Quit Notes (cmd+q)"]
    assert "step_done" not in questions and "needs_replan" not in questions


@pytest.mark.parametrize("action, observed", [("", {}), (QUIT, {}), (QUIT, {"quit": "unknown"})])
def test_plain_open_and_older_clients_still_require_notes_in_front(action, observed):
    result, _, _, _, _ = run_quit([OPEN + action + DONE], observed)
    assert result.status == "unverified" and result.verified_p == 0


def test_denied_quit_never_reaches_the_client():
    result, sent, approvals, _, _ = run_quit([OPEN + QUIT + DONE], {"quit": "done"}, approve=False)
    assert approvals == ["Quit Notes (cmd+q)"]
    assert "press cmd+q" not in sent and result.status != "done"


def test_other_effects_still_need_verification_after_exit():
    result, _, _, questions, _ = run_quit(['type "hello"\n' + OPEN + QUIT + DONE], {"quit": "done"})
    assert result.status == "done" and "step_done" in questions


@pytest.mark.parametrize("prefix, kind", [("", "app"), (OPEN + "click 10 10\n", "app"), (OPEN, "folder")])
def test_no_known_target_keeps_ordinary_approval_and_check(prefix, kind):
    result, _, approvals, questions, _ = run_quit([prefix + QUIT + DONE], {}, kind=kind, front="Notes")
    assert result.status == "done" and "step_done" in questions
    assert "press cmd+q" in approvals


def test_unsaved_work_skips_queued_keys_and_asks_the_user():
    script = [OPEN + QUIT + "press return\n" + DONE, QUIT, 'say "Save your changes?"\n']
    result, sent, approvals, _, provider = run_quit(script, {"quit": "still_open"}, front="Notes")
    assert result.status == "asked"
    assert sent.count("press cmd+q") == 1 and "press return" not in sent
    assert approvals == ["Quit Notes (cmd+q)"]
    feedback = provider.calls[1]["messages"][1].content
    assert "still open" in feedback and "unsaved work" in feedback and "ask the user" in feedback
