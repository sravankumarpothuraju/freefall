"""A small Mac for the general core: apps, windows, menus, text, lists, sheets,
things that come late. It answers the same step messages, with the same errors,
as app/Sources/FreefallClient/Step.swift."""

from __future__ import annotations

import copy
import re

RISK = {"close", "quit", "delete", "remove", "send", "discard", "trash", "submit", "post"}
IN_DIALOG = {"replace", "allow"}


def _risky(name: str, dialog: bool = False) -> bool:
    said = set(re.findall(r"\w+", name.lower()))
    return bool(said & RISK or dialog and said & IN_DIALOG)


class Fail(Exception):
    pass


class Win:
    def __init__(self, title, els=(), text=None, saved=None, rect=(0, 0, 1, 1)):
        # els: (role, name, what a press does) or with a value as the fourth
        self.title, self.saved, self.rect = title, saved, list(rect)
        self.els = [list(e) + [None] * (4 - len(e)) for e in els]
        self.text, self.caret, self.sel = (list(text) if text is not None else None), 1, None
        self.layer = None  # (kind, text, els)
        self.more = False


class Mac:
    def __init__(self, front="Notes", **apps):
        self.apps = {k: list(v) for k, v in apps.items()}  # name -> windows, front first
        self.menus = {}  # app -> {"File > Save": what it does, or None when greyed out}
        self.keys = {}  # "cmd+s": what it does
        self.front, self.count, self.copies = front, 0, 1
        self.late = []  # [looks to wait, what happens]
        self.seen, self.ran, self.approved, self.done_risky, self.asked = {}, [], None, [], None
        self.ticks, self.unread, self.gone_front, self.on_ask, self.silent = set(), False, 0, None, False

    @property
    def win(self):
        return self.apps[self.front][0] if self.apps[self.front] else Win("")

    def soon(self, looks, do):
        self.late.append([looks, do])

    def sheet(self, text, *els, kind="sheet"):
        self.win.layer = (kind, text, [list(e) + [None] * (4 - len(e)) for e in els])

    def closed(self):
        self.win.layer = None

    def state(self):
        for item in list(self.late):
            item[0] -= 1
            if item[0] < 0:
                self.late.remove(item)
                item[1](self)
        self.count += 1
        w = self.win
        els = w.layer[2] if w.layer else w.els
        s = {
            "id": f"s{self.count}", "app": self.front, "window": w.title, "copies": self.copies, "saved": w.saved,
            "windows": [{"app": a, "title": x.title, "rect": list(x.rect)}
                        for a in sorted(self.apps, key=lambda a: a != self.front) for x in self.apps[a]][:12],
            "elements": [{"n": i + 1, "role": e[0], "name": e[1], **({"value": e[3]} if e[3] else {})} for i, e in enumerate(els)],
            "menus": [{"title": "File", "items": [k.split(" > ")[-1] for k in self.menus.get(self.front, {})]}],
        }
        if w.layer:
            s["layer"], s["layer_text"] = w.layer[0], w.layer[1]
        if w.more:
            s["more"] = True
        if w.text is not None:
            s["focus"] = {"n": 0, "role": "text area", "name": ""}
            s["text"] = {"first": 1, "total": len(w.text), "caret": w.caret, "lines": list(w.text)}
            if w.sel:
                s["text"]["selected"] = list(w.sel)
        self.seen[s["id"]] = (self.front, [list(e) for e in els], copy.copy(w.text))
        return s

    async def step(self, line, state_id):
        if self.silent and line:
            self.ran.append(line)
            return None
        got = {"ok": True}
        if line:
            try:
                got |= self.act(line, state_id) or {}
            except Fail as e:
                got = {"ok": False, "error": str(e)}
            if got.get("ask"):
                self.asked = got["ask"]
                return got
        if self.gone_front and line:
            self.gone_front -= 1
            return {"ok": False, "error": got.get("error") or "no_front_app"}
        return got | {"state": self.state()}

    def gate(self, line, what, risk):
        if not (risk or line.get("risky")):
            return None
        if line.get("approved") == what == self.asked:
            self.asked = None
            self.done_risky.append(what)
            return None
        return {"ok": False, "ask": what}

    def act(self, line, state_id):
        verb, w = line["verb"], self.win
        app, els, text = self.seen[state_id]
        if verb not in ("open", "window") and app != self.front:
            raise Fail("another app came to the front")
        if verb == "press":
            if "n" not in line:
                self.ran.append(line)
                return self.keys["point"](self)
            if not 1 <= line["n"] <= len(els):
                raise Fail(f"there is no #{line['n']} in that state")
            role, name, do, _ = els[line["n"] - 1]
            now = w.layer[2] if w.layer else w.els
            if not any(e[0] == role and e[1] == name for e in now):
                raise Fail(f"#{line['n']} is gone")
            around = f" ({w.layer[1]})" if w.layer else ""
            if ask := self.gate(line, f'Press "{name}"{around} in {app}', role == "button" and _risky(name, bool(w.layer))):
                return ask
            self.ran.append(line)
            return do(self) if do else None
        if verb == "menu":
            items = self.menus.get(self.front, {})
            path = line["target"]
            if path not in items:
                raise Fail(f'no "{path.split(" > ")[-1]}" in File. It has: {" | ".join(k.split(" > ")[-1] for k in items)}')
            if items[path] is None:
                raise Fail(f"{path} is greyed out: there is nothing for it to do now, or it is so already")
            if ask := self.gate(line, f"Menu {path} in {app}: {w.title}", _risky(path)):
                return ask
            self.ran.append(line)
            was = path in self.ticks
            got = items[path](self)
            return {"already": True} if was and path in self.ticks else got
        if verb == "keys":
            combo = "+".join(line["keys"])
            if ask := self.gate(line, f"Press {combo} in {app}: {w.title}", False):
                return ask
            self.ran.append(line)
            for _ in range(line.get("times", 1)):
                got = self.keys.get(combo, lambda m: None)(self)
            return got
        if verb == "type":
            if n := line.get("n"):
                if not 1 <= n <= len(els):
                    raise Fail(f"there is no #{n} in that state")
                if "text" not in els[n - 1][0] and els[n - 1][0] != "search field":
                    raise Fail(f"#{n} is not a text box; press it first if that is meant")
            elif w.text is None and not w.layer:
                raise Fail("nothing has focus, so nothing was typed")
            self.ran.append(line)
            if self.unread:
                return {"unchecked": True}
            if n:
                next(e for e in (w.layer[2] if w.layer else w.els) if e[1] == els[n - 1][1])[3] = line["text"]
            elif w.text is not None:
                w.text[w.caret - 1] += line["text"]
            return None
        if verb == "text":
            if text is None or w.text is None:
                raise Fail("no text had focus in that state")
            a, b, new = line["from"], line["to"], line.get("text")
            if b > len(w.text) or a > len(w.text) + 1:
                raise Fail(f"there are only {len(w.text)} lines")
            for i in range(a, b + 1):
                if text[i - 1] != w.text[i - 1]:
                    raise Fail(f"line {i} changed meanwhile")
            if new == "" and (ask := self.gate(line, f"Delete lines {a} to {b}", True)):
                return ask
            self.ran.append(line)
            if new is None:
                w.caret, w.sel = max(a, b), ([a, b] if b >= a else None)
                return None
            put = new.split("\n") if new else []
            if w.text[a - 1 : b] == put and b >= a:
                return {"already": True}
            w.text[a - 1 : b] = put
            w.caret, w.sel = a, None
            return None
        if verb == "window":
            if line["target"] not in self.apps:
                raise Fail(f"{line['target']} is not open. Open: {', '.join(self.apps)}")
            self.ran.append(line)
            self.front = line["target"]
            self.win.rect = line["rect"]
            return None
        if verb == "open":
            what = line["target"]
            self.ran.append(line)
            if "://" in what:
                self.front = "Web"
                self.apps.setdefault("Web", []).insert(0, Win("Loading"))
                self.soon(2, lambda m: (setattr(m.win, "title", "Results"), m.win.els.append(["link", "First result", None, None])))
                return None
            if what not in self.apps:
                raise Fail(f"there is no app or file named {what}")
            if what == "Slow":
                self.soon(1, lambda m: setattr(m, "front", "Slow"))
                raise Fail("Slow opened, but it did not come to the front")
            self.front = what
            return None
        raise Fail(f"unknown tool {verb}")
