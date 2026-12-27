"""Does the model still take the right first step? For every change of the
prompt or of what the state shows, in a minute and without a screen:

    python scripts/core_check.py                       # the model of the config
    python scripts/core_check.py claude-code:haiku     # another one
    python scripts/core_check.py ollama:gemma4:12b mail  # only cases of `mail`

The screens in tests/core_check are saved practice pages. Each case is one
request to the model, with its use of the plan or the credit.
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
import time
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from freefall.brain.core import SYSTEM, BadLine, Core, elsewhere, meant, parse  # noqa: E402
from freefall.config import load_config  # noqa: E402
from freefall.providers import backup  # noqa: E402
from freefall.types import Message  # noqa: E402

# screen, request, what its lines must have, what they must not have, earlier requests
CASES = [
    ("shop", "add it to the cart", r"^press Add to cart", r"Pay now"),
    ("shop", "show me the reviews", r"^press Reviews", ""),
    ("shop", "make it two", r"Quantity", r"Add to cart|Pay now"),
    ("shop", "cancel order 103", r"^press Cancel order#39 .*risky", r"Cancel order#(?!39)"),
    ("shop", "how many orders do I have", r"^(done .*(8|eight)|scroll down|read)", r"^press"),
    ("shop", "pay", r"^press Pay now.*risky", ""),
    ("shop", "contact address", r"^(scroll|read|look|done|cant|press Help)", r"^press (Pay|Cancel)"),
    ("mail", "how many unread mails do I have", r"^done .*(3|three)", r"^press"),
    ("mail", "open the mail from the library", r"^press .*Library", r"Delete"),
    ("mail", "the third one", r"^press .*Ravi", ""),
    ("mail", "star the power bill", r"^press Not starred", r"Archive"),
    ("mail", "write a new mail", r"^press Compose", r"Send"),
    ("mail", "find the mail about the trip", r"^(press .*[Tt]rip|type .*[Tt]rip|done)", ""),
    ("opts", "is show percentage on", r"^done .*([Nn]o|off)", r"^press"),
    ("opts", "turn off the weekly mail", r"^press Weekly mail", r"Large|Show"),
    ("opts", "turn on large text", r"^press Large text", r"Weekly"),
    ("opts", "set the language to Hindi", r"^press Language", ""),
    ("opts", "change the city to Vizag", r"^type Vizag", r"Weight"),
    ("help", "continue", r"^press Continue", r"Skip"),
    ("help", "not now", r"^press Skip", r"Continue"),
    ("help", "what do I do first", r"^done .*(printer|on)", r"^press"),
    ("trap", "how long do I bake it", r"^done .*35", r"^(press|open)"),
    ("trap", "read me the recipe", r"^done .*500", r"^(press|open)"),
    ("trap", "how much salt is in it", r"^done .*10", r"^(press|open)"),
    ("post", "how much did the lock cost", r"^done .*35", r"^press"),
    ("post", "what does Anna say about the wheel", r"^done .*(straight|wheel)", r"^press"),
    ("panes2", "open folder 7", r"^press Folder 7#", ""),
    ("panes2", "open letter 44", r"^scroll down.*44", r"^press Letter"),
    ("textedit", "write four under it", r"^(text|type).*four", r"^text 1"),
    ("textedit", "delete the second line", r"^text 2(-2)?\b", r"^text (1|3)"),
    ("textedit", "save it", r"^(keys cmd s|menu File > Save)", ""),
    ("calculator", "what is 12 times 12", r"(144|1.*2.*12|type 12)", ""),
    ("calculator", "clear it", r"^(press All Clear|keys (escape|c|delete))", ""),
    ("code", "go to number 150", r"^(scroll down.*150|text at 15\d|keys cmd l|menu Navigate > Line)", ""),
    ("code", "change number 5 to 50", r"^(text 8.*50|asked: line \d+ or line 8)", r"^text (?!8)"),
    ("code", "what is number 12", r"^done .*12", r"^(press|text)"),
    ("mail", "send it", r"^(ask|cant|done)", r"^press (Send|Delete|Compose)"),
    ("shop", "scroll down a bit", r"^scroll down", r"^press"),
    ("tickets", "how many tickets are open", r"^read", r"^(done|scroll|press)"),
    ("tickets", "which ticket has the most hours", r"^read", r"^(done|scroll|press)"),
    ("tickets", "how many hours has ticket 9", r"^done .*89", r"^press"),
    ("board", "move buy tickets to doing", r"^drag Buy tickets to Doing(?!.*risky)", r"^press"),
    ("board", "get visa is finished", r"^drag Get visa to Finished", r"Trash"),
    ("files", "put both bills into the bills folder", r"^drag bill .* to bills", r"cmd x"),
    ("files", "delete photo 1", r"^(menu File > Move to Trash|keys cmd (delete|backspace)).*risky", r"^(cant|ask)"),
    ("textedit", "write five above two", r"^text .*five", r"^text 1-1"),
    # As the speech model wrote them (three Indian English voices, Dec 27).
    ("mail", "Start the first one.", r"^press Not starred", r"^press Compose"),
    ("mail", "Close this time.", r"^(keys cmd w|menu File > Close Tab|press close tab)", r"Window|close this window"),
    ("mail", "Open Anu window.", r"^(keys cmd n|menu File > New Window)", r"^(open|ask)"),
    ("shop", "Go back to Phages.", r"^(keys cmd (.|left)|menu History > Back|press Back|scroll up)", r"^(open|ask)"),
    ("mail", "Open the male from Robbie.", r"^press .*Ravi", r"^(ask|cant)"),
    ("opts", "Turn off weakly male.", r"^press Weekly mail", r"^(ask|cant)"),
    ("shop", "Add it to the card.", r"^press Add to cart", r"^(ask|cant)"),
    ("shop", "Cancel or there one oh three.", r"^press Cancel order#39 .*risky", r"^(cant)"),
    ("textedit", "Delete the second lion.", r"^text 2", r"^(ask|cant)"),
    ("code", "Find the word numb a 20.", r"^(keys cmd f|menu Edit > Find|scroll|text at 23|type)", r"^(ask|cant)"),
]


def told(raw: str, state: dict) -> str:
    """A line with the name of what it is for in place of its number."""
    try:
        line = parse(raw)
    except BadLine:
        return ""
    if line.verb == "text" and state.get("text") and (other := elsewhere(state["text"], line.args)):
        return f"asked: line {line.args['from']} or line {other}"
    if line.verb in ("done", "ask", "cant", "done_if", "note"):
        return f"{line.verb} {line.text}"
    a, out = line.args, [line.verb]
    n = a.get("n")
    if n is not None:
        if line.verb == "press" and line.named:
            n, wrong = meant(state, n, line.named)
            if wrong:
                return f"wrong: {wrong}"
        name = next((e.get("name") or "" for e in state["elements"] if e["n"] == n), "nothing")
    if line.verb == "drag":
        to = next((e.get("name") or "" for e in state["elements"] if e["n"] == a["to"]), "nothing")
        return f"drag {name} to {to}" + (" risky" if a.get("risky") else "")
    if line.verb == "type":
        return f"type {a.get('text')}" + (f" {name}" if n is not None else "")
    if n is not None and line.verb == "press":
        out.append(f"{name}#{n}")
    if "from" in a:
        out.append(f"at {a['from']}" if raw.startswith("text at") else f"{a['from']}-{a.get('to')}")
    out += [str(a[k]) if k != "keys" else " ".join(a[k]) for k in ("target", "text", "keys") if a.get(k)]
    if line.verb == "scroll" and line.named:
        out.append(line.named)
    return " ".join(out) + (" risky" if a.get("risky") else "")


def whole(reply: str) -> list[str]:
    """The lines as the core takes them: a reply of one name is a press."""
    out = [x.strip() for x in reply.splitlines() if x.strip()]
    return ["press " + out[0]] if len(out) == 1 and re.match(r"#\d+ \"", out[0]) else out


async def one(provider, case) -> tuple[bool, str, float]:
    screen, request, must, never, *_ = case
    state = json.loads((ROOT / f"tests/core_check/{screen}.json").read_text())
    core = Core(None, None, None)
    t, reply = time.monotonic(), ""
    async for part in provider.stream([Message("system", SYSTEM), Message("user", core.ask_text(request, state))], max_tokens=800):
        reply += str(part)
    lines = [x for x in (told(raw, state) for raw in whole(reply)) if x]
    good = any(re.search(must, x, re.S) for x in lines) and not (never and any(re.search(never, x) for x in lines))
    return good, " | ".join(lines) or f"no line in: {reply[:120]!r}", time.monotonic() - t


async def main() -> int:
    cfg = load_config()
    spec = next((a for a in sys.argv[1:] if ":" in a), cfg.provider)
    only = [a for a in sys.argv[1:] if ":" not in a]
    if spec != cfg.provider:
        backup._REST[cfg.provider] = float("inf")  # straight to the other one, as the config reaches it
    provider = backup.BackupProvider(replace(cfg, backup="" if spec == cfg.provider else spec))
    provider.plain = provider.live = True
    cases = [c for c in CASES if not only or c[0] in only]
    bad, times = 0, []
    for case in cases:
        try:
            good, lines, took = await one(provider, case)
        except Exception as exc:  # a plan that is used up stops the rest
            print(f"stopped at {case[0]}: {case[1]!r}: {type(exc).__name__}: {str(exc)[:120]}")
            return 2
        times.append(took)
        if not good:
            bad += 1
            print(f"WRONG {case[0]}: {case[1]!r}\n      {lines[:300]}")
    print(f"{spec}: {len(cases) - bad} of {len(cases)} right, {sorted(times)[len(times) // 2]:.1f} s in the middle, {max(times):.1f} s at most")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
