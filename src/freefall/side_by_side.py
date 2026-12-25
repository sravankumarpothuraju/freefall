"""Spoken window placement and two apps side by side.

A missing right app needs an answer before either window moves.
"""

from __future__ import annotations

import re

from . import apps

LEFT, RIGHT = "press control+fn+left", "press control+fn+right"

_START = re.compile(
    r"(?:(?:i\s+(?:want|need)|put|place|show(?:\s+me)?|set\s+up|bring\s+up|throw|stick|open|move|arrange|have|keep|give\s+me|with)\s*(?:,\s*|\s))?"
    r"(?:split\s+(?:the\s+|my\s+)?screen\s+(?:with|between|into)\s+(?=.*\bleft\b))?"
    r"(?:(?:my\s+)?(?:screen|two\s+windows)\s*[,:]?\s+(?:with\s+)?)?",
    re.I,
)
_NAME = r"(?:the\s+|my\s+)?(?P<{}>[\w.&+-]+(?:\s+[\w.&+-]+){{0,3}}?)(?:\s+(?:app|window))?"
_LEFT = r"\s+(?:(?:is|goes)\s+)?(?:(?:on|in|at|to)\s+)?(?:the\s+)?left(?:[\s-]+(?:hand\s+)?(?:side|half))?"
_RIGHT = _LEFT.replace("left", "right")
_AND = r"\s*(?:,\s*and|,\s*with|,|and|with|&)\s+"
_FORMS = tuple(
    re.compile(p, re.I)
    for p in (
        _NAME.format("l") + _LEFT + _AND + _NAME.format("r") + _RIGHT,
        _NAME.format("r") + _RIGHT + _AND + _NAME.format("l") + _LEFT,
        _NAME.format("l") + _AND + _NAME.format("r") + r"\s+side\s+by\s+side",
        _NAME.format("l") + _LEFT + r"\s+" + _NAME.format("r") + _RIGHT,  # "IntelliJ left Chrome right"
        r"(?:side\s+by\s+side|split\s+(?:the\s+)?screen(?:\s+(?:with|for|between))?)\s*,?\s+" + _NAME.format("l") + _AND + _NAME.format("r"),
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
    "left": LEFT, "right": RIGHT, "top": "press control+fn+up", "bottom": "press control+fn+down",
    **{f"{v} {h}": f"press control+fn+{k}+{h}" for v, k in (("top", "up"), ("bottom", "down")) for h in ("left", "right")},
    "full": "press control+cmd+f", "fill": "press control+fn+f",
    "center": "press control+fn+c", "restore": "press control+fn+r",
}


_CORNER = r"(?P<v>top|upper|bottom|lower)[ -](?:hand )?(?P<h>left|right)(?:[ -]hand)?"
_IN_CORNER = re.compile(
    rf"(?:(?P<app>.+?) (?:up |down |over )?(?:(?:to|on|onto|in|into|at) )?(?:the |my )?)?{_CORNER}"
    r"(?: side)?(?P<c> corner| quarter)?(?: of (?:the|my) (?:screen|desktop))?"
)
_PLACE = re.compile(
    rf"(?P<app>.+?) (?:goes )?(?:(?:to|on|in|at) )?(?:the |my )?(?:{_CORNER}(?: corner| quarter)?"
    r"|(?P<one>left|right|top|bottom)(?:[ -]hand)?(?:[ -]half)?)(?: side)?(?: of (?:the|my) screen)?"
)
_CELLS = {"left": {0, 2}, "right": {1, 3}, "top": {0, 1}, "bottom": {2, 3},
          "top left": {0}, "top right": {1}, "bottom left": {2}, "bottom right": {3}}


def _corner(m):
    return {"upper": "top", "lower": "bottom"}.get(m["v"], m["v"]) + " " + m["h"]


def arrangement(request, names):
    """Two or three named apps, each with its own part of the screen:
    "IntelliJ on the left, Chrome top right and Claude bottom right"."""
    s = " ".join(request.lower().split()).rstrip(" .!")
    if len(s) > 160:
        return None
    s = s[_START.match(s).end():]
    parts = re.split(r"\s*,\s*(?:and |with )?|\s+(?:and|with)\s+", s)
    if len(parts) not in (2, 3):
        return None
    found, used = [], set()
    for part in parts:
        if not (m := _PLACE.fullmatch(part)):
            return None
        place = _corner(m) if m["v"] else m["one"]
        app = window_app(re.sub(r"^(?:put|move|place) |^(?:the|my) | (?:app|window)$", "", m["app"]), names)
        if not app or used & _CELLS[place] or any(app == other for other, _ in found):
            return None
        used |= _CELLS[place]
        found.append((app, place))
    # Two halves are a pair, with rules of its own (match_side_by_side).
    return found if any(place not in ("left", "right") for _, place in found) else None


_PRACTICE = re.compile(
    r"(?:(?:start|begin|open|set up|setup|get|go to|switch to) )?(?:the |my |a |an |some )?"
    r"(?P<what>(?:coding |java |leet ?code |interview |mock interview )*practi[cs]e|mock interview|interview|coding)"
    r"(?P<mode> (?:mode|layout|setup|session|screen))?(?: ready)?"
    r"(?P<without> without claude| with claude hidden| and hide claude|,? hide claude| with no claude| no claude)?"
)


def practice(request):
    """"practice" (Claude in the corner), "interview" (Claude hidden) or None."""
    s = " ".join(request.lower().split()).rstrip(" .!")
    s = re.sub(r"\b(?:cloud|clawed)\b", "claude", s)
    m = _PRACTICE.fullmatch(s)
    verb = re.match(r"(?:start|begin|set ?up)\b", s)
    if not m or not (verb or m["mode"] in (" mode", " layout") and not re.match(r"(?:my|a|an|the|some)\b", s)):
        return None  # "open practice" can be a file, "practice" anything
    if m["what"] in ("interview", "coding") and not m["mode"]:
        return None  # "start coding"
    return "interview" if m["without"] or "interview" in m["what"] else "practice"


def is_freefall(name):
    return name.casefold().replace(" ", "") == "freefall"


def window_app(name, names):
    if not re.fullmatch(r"[\w &+-]+", name) or _NOT_A_NAME.search(name) or name.lower() in apps.FOLDERS:
        return None
    if name.lower() in ("claude code", "cloud code", "clawed code") and not apps.resolve(name, names, spoken=False):
        name = "cloud"  # Claude Code lives in the Claude app
    if name.lower() in ("cloud", "clawed", "claw"):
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


def _said(request):
    """Other ways to say the same placement, in the words the rules below use."""
    s = " ".join(request.lower().split()).rstrip(" .!")
    s = re.sub(r"\b(?:the )?(?:current|active|front) window\b|\bthis app\b", "this window", s)
    s = re.sub(r"(?<=^make this )(?:a )?(?:little|bit|little bit|slightly) (?=bigger|smaller|wider|narrower)", "", s)
    s = re.sub(r"(?: a (?:little|bit|little bit)| slightly| some more| more)$", "", s)
    if re.search(r"\b(?:top|upper|bottom|lower)[ -](?:left|right)\b", s):
        return re.sub(r"^(?:give|let) (.+?) (?:have |take |use )?(?=(?:the )?(?:top|upper|bottom|lower)\b)", r"put \1 in ", s)
    if m := re.fullmatch(r"(?:shrink|reduce|narrow|decrease) (this|it|this window|the window)(?: size| width)?", s):
        return "make this window smaller"
    if m := re.fullmatch(r"(?:grow|enlarge|widen|increase) (this|it|this window|the window)(?: size| width)?", s):
        return "make this window bigger"
    if m := re.fullmatch(r"make this (bigger|smaller|wider|narrower)", s):
        if len(s) < len(" ".join(request.split()).rstrip(" .!")):  # "... a little"
            return f"make this window {m[1]}"
    if m := re.fullmatch(r"i (?:want|need) (?:an? |the |my )?(.+?) (?:to be )?(?:on|at) (?:the |my )?(left|right)(?: hand)?(?: side)?", s):
        return f"put {m[1]} on the {m[2]}"
    if m := re.fullmatch(r"(?:give|let) (.+?) (?:have |take |use )?(?:the |a )?(left|right|top|bottom)( half| side)?(?: of the (?:screen|desktop))?", s):
        return f"put {m[1]} on the {m[2]}{(m[3] or '').replace(' side', ' half')}"
    if re.fullmatch(r"(?:make |let |have )?(?:it|this|this window|the window)? ?(?:fill|take up) (?:up )?(?:the |my )?(?:whole |entire |full )?(?:desktop|screen|display)(?: with (?:it|this|this window))?", s):
        return "fill the screen"
    if re.fullmatch(r"(?:put|move|bring|set) (?:it|this|this window|the window) back(?: (?:to|where|how|the way) (?:(?:its|the) (?:original|previous|old|earlier|last|normal) (?:size|place|position|spot|size and position)|(?:where |how )?it was(?: before)?))?|(?:restore|reset) (?:the |this )?window(?:s)? (?:size|position|place|size and position)|undo the resize", s):
        return "put it back"
    if m := re.fullmatch(r"(?:send|shift|slide|dock|stick|throw|push|drag|park|keep|have|bring up|set up|snap|move|put) (.+?) (?:over |up |down )?(?:to|on|onto|in|at) (?:the )?(left|right|top|bottom)(?: hand)?( half)?(?: side)?(?: of the screen)?", s):
        return f"put {m[1]} on the {m[2]}{m[3] or ''}"
    return s


def window_size(request):
    s = _said(request)
    if s in ("make it smaller", "shrink the window", "shrink this window"):
        return "front shrink"
    if m := re.fullmatch(r"(?:one third (left|right)|(left|right) (?:one )?third)", s):
        return f"{m[1] or m[2]} 33"
    if m := re.fullmatch(r"(left|right) two thirds", s):
        return f"{m[1]} 67"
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
    s = _said(request)
    if len(s) > 160 or re.search(r"\bclose\b", s):
        return None
    if s in ("swap them", "swap the windows", "swap windows", "swap sides", "switch sides", "switch the sides", "swap the sides"):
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
    if (m := _IN_CORNER.fullmatch(re.sub(r"^(?:move|put|snap|tile|place|open|show me|show|bring up|send|shift|slide|dock|stick|throw|push|drag|park|keep) (?!to the )|^(?:move|snap|tile|send) (?:to the )", "", s))):
        named = m["app"] or ""
        if named not in ("this window", "the window"):
            named = named.removeprefix("the ").removeprefix("my ").removesuffix(" window")
        if named in ("", "this", "it", "this window", "the window"):
            if named in ("this", "it") and not m["c"] or front and is_freefall(front):
                return None  # "put this in the top right" may be about a page
            return _corner(m), ()
        target = window_app(named, names)
        return (_corner(m), (target,)) if target else None
    if m := re.fullmatch(r"(?:(?:make|put|show|open) )?(.+?) (?:in |to )?(?:a )?full ?screen", s):
        target = window_app(m[1].removeprefix("the ").removesuffix(" window"), names)
        return ("full", (target,)) if target else None
    if m := re.fullmatch(
        r"(?:(?:move|put|snap|tile|place|open|show|show me|bring up) (.+?) (?:to |on |in |at )?(?:the )?)?"
        r"(top|bottom)( half)?(?: of the screen)?", s,
    ):
        if m[1] in (None, "this", "it") and not m[3]:
            return None  # "move this to the top" may be about a line or a message
        if m[1] in (None, "this", "it", "this window", "the window"):
            return (m[2], ()) if not front or not is_freefall(front) else None
        target = window_app(m[1].removeprefix("the ").removesuffix(" window"), names)
        return (m[2], (target,)) if target else None
    if m := _MOVE.fullmatch(s):
        subject, action = m.groups()
    elif m := re.fullmatch(r"(?:(?:snap |move |tile )(?:to the )?)?(left|right) half|(?:snap|tile|move) (?:to the )?(left|right)(?: side)?", s):
        action = m[1] or m[2]
    elif re.fullmatch(r"maximi[sz]e|(?:make (?:it|this|this window) )?(?:fill|full) (?:the )?(?:window|size)", s):
        action = "fill"
    elif re.fullmatch(r"(?:restore|reset) (?:it|this|the window|this window|window)|(?:put|move) (?:the|this) window back", s):
        action = "restore"
    elif m := re.fullmatch(r"(maximi[sz]e|cent(?:er|re)) (.+)", s):
        subject = m[2]
        action = "fill" if m[1].startswith("max") else "center"
    elif re.fullmatch(r"make (?:it|this(?: window)?) (?:bigger|expand|fill the screen)|expand (?:it|this(?: window)?)|fill the screen", s):
        action = "fill"
    elif s == "put it back":
        action = "restore"
    elif s in ("clean up my screen", "tidy my screen", "hide everything else", "hide others", "hide the others", "hide other windows", "hide the other windows", "hide other apps"):
        action = "hide"
    else:
        return None
    if subject in ("this", "it", "this window", "the window"):
        if not front or not is_freefall(front):
            return action, ()
    elif target := window_app(subject.removeprefix("the ").removesuffix(" window"), names):
        return action, (target,)
    return None
