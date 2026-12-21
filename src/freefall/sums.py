"""A spoken sum as Calculator keys: "open Calculator and type 25 times 4".

Only a whole request that is plain arithmetic matches; anything else goes to
the model. The keys are digits, "." and + - * / with a final "=", nothing else.
"""

from __future__ import annotations

import re
from fractions import Fraction

MAX_SUM_CHARS = 60

_CALCULATOR = r"(?:the\s+|my\s+)?calculator(?:\s+app)?"
_DO = r"(?:type(?:\s+in)?|enter|calculate|compute|work\s+out|do|put(?:\s+in)?)"
_REQUESTS = tuple(
    re.compile(p, re.I)
    for p in (
        rf"(?:open|launch|use|go\s+to)(?:\s+up)?\s+{_CALCULATOR}\s*,?\s*(?:(?:and|to|then|and\s+then)\s+)?{_DO}\s+(?P<sum>.+)",
        rf"{_DO}\s+(?P<sum>.+?)\s+(?:in|on|into|with|using)\s+{_CALCULATOR}",
        r"(?:calculate|compute|work\s+out)\s+(?P<sum>.+)",
    )
)
_EQUALS = re.compile(r"\s*,?\s*(?:(?:and\s+)?(?:then\s+)?(?:press|hit|type)\s+)?(?:(?<!\w)equals?(?:\s+to)?|=)$", re.I)
_OPS = re.compile(
    r"\s*(?:(?P<mul>\b(?:times|multiplied\s+by)\b|[*×]|(?<![a-z])x(?![a-z]))"
    r"|(?P<div>\bdivided\s+by\b|[/÷])|(?P<add>\bplus\b|\+)|(?P<sub>\bminus\b|[-−–]))\s*"
)
_KEYS = {"mul": "*", "div": "/", "add": "+", "sub": "-"}
_SHOWN = {"*": "×", "/": "÷", "+": "+", "-": "−"}

_SMALL = {
    w: i
    for i, w in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
        "sixteen seventeen eighteen nineteen".split()
    )
}
_TENS = {w: 10 * i for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}


def _words(s: str) -> int | None:
    """ "two hundred and five" -> 205; None unless every word fits in order."""
    total = group = 0
    last = None  # what the last word was, so "five twenty" is refused
    words = s.replace("-", " ").split()
    for i, w in enumerate(words):
        if w == "and" and last in ("hundred", "thousand") and i + 1 < len(words):
            continue
        if w in _SMALL and (last in (None, "hundred", "thousand") or (last == "tens" and 0 < _SMALL[w] < 10)):
            group, last = group + _SMALL[w], "small"
        elif w in _TENS and last in (None, "hundred", "thousand"):
            group, last = group + _TENS[w], "tens"
        elif w == "hundred" and last == "small" and 0 < group < 10:
            group, last = group * 100, "hundred"
        elif w == "thousand" and not total and group:
            total, group, last = group * 1000, 0, "thousand"
        else:
            return None
    return total + group if last else None


def _number(s: str) -> str | None:
    s = s.strip()
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d{1,8})?", s):
        s = s.replace(",", "")
    if re.fullmatch(r"\d{1,12}(?:\.\d{1,8})?", s):
        return s
    n = _words(s) if re.fullmatch(r"[a-z\s-]+", s) else None
    return None if n is None else str(n)


def match_sum(request: str) -> str | None:
    """The keys for Calculator ("25*4="), or None when it is not a plain sum."""
    s = " ".join(request.split()).rstrip(" .!?")
    m = next((m for p in _REQUESTS if (m := p.fullmatch(s))), None)
    if m is None or len(m["sum"]) > MAX_SUM_CHARS:
        return None
    body = _EQUALS.sub("", m["sum"].strip().strip("\"“”").lower()).strip()
    body = re.sub(r"(?<=[a-z])-(?=[a-z])", " ", body)  # "twenty-five"
    keys, at = "", 0
    for op in _OPS.finditer(body):
        number = _number(body[at : op.start()])
        if number is None:
            return None
        keys += number + _KEYS[op.lastgroup]
        at = op.end()
    last = _number(body[at:])
    return None if last is None or not keys else keys + last + "="


def answer(keys: str) -> str | None:
    """ "25*4=" -> "25 × 4 = 100". None when Calculator could show something
    else: division by zero, or + - mixed with * / (its order depends on the
    kind of calculator)."""
    parts = re.split(r"([-+*/])", keys.rstrip("="))
    ops = set(parts[1::2])
    if not ops or (ops & set("*/") and ops & set("+-")):
        return None
    total = Fraction(parts[0])
    for op, n in zip(parts[1::2], map(Fraction, parts[2::2]), strict=True):
        if op == "/" and not n:
            return None
        total = total * n if op == "*" else total / n if op == "/" else total + n if op == "+" else total - n
    rounded = round(total, 8)
    text = f"{rounded.numerator:,}" if rounded.denominator == 1 else f"{float(rounded):,.8f}".rstrip("0")
    shown = " ".join(_SHOWN.get(p, p) for p in parts)
    return f"{shown} {'=' if rounded == total else '≈'} {text}"
