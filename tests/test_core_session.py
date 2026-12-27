"""The general core inside an app session: who gets it, a spoken yes and no, Stop."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from freefall.config import Config
from freefall.providers.base import ProviderError
from freefall.server import core_run
from freefall.server.dispatch import DryRunOnly
from freefall.server.session import Session

STATE = {"id": "s1", "app": "Notes", "window": "a", "windows": [], "elements": [{"n": 1, "role": "button", "name": "Share"}], "menus": []}


class Client:
    """Stands in for the Mac app: answers core.step, keeps everything sent."""

    def __init__(self, s, answers):
        self.s, self.answers, self.sent, self.lines = s, list(answers), [], []

    async def send(self, raw):
        e = json.loads(raw)
        self.sent.append((e["type"], e["data"]))
        if e["type"] == "core.step":
            line = e["data"].get("line")
            if line is None:
                r = {"ok": True, "state": STATE}
            else:
                self.lines.append(line)
                r = self.answers.pop(0)
            if r is not None:
                self.s.resolve(e["data"]["query_id"], {"query_id": e["data"]["query_id"], **r})

    def kinds(self, kind):
        return [d for k, d in self.sent if k == kind]


@pytest.fixture
def lock(tmp_path, monkeypatch):
    monkeypatch.setattr("freefall.safety.acting.lock_path", lambda: tmp_path / "acting.lock")


def session(monkeypatch, reply, answers):
    s = Session(Config(provider="chatgpt:test", stt="whisper-local", stt_early="off"))
    s.capabilities = {"core", "confirm.voice", "audio.session"}
    s.modes, s.mode, s.consent = {"drive", "dry-run"}, "drive", True
    s.ws, s.local = Client(s, answers), False

    class Model:
        plain = False

        async def stream(self, messages, *, images=(), max_tokens=0):
            yield reply

    monkeypatch.setattr(core_run, "get_provider", lambda spec, cfg: Model())
    monkeypatch.setattr(s, "validate_mode", lambda mode: None)
    monkeypatch.setattr(s, "require_key", lambda spec: None)
    return s


async def until(test):
    for _ in range(400):
        if test():
            return
        await asyncio.sleep(0.005)
    raise AssertionError("it never happened")


CLOSE = [{"ok": False, "ask": "Menu File > Close in Notes"}, {"ok": True, "state": {**STATE, "id": "s2", "window": ""}}]


@pytest.mark.parametrize("said", ["yes", "no"])
def test_a_spoken_answer_counts_once(monkeypatch, lock, said):
    async def run():
        s = session(monkeypatch, 'menu "File > Close"\ndone', CLOSE)
        s.spoken = True
        await s.start("close it", user=True)
        s.spoken = False
        await until(lambda: s.ws.kinds("confirm.request"))
        q = s.ws.kinds("confirm.request")[0]
        assert q["voice"] is True and "Close" in q["summary"]
        assert s.can_answer(q["confirm_id"])
        s.resolve(q["confirm_id"], said == "yes")
        await s.job
        assert len(s.ws.kinds("confirm.request")) == 1
        assert len(s.ws.lines) == (2 if said == "yes" else 1)
        task = s.ws.kinds("task.updated")[-1]
        assert task["state"] == ("done" if said == "yes" else "stopped")
        assert not s.turn_busy() and s.current is None

    asyncio.run(run())


def test_money_takes_a_click(monkeypatch, lock):
    async def run():
        s = session(monkeypatch, "press #1\ndone", [{"ok": False, "ask": 'Press "Pay now" in Shop'}])
        s.spoken = True
        await s.start("pay it", user=True)
        await until(lambda: s.ws.kinds("confirm.request"))
        q = s.ws.kinds("confirm.request")[0]
        assert q["voice"] is False and not s.can_answer(q["confirm_id"])
        await s.stop()

    asyncio.run(run())


def test_stop_ends_a_step_that_is_still_running(monkeypatch, lock):
    async def run():
        s = session(monkeypatch, 'menu "File > New"\nkeys "cmd+s"\ndone', [None])  # the app never answers
        await s.start("new file", user=True)
        await until(lambda: s.ws.lines)
        await asyncio.wait_for(s.stop(), 2)
        assert not s.turn_busy() and len(s.ws.lines) == 1
        assert s.ws.kinds("task.updated")[-1]["state"] == "stopped"
        assert 'menu "File > New" (stopped or no answer' in s.core_history[-1][1]

    asyncio.run(run())


def test_the_next_request_knows_the_last_one(monkeypatch, lock):
    async def run():
        s = session(monkeypatch, "done", [])
        await s.start("add three lines", user=True)
        await s.job
        assert "add three lines" in core_run.CoreRun(s, SimpleNamespace(id=1)).history()[0]

    asyncio.run(run())


@pytest.mark.parametrize("change", ["nothing", "guide", "shared app", "old client", "off", "not the user"])
def test_who_does_not_get_it(change):
    s = Session(Config(core=change != "off"))
    s.capabilities, s.mode, s.local = {"core"}, "drive", False
    if change == "guide":
        s.mode = "guide"
    if change == "shared app":
        s.target_app = "Notes"
    if change == "old client":
        s.capabilities = set()
    got = core_run.wanted(s, user=change != "not the user", provider=None, mode=None)
    assert got == (change == "nothing")


def test_a_request_from_the_list_goes_the_same_way(monkeypatch, lock):
    """Started again from the task list: the core, never the old rules."""

    async def run():
        s = session(monkeypatch, "done", [])
        monkeypatch.setattr(s, "start_instant", lambda *a, **k: pytest.fail("an old rule took it"))
        monkeypatch.setattr(s, "plan", lambda *a, **k: pytest.fail("the old planner took it"))
        first = await s.start("open notes", user=True)
        await s.job
        again = await s.start("open notes", key=first["task_id"], user=True)
        await s.job
        assert again["task_id"] == first["task_id"] and again["origin"] == "user"
        assert len(s.core_history) == 2 and len(s.tasks.list()) == 1

    asyncio.run(run())


def test_with_live_open_a_request_goes_the_same_way_and_asks_by_click(monkeypatch, lock):
    async def run():
        s = session(monkeypatch, 'menu "File > Close"\ndone', CLOSE)
        s.live = object()
        s.spoken = True
        await s.start("close it", user=True)
        await until(lambda: s.ws.kinds("confirm.request"))
        q = s.ws.kinds("confirm.request")[0]
        assert q["voice"] is False and not s.can_answer(q["confirm_id"])
        s.resolve(q["confirm_id"], True)
        await s.job
        assert s.ws.kinds("task.updated")[-1]["state"] == "done"

    asyncio.run(run())


@pytest.mark.parametrize("said,ran", [("yes", True), ("no", True), ("stop", False), ("wait", False)])
def test_an_early_answer_to_the_question_is_not_lost(monkeypatch, lock, said, ran):
    """Said while the task that asks was ending."""

    async def run():
        s = session(monkeypatch, 'ask "Close all three?"', [])
        await s.start("close them", user=True)
        await s.job
        assert core_run.asking(s)
        got = []
        monkeypatch.setattr(s, "start_core", lambda text, key=None: got.append(text))
        await s.listen(b"", transcript=said, continuous=True, busy=True)
        assert got == ([said] if ran else [])

    asyncio.run(run())


def test_a_late_yes_to_a_finished_task_starts_nothing(monkeypatch, lock):
    async def run():
        s = session(monkeypatch, "done", [])
        await s.start("add a line", user=True)
        await s.job
        monkeypatch.setattr(s, "start_core", lambda text, key=None: pytest.fail("a late yes became a request"))
        await s.listen(b"", transcript="yes", continuous=True, busy=True)

    asyncio.run(run())


def test_the_demo_model_never_reaches_a_real_app(monkeypatch, lock):
    async def run():
        s = session(monkeypatch, "done", [])
        s.cfg.provider = "fake:demo"
        with pytest.raises(DryRunOnly):
            await s.start("open notes", user=True)
        assert not s.turn_busy() and not s.tasks.list()

    asyncio.run(run())


def test_a_used_up_plan_is_said_in_plain_words(monkeypatch, lock):
    async def run():
        s = session(monkeypatch, "", [])

        class Empty:
            async def stream(self, messages, *, images=(), max_tokens=0):
                raise ProviderError("Codex error: You've hit your usage limit. Try again at 11:03 PM.")
                yield

        monkeypatch.setattr(core_run, "get_provider", lambda spec, cfg: Empty())
        await s.start("close this tab", user=True)
        await s.job
        assert not s.ws.lines and not s.turn_busy()
        task = s.ws.kinds("task.updated")[-1]
        assert task["state"] == "stopped"
        assert "11:03 PM" in json.dumps(s.ws.sent[-6:])

    asyncio.run(run())


def test_a_yes_counts_while_the_pill_is_still_up(monkeypatch, lock):
    """The pill stops its countdown under the pointer and while an answer is
    transcribed, and says no itself at the end: the server must not give up first."""
    async def run():
        monkeypatch.setattr(core_run, "ASK_S", 0.05)
        s = session(monkeypatch, 'menu "File > Close"\ndone', CLOSE)
        await s.start("close it", user=True)
        await until(lambda: s.ws.kinds("confirm.request"))
        await asyncio.sleep(0.15)
        s.resolve(s.ws.kinds("confirm.request")[0]["confirm_id"], True)
        await s.job
        assert len(s.ws.lines) == 2
        assert s.ws.kinds("task.updated")[-1]["state"] == "done"

    asyncio.run(run())


def test_waiting_for_the_user_does_not_use_up_the_time_of_the_task(monkeypatch, lock):
    async def run():
        monkeypatch.setattr(core_run, "TASK_S", 0.2)
        s = session(monkeypatch, 'menu "File > Close"\nkeys "cmd+s"\ndone', [*CLOSE, None])
        await s.start("close it", user=True)
        await until(lambda: s.ws.kinds("confirm.request"))
        await asyncio.sleep(0.4)
        s.resolve(s.ws.kinds("confirm.request")[0]["confirm_id"], True)
        await until(lambda: len(s.ws.lines) == 3)  # it went on after the yes
        await asyncio.wait_for(s.job, 1)  # and its own time still ends it
        assert s.ws.kinds("error")[-1]["code"] == "timeout"

    asyncio.run(run())


def test_no_answer_is_not_called_a_no(monkeypatch, lock):
    async def run():
        monkeypatch.setattr(core_run, "ASK_S", 0.01)
        monkeypatch.setattr("freefall.server.session.PILL_SLACK_S", 0.01)
        s = session(monkeypatch, 'menu "File > Close"\ndone', CLOSE)
        await s.start("close it", user=True)
        await s.job
        assert len(s.ws.lines) == 1
        task = s.ws.kinds("task.updated")[-1]
        assert task["state"] == "stopped" and task["notes"][-1] == core_run.NO_ANSWER

    asyncio.run(run())


def test_requests_from_before_the_mac_slept_are_old(monkeypatch, lock):
    async def run():
        s = session(monkeypatch, "done", [])
        await s.start("add three lines", user=True)
        await s.job
        real = core_run.real_now()
        monkeypatch.setattr(core_run, "real_now", lambda: real + core_run.KEPT_S + 1)
        assert core_run.CoreRun(s, SimpleNamespace(id=1)).history() == []

    asyncio.run(run())


def test_a_question_about_lines_keeps_the_words_of_the_text_out():
    assert core_run.act_only('Delete line 2: "pay rent"') == "Delete line 2"
    assert core_run.act_only('Change lines 2 to 4: "pay "rent" now…" in Notes') == "Change lines 2 to 4 in Notes"
    assert core_run.act_only('Press "Delete" for "Pay rent, today" in Reminders') == 'Press "Delete" in Reminders'
    assert core_run.act_only('Press "Pay now" in Google Chrome') == 'Press "Pay now" in Google Chrome'


def test_the_log_has_no_names_or_words_of_new_tools():
    from freefall.typed_text import scrub

    for step in ('drag #1 "salary.pdf" to #2 "secret" -> 2 gone: x', 'text above "secret" "salary" -> text changed', 'scroll down to "secret" -> ok',
                 'done "the secret is 4" -> not yet', 'text below "secret" "salary\\"secret" -> ok', 'type "secret" #4 -> ok', 'text 4 "secret" -> ok'):
        assert "secret" not in scrub(core_run.logged(step)) and "salary" not in scrub(core_run.logged(step)), step
    assert core_run.logged('press #3 "Save" -> ok') == 'press #3 "Save" -> ok'
