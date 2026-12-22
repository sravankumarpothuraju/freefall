"""Spoken window placement and two apps side by side.

A missing right app needs an answer before either window moves.
"""

from __future__ import annotations

import re

from . import apps

LEFT, RIGHT = "press control+fn+left", "press control+fn+right"

_START = re.compile(
    r"(?:(?:i\s+(?:want|need)|put|place|show(?:\s+me)?|open|move|arrange|have|keep|give\s+me|with)\s*(?:,\s*|\s))?"
    r"(?:(?:my\s+)?(?:screen|two\s+windows)\s*[,:]?\s+(?:with\s+)?)?",
    re.I,
)
_NAME = r"(?:the\s+|my\s+)?(?P<{}>[\w.&+-]+(?:\s+[\w.&+-]+){{0,3}}?)(?:\s+(?:app|window))?"
_LEFT = r"\s+(?:(?:is|goes)\s+)?(?:(?:on|in|at|to)\s+)?(?:the\s+)?left(?:[\s-]+(?:hand\s+)?(?:side|half))?"
_RIGHT = _LEFT.replace("left", "right")
_AND = r"\s*(?:,\s*and|,|and|&)\s+"
_FORMS = tuple(
    re.compile(p, re.I)
    for p in (
        _NAME.format("l") + _LEFT + _AND + _NAME.format("r") + _RIGHT,
        _NAME.format("r") + _RIGHT + _AND + _NAME.format("l") + _LEFT,
        _NAME.format("l") + _AND + _NAME.format("r") + r"\s+side\s+by\s+side",
    )
)
_NOT_A_NAME = re.compile(
    r"\b(?:and|then|or|it|this|that|these|those|other|another|one|two|both|window|windows|tab|tabs|"
    r"left|right|side|screen|on|in|to|with|which|is|open|close|move|put|type|search)\b",
    re.I,
)
# "... Both should open.": what the request already says.
_BOTH_OPEN = re.compile(r"\s*[.,;]\s*(?:and\s+)?(?:they\s+)?both\s+should\s+(?:be\s+)?open$", re.I)
_MISSING_RIGHT = re.compile(
    r"(?:one is )?" + _NAME.format("l") + _LEFT + _AND
    + r"(?:(?:the )?other window" + _RIGHT + r"|(?:the )?right(?: side)? (?:the )?other window)",
    re.I,
)


def missing_right(request, names, spoken):
    s = " ".join(request.split()).rstrip(" .!")
    m = _MISSING_RIGHT.fullmatch(s[_START.match(s).end() :])
    if m and not _NOT_A_NAME.search(m["l"]):
        return window_app(m["l"], names) if spoken else apps.resolve(m["l"], names, spoken=False)
    return None


def match_side_by_side(request: str, names=(), *, strict=False) -> tuple[str, str] | None:
    """(left app, right app) for a plain request, else None."""
    s = " ".join(request.split()).rstrip(" .!")
    if len(s) > 160:
        return None
    s = _BOTH_OPEN.sub("", s)
    s = s[_START.match(s).end() :]
    m = next((m for p in _FORMS if (m := p.fullmatch(s))), None)
    if m is None or any(_NOT_A_NAME.search(m[g]) for g in "lr"):
        return None

    if strict:
        if all(_ROLE.fullmatch(m[g]) for g in "lr"):
            return None
        left, right = (window_app(m[g], names) for g in "lr")
        return (left, right) if left and right and left != right else None

    def app(name):
        if "." in name or name.lower() in apps.FOLDERS or name.lower().endswith(" folder"):
            return name
        return apps.resolve(name, names) or name

    left, right = (app(m[g]) for g in "lr")
    return (left, right) if left.lower() != right.lower() else None


NEXT = "press cmd+grave"  # A trailing backtick is stripped as Markdown.
HIDE_OTHERS = "press cmd+option+h"
POSITIONS = {
    "left": LEFT, "right": RIGHT, "fill": "press control+fn+f",
    "center": "press control+fn+c", "restore": "press control+fn+r",
}


def is_freefall(name):
    return name.casefold().replace(" ", "") == "freefall"


def window_app(name, names):
    if not re.fullmatch(r"[\w &+-]+", name) or _NOT_A_NAME.search(name) or name.lower() in apps.FOLDERS:
        return None
    if name.lower() in ("cloud", "clawed"):
        exact = apps.resolve(name, names, spoken=False)
        if exact or apps.resolve("Cloud", names, spoken=False):
            return exact
        name = "Claude"
    target = apps.resolve(name, names, spelling=False)
    return target if target and not is_freefall(target) else None


_MOVE = re.compile(
    r"(?:move|put|snap|tile|place) (.+?) (?:to |on |in )?(?:the )?"
    r"(left|right)(?:[ -](?:half|side))?(?: of the screen)?"
)
_PAIR = re.compile(r"(?:(?:put|tile|arrange|show) )?(?:my )?(?:two|2|both)(?: my)? (.+?) windows side by side")
_ROLE = re.compile(r"(?:(claude|cloud|clawed) )?(chat|code)")


def window_size(request):
    s = " ".join(request.lower().split()).rstrip(" .!")
    words = {"thirty": "30", "forty": "40", "fifty": "50", "sixty": "60", "seventy": "70"}
    if s == "make it bigger":
        return "front auto"
    if re.fullmatch(r"make (?:them|both windows) (?:equal|(?:the )?same size|half and half)|same size|half and half", s):
        return "left 50"
    if m := re.fullmatch(r"(left|right) (thirty|forty|fifty|sixty|seventy|[3-6][0-9]|70)(?: percent|%)", s):
        return f"{m[1]} {words.get(m[2], m[2])}"
    pair = " ".join(words.get(w, w) for w in s.replace("-", " ").split())
    if m := re.fullmatch(r"([0-9]{2})%?[ /]([0-9]{2})%?", pair):
        if int(m[1]) + int(m[2]) == 100 and 30 <= int(m[1]) <= 70:
            return f"left {m[1]}"
    if m := re.fullmatch(r"two thirds (left|right)", s):
        return f"{m[1]} 67"
    m = re.fullmatch(
        r"(make|i want) (this window|(?:the )?(left|right)(?: (?:one|window|side|screen))?) "
        r"(to be )?(?:(?:a )?(?:little|bit) )?(bigger|smaller|wider|narrower)"
        r"(?: (?:than|compared to) (?:the )?(left|right)(?: (?:one|window|side|screen))?)?", s,
    )
    if not m or (m[1] == "i want") != bool(m[4]) or (m[6] and m[6] == m[3]):
        return None
    side = m[3] or ("left" if m[6] == "right" else "right" if m[6] else "front")
    return side + (" grow" if m[5] in ("bigger", "wider") else " shrink")


def window_request(request, names, front):
    """Return the operation and any explicitly named apps. No name means the front app."""
    s = " ".join(request.lower().split()).rstrip(" .!")
    s = re.sub(r"^a (?=(?:move|put|snap) )", "", s)  # a breath before the sentence, heard as a word
    if len(s) > 160 or re.search(r"\bclose\b", s):
        return None
    if s in ("swap them", "swap the windows"):
        return "swap", ()
    if m := _PAIR.fullmatch(s):
        if target := window_app(m[1], names):
            return "both", (target,)
    if m := re.fullmatch(r"only show (.+?)(?: and (.+))?", s):
        targets = tuple(window_app(n, names) for n in m.groups() if n)
        if all(targets) and len(set(targets)) == len(targets):
            return "hide", targets
    body = s[_START.match(s).end():]
    for form in _FORMS:
        if m := form.fullmatch(body):
            left, right = (_ROLE.fullmatch(m[g]) for g in "lr")
            if left and right and left[2] != right[2]:
                named = [window_app(role[1], names) for role in (left, right) if role[1]]
                if (named and all(n == "Claude" for n in named)) or (not named and front == "Claude"):
                    return left[2], ("Claude",) if named else ()
            break

    subject = "this"
    if m := _MOVE.fullmatch(s):
        subject, action = m.groups()
    elif m := re.fullmatch(r"(left|right) half", s):
        action = m[1]
    elif m := re.fullmatch(r"(maximi[sz]e|cent(?:er|re)) (.+)", s):
        subject = m[2]
        action = "fill" if m[1].startswith("max") else "center"
    elif re.fullmatch(r"make (?:it|this(?: window)?) (?:bigger|fill the screen)|fill the screen", s):
        action = "fill"
    elif s == "put it back":
        action = "restore"
    elif s in ("clean up my screen", "tidy my screen", "hide everything else"):
        action = "hide"
    else:
        return None
    if subject in ("this", "it", "this window", "the window"):
        if not front or not is_freefall(front):
            return action, ()
    elif target := window_app(subject.removesuffix(" window"), names):
        return action, (target,)
    return None
