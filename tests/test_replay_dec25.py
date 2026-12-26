"""Replay the Dec 25 voice session through Session's client protocol."""

import asyncio
import json
from contextlib import asynccontextmanager

import pytest

from brain_host import as_brain_host
from freefall import apps
from freefall.audio import my_voice
from freefall.config import Config
from freefall.decide.fake import FakeDecider
from freefall.providers.fake import FakeProvider
from freefall.server.session import HEADER, Session
from test_early_stt import voiced
from test_elements import payload
from test_server import frame

IDE = "IntelliJ IDEA"
BUNDLE = "com.jetbrains.intellij"
EDITOR = dict(role="AXTextArea", title="Editor for Foo.java")
NOTES = ("Notes", "com.apple.Notes", dict(role="AXTextArea", title="Body"))


class Client:
    def __init__(self, session):
        self.s = session
        self.events = asyncio.Queue()
        self.commands = []
        self.questions = []
        self.previous = "c_000000000000"
        self.seq = 17
        self.set_front(IDE, BUNDLE, EDITOR)
        self.transcript = ""
        self.elements = []
        self.buffer = "keep me"
        self.caret = len(self.buffer)

    def set_front(self, app, bundle, focus):
        self.app, self.bundle, self.focus = app, bundle, focus

    async def send(self, kind, **data):
        await self.s.receive(json.dumps(dict(type=kind, data=data)))

    async def report(self, after=None):
        await self.send(
            "client.state", frontmost_app=self.app, frontmost_bundle=self.bundle,
            frontmost_pid=42, held=[], drive_consent=True,
            **({"ax_focus": dict(self.focus, after_cmd=after or self.previous)} if self.focus else {}),
        )

    async def picture(self):
        await self.s.receive(frame(self.seq, "white" if self.seq % 2 else "blue"))
        self.seq += 1

    async def speak(self, text):
        await self.send("input.text.append", text=text, spoken=True)

    async def answer(self, question, text, ms):
        self.transcript = text
        key = question["confirm_id"]
        await self.s.receive(HEADER.pack(2, 0, self.seq) + voiced(ms))
        if question["voice"]:
            await self.send("input.audio.end", confirm_id=key, recording=str(self.seq))
            heard = await self.next("confirm.heard")
            assert heard["confirm_id"] == key
            if heard["verdict"] in ("yes", "no"):
                # The Mac reflects the brain's verdict back as a pill reply.
                await self.send("confirm.reply", confirm_id=key, approved=heard["verdict"] == "yes")
            return heard["verdict"]
        await self.send("input.audio.end", hands_free=True, busy=True)
        await self.s.transcription

    async def post(self, command):
        self.commands.append(command)
        focus = command.get("focus")
        ok = (
            (not focus or focus == self.focus)
            and command.get("front", self.app) == self.app
            and command.get("front_pid", 42) == 42
        )
        observed = {}
        if command["line"] == "press cmd+q":
            observed = {"quit": "done"}
        elif command["line"].startswith("open "):
            observed = {"open": "app", "opened_app": self.app}
        # The accessibility read began before this key, but arrived with its
        # acknowledgement. Keep its old after_cmd even though it arrived late.
        if ok and self.focus == EDITOR:
            line = command["line"]
            if line == "press return":
                self.buffer = self.buffer[:self.caret] + "\n" + self.buffer[self.caret:]
                self.caret += 1
            elif line == "press cmd+end":
                self.caret = len(self.buffer)
            elif line in ("press delete", "press backspace", "hold delete") and self.caret:
                self.buffer = self.buffer[:self.caret - 1] + self.buffer[self.caret:]
                self.caret -= 1
        await self.report()
        self.previous = command["cmd_id"]
        await self.send(
            "computer.command.results",
            results=[dict(cmd_id=self.previous, ok=ok, observed=observed,
                          **({} if ok else {"error": "focus_changed"}))],
        )
        await asyncio.sleep(0)
        await self.picture()

    async def next(self, want):
        async with asyncio.timeout(5):
            while True:
                kind, data = await self.events.get()
                if kind == "confirm.request":
                    self.questions.append(data)
                if kind == want:
                    return data
                if kind == "ax.query":
                    await self.send("ax.elements", app=self.app, **payload(
                        *self.elements, seq=self.seq - 1, size=(128, 96),
                    ))
                if kind == "computer.commands":
                    assert want != "confirm.heard", data
                    for command in data["cmds"]:
                        await self.post(command)
                if kind == "confirm.request":
                    pytest.fail(f"Unexpected question: {data}")
                if kind == "error" and want != "task.updated":
                    pytest.fail(str(data))

    async def finish(self):
        while (state := (await self.next("task.updated"))["state"]) in {"active", "queued"}:
            pass
        if self.s.job:
            result, = await asyncio.gather(self.s.job, return_exceptions=True)
            if isinstance(result, Exception):
                raise result
        return state

    @property
    def lines(self):
        return [c["line"] for c in self.commands if not c["line"].startswith("done ")]

    @property
    def clicks(self):
        return sum(line.startswith(("click ", "double ")) for line in self.lines)

    @property
    def risk_calls(self):
        return sum("risk" in call["questions"] for call in self.decider.calls)


@asynccontextmanager
async def replay(monkeypatch, scripts=(), *, done=1.0, risk=0.4, score=lambda pcm: 0.65):
    as_brain_host(monkeypatch, "macos")
    planner = FakeProvider(script=list(scripts) or ['say "Where are the blank lines?"\n'])
    decider = FakeDecider({"risk": risk, "step_done": done})
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)
    monkeypatch.setattr("freefall.server.session.get_decider", lambda *_: decider)
    monkeypatch.setattr(apps, "installed", lambda: (IDE, "Notes", "Terminal", "Google Chrome", "Slack"))
    monkeypatch.setattr(apps, "running", lambda _: True)

    def measure(pcm, rate, **_):
        value = score(pcm)
        return my_voice.verdict(value, len(pcm) / (2 * rate)), f"match {value:.2f}"

    monkeypatch.setattr(my_voice, "measure", measure)
    monkeypatch.setattr(my_voice, "state", lambda: {})
    s = Session(Config(provider="ollama:fixture", stt="whisper-local", stt_early="off"), ws=object())
    s.modes.add("drive")
    s.owner = True
    s.mode, s.platform = "drive", "macos"
    s.capabilities.update(("confirm.voice", "audio.session", "ax.front"))
    c = Client(s)
    c.decider, c.planner = decider, planner

    async def emit(kind, **data):
        c.events.put_nowait((kind, data))

    async def transcribe(*args, **kwargs):
        return c.transcript

    s.emit, s.transcribe = emit, transcribe
    try:
        await c.report()
        await c.picture()
        await c.send("my_voice.set", on=True)
        yield c
    finally:
        await s.close()


def test_close_notes_with_short_yeses(monkeypatch):
    def score(pcm):
        return {38400: 0.30, 52800: 0.41, 86400: 0.49, 91200: 0.48, 177600: 0.53}[len(pcm)]

    async def run():
        async with replay(monkeypatch, score=score) as c:
            c.set_front(*NOTES)
            await c.report()
            await c.speak("Close Notes")
            q = await c.next("confirm.request")
            assert q["voice"]
            assert await c.answer(q, "Yes", 800) == "unclear"
            assert await c.answer(q, "I said yes", 1100) == "unclear"
            assert await c.answer(q, "Hey Freefall, yes", 1800) == "yes"
            assert await c.finish() == "done"
            assert c.lines == ['open "Notes"', "press cmd+q"]
            assert (len(c.questions), c.clicks, c.risk_calls) == (1, 0, 0)

    asyncio.run(run())


@pytest.mark.parametrize("match", [0.21, 0.29])
def test_another_voice_cannot_approve_and_can_always_stop(monkeypatch, match):
    async def run():
        async with replay(monkeypatch, score=lambda pcm: match) as c:
            c.set_front(*NOTES)
            await c.report()
            await c.speak("Close Notes")
            q = await c.next("confirm.request")
            for ms in (800, 1100, 1800, 800, 1100):
                assert await c.answer(q, "Yes", ms) == "unclear"
            assert await c.answer(q, "No, thanks", 800) == "no"
            await c.finish()
            assert c.lines == ['open "Notes"']
            assert (len(c.questions), c.clicks, c.risk_calls) == (1, 0, 0)

    asyncio.run(run())


def test_typing_and_return_with_late_editor_reports(monkeypatch):
    typed = [f'type "int item{i};"' for i in range(7)]
    script = "".join(line + "\npress return\n" for line in typed) + 'done "Typed the lines"\n'

    async def run():
        async with replay(monkeypatch, [script]) as c:
            await c.speak("Add some enters")
            await c.finish()
            c.commands.clear()
            await c.speak("Put seven declarations on separate lines")
            for line in typed:
                q = await c.next("confirm.request")
                assert q["summary"].startswith(line) and q["voice"]
                assert await c.answer(q, "Yes, do that", 800) == "yes"
            await c.finish()
            assert c.lines == [line for typing in typed for line in (typing, "press return")]
            actions = [command for command in c.commands if not command["line"].startswith("done ")]
            assert all(x["focus"] == EDITOR and not x.get("confirmed") for x in actions)
            assert (len(c.questions), c.clicks, c.risk_calls) == (7, 0, 7)

    asyncio.run(run())


@pytest.mark.parametrize("retry_key", ["press backspace", "hold delete"])
def test_add_and_remove_blank_lines_with_a_failed_done_check(monkeypatch, retry_key):
    async def run():
        first = 'press delete\n' * 3 + 'done "Removed the blank lines"\n'
        retry = f'press cmd+end\npress delete\n{retry_key}\ndone "Removed them"\n'
        async with replay(monkeypatch, [first, retry], done=0.0) as c:
            c.caret = 0
            await c.speak("Add some enters")
            assert await c.finish() == "done"
            assert c.lines == ["press return"] * 3
            assert not c.planner.calls
            assert (len(c.questions), c.clicks, c.risk_calls) == (0, 0, 0)
            phrase = "Remove the blank lines"
            await c.picture()  # the screen changed since: the planner looks
            if retry_key == "hold delete":
                phrase += " above the caret"
                c.s.confirmations = False
            await c.speak(phrase)
            q = await c.next("confirm.request")
            assert "again after a step that could not be checked" in q["summary"]
            assert q["voice"] == (retry_key == "press backspace")  # it always asks; holding the key needs a click
            await c.answer(q, "no", 800)
            await c.finish()
            assert c.lines == ["press return"] * 3 + ["press delete"] * 3 + ["press cmd+end"]
            assert c.buffer == "keep me"
            assert len(c.planner.calls) == 2
            verification = [call["text"] for call in c.decider.calls if "step_done" in call["questions"]]
            assert any("Expected effect: Removed the blank lines" in call for call in verification)
            assert (len(c.questions), c.clicks, c.risk_calls) == (1, 0, 0)

    asyncio.run(run())


@pytest.mark.parametrize("app,bundle,focus,risk_calls", [
    ("Terminal", "com.apple.Terminal", None, 1),
    ("Terminal", "com.apple.Terminal", dict(role="AXTextArea", title="Terminal"), 1),
    ("Google Chrome", "com.google.Chrome", None, 1),
    (IDE, BUNDLE, dict(role="AXSecureTextField", title="Password"), 0),
    (IDE, BUNDLE, dict(role="AXTextArea", title="Editor for Password"), 0),
    ("Slack", "com.tinyspeck.slackmacgap", dict(role="AXTextArea", title="Message"), 1),
])
def test_return_to_sensitive_or_unknown_focus_needs_a_click(monkeypatch, app, bundle, focus, risk_calls):
    async def run():
        async with replay(monkeypatch, ['press return\ndone "Finished"\n']) as c:
            c.set_front(app, bundle, focus)
            await c.report()
            await c.speak("Activate the current field")
            q = await c.next("confirm.request")
            assert not q["voice"]
            await c.answer(q, "yes", 800)
            assert c.s.job and not c.s.job.done() and not c.lines
            await c.answer(q, "no", 800)
            await c.finish()
            assert not c.lines
            assert (len(c.questions), c.clicks, c.risk_calls) == (1, 0, risk_calls)

    asyncio.run(run())


@pytest.mark.parametrize("phrase,line,voice,risk", [
    ("Quit Notes", "press cmd+q", True, 0),
    ("Commit", "press cmd+k", True, 1),
    ("Discard the selected item", "press cmd+delete", False, 0),
    ("Deliver the report", "press #1", False, 1),
])
def test_consequential_actions_still_ask(monkeypatch, phrase, line, voice, risk):
    async def run():
        async with replay(monkeypatch, [f'{line}\ndone "Finished"\n']) as c:
            if phrase == "Quit Notes":
                c.set_front(*NOTES)
                await c.report()
            c.elements = [dict(n=1, role="AXButton", title="Send", x=4, y=4, w=30, h=18)]
            await c.speak(phrase)
            q = await c.next("confirm.request")
            assert q["summary"].startswith("Quit Notes" if line == "press cmd+q" else line)
            assert q["voice"] == voice
            await c.answer(q, "no", 800)
            await c.finish()
            assert line not in c.lines
            assert (len(c.questions), c.clicks, c.risk_calls) == (1, 0, risk)

    asyncio.run(run())


def test_remove_after_the_caret_moves_does_not_blindly_backspace(monkeypatch):
    async def run():
        async with replay(monkeypatch) as c:
            c.caret = 0
            await c.speak("Add some enters")
            await c.finish()
            c.caret = len(c.buffer)
            await c.report()
            await c.picture()  # its line is highlighted now
            await c.speak("Remove the blank lines")
            await c.finish()
            assert c.buffer == "\n\n\nkeep me"
            assert len(c.planner.calls) == 1 and "press delete" not in c.lines

    asyncio.run(run())


def test_spoken_typing_approval_cannot_follow_focus_into_a_password(monkeypatch):
    async def run():
        async with replay(monkeypatch, ['type "the next line"\ndone "Typed"\n']) as c:
            await c.speak("Add some enters")
            await c.finish()
            await c.speak("Write the next declaration")
            q = await c.next("confirm.request")
            assert q["voice"]
            # The actual client has moved on, but its next AX read has yet to arrive.
            c.focus = dict(role="AXSecureTextField", title="Password")
            assert await c.answer(q, "yes", 800) == "yes"
            assert await c.finish() == "stopped"
            command = c.commands[-1]
            assert command["line"] == 'type "the next line"' and command["focus"] == EDITOR
            assert c.s.failed and "focus_changed" in c.s.failed[1]
            assert (len(c.questions), c.clicks, c.risk_calls) == (1, 0, 1)

    asyncio.run(run())


def test_remove_the_lines_just_added_needs_no_model(monkeypatch):
    monkeypatch.setattr("freefall.server.session.ADDED_LOOK_S", 0.0)

    async def run():
        async with replay(monkeypatch) as c:
            c.caret = 0
            await c.speak("Add three blank lines")
            await c.finish()
            await asyncio.sleep(0.05)
            await c.speak("Remove the blank lines")
            await c.finish()
            assert c.buffer == "keep me" and c.lines == ["press return"] * 3 + ["press delete"] * 3
            assert not c.planner.calls
            assert (len(c.questions), c.risk_calls) == (0, 0)

    asyncio.run(run())


@pytest.mark.parametrize("focus", [None, dict(role="AXTextField", title="")])
def test_the_search_box_of_the_editor_takes_a_spoken_yes(monkeypatch, focus):
    """What asked for a click on Dec 25: typing and Return in IntelliJ's action search."""
    script = 'press cmd+shift+a\ntype "Open Recent"\npress return\ndone "Opened"\n'

    async def run():
        async with replay(monkeypatch, [script]) as c:
            c.set_front(IDE, BUNDLE, focus)
            await c.report()
            await c.speak("Open the interview prep in this window")
            for start in ("type", "press return"):
                q = await c.next("confirm.request")
                assert q["summary"].startswith(start) and q["voice"], q
                assert await c.answer(q, "Yes", 1500) == "yes"
            await c.finish()
            assert c.lines == ["press cmd+shift+a", 'type "Open Recent"', "press return"]

    asyncio.run(run())


def test_a_yes_does_not_follow_the_editor_into_a_password_box(monkeypatch):
    async def run():
        async with replay(monkeypatch, ['press return\ndone "Opened"\n']) as c:
            c.set_front(IDE, BUNDLE, None)
            await c.report()
            await c.speak("Accept the first result")
            q = await c.next("confirm.request")
            assert q["voice"]
            c.focus = dict(role="AXSecureTextField", title="Password")
            await c.report()
            assert await c.answer(q, "yes", 1500) == "yes"
            await c.finish()
            assert not c.lines

    asyncio.run(run())


@pytest.mark.parametrize("opened,asks", [
    (dict(role="AXTextField", title="Go to Line:Column"), None),  # the box was seen: nothing to ask
    (None, True),  # it was not: one spoken yes
    (dict(role="AXSecureTextField", title="Password"), False),
])
def test_go_to_a_line_number(monkeypatch, opened, asks):
    async def run():
        async with replay(monkeypatch) as c:
            post = c.post

            async def boxed(command):
                await post(command)
                if command["line"] == "press cmd+l" and opened:
                    c.focus = opened
                    await c.report()

            c.post = boxed
            await c.speak("Go to line number 18")
            if asks is not None:
                q = await c.next("confirm.request")
                assert q["voice"] == asks
                if not asks:
                    return
                assert await c.answer(q, "yes", 1500) == "yes"
            await c.finish()
            assert c.lines[0] == "press cmd+l" and c.lines[-2:] == ['type "18"', "press return"]
            assert (len(c.questions), c.risk_calls) == ((0, 0) if asks is None else (1, 1))

    asyncio.run(run())
