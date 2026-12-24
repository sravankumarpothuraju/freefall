"""Chrome tabs by name, asked of Chrome directly (Apple Events), not by clicking.

Reads tab titles and addresses only, never page content or private windows,
and keeps them on this Mac. Closing is not done here: the tab is brought forward and the usual
cmd+w goes through the safety gate, which asks.
"""

import re
import subprocess
from dataclasses import dataclass
from urllib.parse import urlsplit


CHROME = "Google Chrome"


@dataclass(frozen=True)
class Tab:
    window: str
    index: int
    title: str
    url: str
    active: bool = False
    id: str = ""  # Chrome's own: two tabs can show the same address


@dataclass(frozen=True)
class TabRequest:
    kind: str
    name: str = ""


_ORD = "first second third fourth fifth sixth seventh eighth ninth".split()
_SKIP = "a an the my this that it other all new next previous current closed last tab tabs".split()
_VERBS = "go switch open find show close move list click type search reload refresh delete select".split()


def parse(request: str) -> TabRequest | None:
    s = " ".join(request.split())
    if s.lower() in (
        "what tabs are open", "which tabs are open", "list my tabs", "show my tabs", "show my open tabs",
        "what tabs do i have open",
    ):
        return TabRequest("list")
    m = re.fullmatch(r"(go to|switch to|open|find|show me|close) (?:the )?([\w .+-]+) tab", s, re.I)
    if m and not re.search(r"\b(and|then|or)\b", m[2], re.I):
        words = re.findall(r"\w+", m[2].lower())
        if (0 < len(words) <= 5 and words[0] not in _VERBS
                and any(w not in _SKIP + _ORD and not w.isdigit() for w in words)):
            return TabRequest("close" if m[1].lower() == "close" else "switch", m[2])


def find(name: str, tabs, *, closing: bool = False) -> list[Tab]:
    """The best matches. Closing takes no best guess: every match counts."""
    key = name.strip().casefold()
    words = re.findall(r"[^\W_]+", key)
    exact, partial = [], []
    for tab in tabs:
        try:
            host = (urlsplit(tab.url).hostname or "").casefold()
        except ValueError:
            host = ""
        title = tab.title.casefold()
        tokens = re.findall(r"[^\W_]+", title + " " + host)
        if words and all(any(t.startswith(w) for t in tokens) for w in words):
            (exact if key == title.strip() or key in host.split(".") else partial).append(tab)
    matches = exact + partial if closing else exact or partial
    if closing:
        return matches
    active = {t.url: t for t in matches if t.active}
    return [t for t in matches if active.get(t.url, t) is t]


def short(tab: Tab) -> str:
    title = " ".join("".join(c if c.isprintable() else " " for c in tab.title).split()).replace('"', "'")
    return title if len(title) <= 40 else title[:39] + "…"


def summary(tabs) -> str:
    if not tabs:
        return "No tabs are open in Chrome."
    more = f", and {len(tabs) - 8} more" if len(tabs) > 8 else ""
    return f"{len(tabs)} tab{'s' if len(tabs) != 1 else ''}: " + "; ".join(short(t) for t in tabs[:8]) + more


class TabsError(Exception):
    pass


class PermissionNeeded(TabsError):
    pass


class NotRunning(TabsError):
    pass


class TabsChanged(TabsError):
    pass


def run_script(source: str) -> str:
    """osascript, not NSAppleScript: that one is only safe on the main thread.
    macOS asks the user once whether Freefall may control Chrome."""
    try:
        done = subprocess.run(
            ["/usr/bin/osascript", "-"], input=source, capture_output=True, text=True, timeout=10, check=False
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise TabsError("Chrome did not answer. If macOS asked for permission, allow it and say it again.") from exc
    if done.returncode == 0:
        return done.stdout.removesuffix("\n")
    if "-1743" in done.stderr:
        raise PermissionNeeded(
            "Allow Freefall to control Google Chrome in System Settings > Privacy & Security > Automation."
        )
    raise TabsError("Chrome did not answer. If macOS asked for permission, allow it and say it again.")


def _chrome(body, run):
    reply = run(f'''with timeout of 3 seconds
if application "Google Chrome" is running then
    tell application "Google Chrome"
        {body}
    end tell
else
    return "not-running"
end if
end timeout''')
    if reply == "not-running":
        raise NotRunning("Google Chrome is not running.")
    if reply == "changed":
        raise TabsChanged("The Chrome tabs have changed.")
    return reply


def read_tabs(run=run_script) -> list[Tab]:
    data = _chrome('''set rows to ""
set sep to character id 31
repeat with w in (windows whose mode is not "incognito")
    repeat with i from 1 to (count tabs of w)
        set t to tab i of w
        set AppleScript's text item delimiters to {sep, character id 30}
        set parts to text items of (title of t)
        set AppleScript's text item delimiters to " "
        set isActive to (i = (active tab index of w))
        set oneRow to (id of w) & sep & i & sep & (parts as text) & sep & (URL of t) & sep & isActive & sep & (id of t)
        set rows to rows & oneRow & (character id 30)
    end repeat
end repeat
return rows''', run)
    tabs = []
    for row in data.split("\x1e"):
        try:
            window, index, title, url, active, key = row.split("\x1f")
            if window and int(index) > 0 and active in ("true", "false", "1", "0"):
                tabs.append(Tab(window, int(index), title, url, active in ("true", "1"), key))
        except ValueError:
            continue
    return tabs


def escape(value: str) -> str:
    value = value.replace("\\", "\\\\").replace('"', '\\"')
    controls = r"[\x00-\x1f\x7f-\x9f\u2028\u2029]"
    return '("' + re.sub(controls, lambda m: f'" & (character id {ord(m[0])}) & "', value) + '")'


def _checked(tab, action, run):
    _chrome(f'''try
    set w to window id {escape(tab.window)}
    set i to {int(tab.index)}
    considering case, diacriticals, hyphens, punctuation and white space
        if (URL of tab i of w) is not {escape(tab.url)} then return "changed"
        if ((id of tab i of w) as text) is not {escape(tab.id)} then return "changed"
    end considering
on error number -1728
    return "changed"
end try
{action}
return "ok"''', run)


def in_front(tab, run=run_script) -> bool:
    """Is this still the tab the user sees in Chrome's front window?"""
    try:
        _checked(tab, """if (id of front window) is not (id of w) then return "changed"
if (active tab index of w) is not i then return "changed\"""", run)
    except TabsChanged:
        return False
    return True


def front_tab(run=run_script) -> str:
    """Which tab a cmd+w would close: Chrome's ids for the front window and its tab."""
    return _chrome('return ((id of front window) as text) & "/" & ((id of active tab of front window) as text)', run)


def select(tab, run=run_script):
    _checked(tab, "set active tab index of w to i\nset index of w to 1", run)
