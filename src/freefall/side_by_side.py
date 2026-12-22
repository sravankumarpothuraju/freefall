""" "Claude on the left and Chrome on the right": two apps, half a screen each.

Read before any model call (instant.py). Only two plainly named apps match;
"the other window" and anything with more steps is for the model.
"""

from __future__ import annotations

import re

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
# As people say them; the app's own name is longer. Speech-to-text also
# writes Claude as "Clawed", "Clawd" or "Claud".
_CLAUDE = re.compile(r"(?:claude|claud|clawed|clawd)(?:\s+code)?", re.I)
_SPOKEN = {"chrome": "Google Chrome", "word": "Microsoft Word"}


def heard_as_claude(name: str) -> str | None:
    return "Claude" if _CLAUDE.fullmatch(name.strip(" .!")) else None


def match_side_by_side(request: str) -> tuple[str, str] | None:
    """(left app, right app) for a plain request, else None."""
    s = " ".join(request.split()).rstrip(" .!")
    if len(s) > 160:
        return None
    s = _BOTH_OPEN.sub("", s)
    s = s[_START.match(s).end() :]
    m = next((m for p in _FORMS if (m := p.fullmatch(s))), None)
    if m is None or any(_NOT_A_NAME.search(m[g]) for g in "lr"):
        return None
    left, right = (heard_as_claude(m[g]) or _SPOKEN.get(m[g].lower(), m[g]) for g in "lr")
    return (left, right) if left.lower() != right.lower() else None
