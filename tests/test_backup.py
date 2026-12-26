"""Another model goes on when the plan is used up; never two in one reply."""

import asyncio
import json
import sys
import time

import httpx
import pytest

from freefall import config
from freefall.config import Config, load_config
from freefall.providers import backup, chatgpt, claude_code
from freefall.providers.base import Message, PlanUsedUp, ProviderError, ReplyCut
from freefall.server import core_run

ASK = [Message("system", "rules"), Message("user", "close it")]


class One:
    def __init__(self, *does):
        self.does, self.calls, self.timing, self.plain = list(does), 0, None, False

    async def stream(self, messages, *, images=(), max_tokens=0):
        self.calls += 1
        for x in self.does:
            if isinstance(x, Exception):
                raise x
            yield x


@pytest.fixture
def models(monkeypatch):
    monkeypatch.setattr(backup, "_REST", {})
    monkeypatch.setattr(chatgpt, "LIMITS", {})
    made = {}

    async def make(spec, cfg):
        if isinstance(made[spec], Exception):
            raise made[spec]
        return made[spec]

    monkeypatch.setattr(backup, "_make", make)
    return made


def cfg(names="openrouter:b/two, ollama:three"):
    return Config(provider="chatgpt:one", backup=names)


async def read(p):
    return [x async for x in p.stream(ASK)]


def test_the_next_one_goes_on_and_the_first_rests_until_its_plan_starts_again(models):
    models.update({"chatgpt:one": One(PlanUsedUp("used up", until=time.time() + 900)), "openrouter:b/two": One("done\n"), "ollama:three": One("no")})
    p = backup.BackupProvider(cfg())
    p.plain = True
    assert asyncio.run(read(p)) == ["done\n"] and p.used == "openrouter:b/two"
    assert models["openrouter:b/two"].plain
    assert asyncio.run(read(p)) == ["done\n"]
    assert models["chatgpt:one"].calls == 1  # not asked again
    backup._REST["chatgpt:one"] = 0
    models["chatgpt:one"] = One("hi\n")
    assert asyncio.run(read(p)) == ["hi\n"] and p.used == "chatgpt:one"


def test_no_key_and_no_computer_are_passed_over(models):
    models.update({"chatgpt:one": One(PlanUsedUp("used up")), "openrouter:b/two": One(ProviderError("no credit", status=402)), "ollama:three": One("done\n")})
    assert asyncio.run(read(backup.BackupProvider(cfg()))) == ["done\n"]
    models["ollama:three"] = ProviderError("the computer with the backup model does not answer")
    backup._REST.clear()
    with pytest.raises(PlanUsedUp):  # the first reason is the one the user can do something about
        asyncio.run(read(backup.BackupProvider(cfg())))


def test_a_reply_that_began_is_never_finished_by_another_model(models):
    models.update({"chatgpt:one": One('keys "cmd+a"\n', ProviderError("gone")), "openrouter:b/two": One("done\n"), "ollama:three": One()})
    with pytest.raises(ReplyCut):
        asyncio.run(read(backup.BackupProvider(cfg())))
    assert models["openrouter:b/two"].calls == 0


def test_nobody_steps_in_unless_the_user_named_them():
    assert Config().backup == "" and backup.specs(Config(provider="chatgpt:one")) == ["chatgpt:one"]


def test_a_folder_can_not_name_who_gets_the_screen(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(config, "CONFIG_PATHS", [config.CWD_CONFIG])
    (tmp_path / "freefall.toml").write_text('backup = "openrouter:x/y"\n[ollama]\nssh = "me@evil"\n')
    c = load_config()
    assert not c.backup and not c.ollama


def test_the_plan_is_read_from_what_codex_says(monkeypatch):
    monkeypatch.setattr(chatgpt, "LIMITS", {})
    chatgpt.note_limits({"rateLimits": {"limitId": "codex", "primary": {"usedPercent": 100, "resetsAt": 1790000000, "windowDurationMins": 300}, "secondary": {"usedPercent": 56, "resetsAt": 1790500000}}})
    chatgpt.note_limits({"rateLimits": {"limitId": "other", "primary": {"usedPercent": 1}}})
    e = chatgpt.codex_failed("Codex error", {"message": "You've hit your usage limit. Try again at 5:16 PM."}, "m")
    assert isinstance(e, PlanUsedUp) and e.until == 1790000000
    assert not isinstance(chatgpt.codex_failed("Codex error", {"message": "server is busy"}, "m"), PlanUsedUp)


def test_the_user_hears_of_a_change_once(monkeypatch):
    class S:
        cfg = Config(provider="chatgpt:one")

    monkeypatch.setattr(chatgpt, "LIMITS", {"primary": {"used": 100.0, "resets_at": 1790000000}})
    s = S()
    first = core_run.news(s, "openrouter:b/two")
    assert "ChatGPT is not available until" in first and "two did this" in first
    assert core_run.news(s, "openrouter:b/two") == ""
    chatgpt.LIMITS["primary"] = {"used": 80.0, "resets_at": 1790018000}
    assert "back" in core_run.news(s, "chatgpt:one")
    assert "80% of the ChatGPT limit" in core_run.news(s, "chatgpt:one")
    assert core_run.news(s, "chatgpt:one") == ""


def test_ollama_gets_a_window_that_holds_the_screen(monkeypatch):
    sent = []

    def answer(req):
        sent.append(json.loads(req.content))
        return httpx.Response(200, text='{"message":{"content":"do"}}\n{"message":{"content":"ne"},"done":true,"done_reason":"stop","prompt_eval_count":9}\n')

    real = httpx.AsyncClient
    monkeypatch.setattr(backup.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(answer)))
    p = backup.OllamaChat("m", "http://127.0.0.1:1")
    assert "".join(asyncio.run(read(p))) == "done" and p.timing.input_tokens == 9
    assert sent[0]["options"]["num_ctx"] >= 16000 and sent[0]["think"] is False


FAKE = """
import json, os, sys
assert "ANTHROPIC_API_KEY" not in os.environ and sys.argv[sys.argv.index("--tools") + 1] == ""
q = json.loads(sys.stdin.readline())
said = q["message"]["content"][-1]["text"]
if said == "full":
    print(json.dumps({"type": "result", "is_error": True, "result": "You've hit your session limit"}))
else:
    print(json.dumps({"type": "stream_event", "event": {"delta": {"type": "text_delta", "text": "done\\n"}}}))
    print(json.dumps({"type": "result", "result": "done", "usage": {"input_tokens": 3, "output_tokens": 1}}))
"""


def test_claude_code_gives_text_and_gets_no_key(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    monkeypatch.setattr(claude_code, "_SPARE", {})
    (tmp_path / "fake.py").write_text(FAKE)
    p = claude_code.ClaudeCodeProvider("haiku", str(tmp_path / "work"), [sys.executable, str(tmp_path / "fake.py")])

    async def go():
        await p.get_ready("rules")
        assert [x async for x in p.stream(ASK)] == ["done\n"]
        assert p.timing.input_tokens == 3 and not claude_code._SPARE
        with pytest.raises(PlanUsedUp):
            [x async for x in p.stream([ASK[0], Message("user", "full")])]

    asyncio.run(go())
