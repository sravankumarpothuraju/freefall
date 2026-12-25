"""Check the front app and window between acknowledged window commands."""

import asyncio
import re
import time

from ..act.focus import MacFrontApp
from ..side_by_side import LEFT, NEXT, RIGHT, is_freefall

FOCUS_WAIT = 5  # a cold start takes seconds
EDITIONS = {"ultimate", "ce", "community edition", "professional", "professional edition", "edu"}
LAYOUT_WAIT = 20  # an IDE that was not open yet


def front_window(pair):
    """Read only the front process. Quartz lists visible windows front to back."""
    mac = MacFrontApp()
    pid = mac.front_pid()
    name = mac.app_name(pid) if pid else None
    if not name or not pair:
        return name, None, ()
    import Quartz as q

    windows = q.CGWindowListCopyWindowInfo(q.kCGWindowListOptionOnScreenOnly, q.kCGNullWindowID)
    ids = []
    roles = []
    for w in windows or ():
        if w.get(q.kCGWindowOwnerPID) == pid and w.get(q.kCGWindowLayer) == 0 and w.get(q.kCGWindowAlpha):
            ids.append((pid, w[q.kCGWindowNumber]))
            title = w.get(q.kCGWindowName) or ""
            words = set(re.findall(r"\b(chat|code)\b", title.lower()))
            roles.append(words.pop() if len(words) == 1 else None)
            if len(ids) == 2:
                break
    return name, ids[0] if ids else None, tuple(roles)


def same_app(shown, wanted):
    """An app can show a shorter name than its file: "IntelliJ IDEA Ultimate.app"
    calls itself "IntelliJ IDEA". Only editions count, so "Code" is not "Code Notes"."""
    shown, wanted = shown.casefold(), wanted.casefold()
    rest = wanted.removeprefix(shown + " ")
    return shown == wanted or (rest != wanted and rest in EDITIONS)


class WindowFocus:
    def __init__(self, intent, front, previous):
        self.action = intent.text
        self.app = intent.keys[0] if intent.keys else front
        self.targets = iter(intent.keys)
        self.wait = LAYOUT_WAIT if intent.kind == "layout" else FOCUS_WAIT
        self.pair = self.action in ("both", "chat", "code", "swap")
        self.previous = previous
        self.first = self.current = None
        self.reverse = False
        self.uncertain = self.action == "both"
        self.message = None

    def matches(self, name):
        return name and not is_freefall(name) and (not self.app or same_app(name, self.app))

    async def check(self):
        # Recheck after the gate, just before the command leaves the brain.
        name, window, _ = await asyncio.to_thread(front_window, self.pair)
        if not self.matches(name) or window != self.current:
            return f"{self.app} did not stay in front"
        return None

    async def prepare(self, line, stopping):
        if stopping():
            return None
        if line.startswith("open "):
            self.app = next(self.targets)
        if not line.startswith("press "):
            return line
        # The plan starts with left, next, right. Reverse both halves together.
        second = self.pair and line == RIGHT
        deadline = time.monotonic() + self.wait
        while not stopping():
            name, window, roles = await asyncio.to_thread(front_window, self.pair)
            switched = second and window and window[0] == self.first[0] and window != self.first
            if self.matches(name) and (not self.pair or (window and not second) or switched):
                break
            if time.monotonic() >= deadline:
                if second and self.matches(name):
                    self.message = f"I couldn't find a second {name} window."
                else:
                    self.message = f"{self.app or 'The window'} did not come forward."
                return None
            await asyncio.sleep(0.05)
        else:
            return None

        self.app = name
        self.current = window
        if not self.pair:
            return line
        if line == NEXT:
            if window != self.first:
                self.message = f"The front {name} window changed."
                return None
            return line
        if self.action == "swap":
            _, left, right = self.previous
            if window not in (left, right):
                self.message = f"I couldn't find the same two {name} windows."
                return None
            if not second:
                self.reverse = window == left
        if not second:
            self.first = window
            if self.action in ("chat", "code"):
                front, other = (roles + (None, None))[:2]
                self.uncertain = front == other
                self.reverse = not self.uncertain and (front != self.action if front else other == self.action)
        return (RIGHT if line == LEFT else LEFT) if self.reverse else line

    def result(self):
        left, right = (self.current, self.first) if self.reverse else (self.first, self.current)
        return self.app, left, right
