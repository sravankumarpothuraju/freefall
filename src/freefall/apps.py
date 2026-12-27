"""Local app names for spoken requests. Keep the inventory on this Mac."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from functools import lru_cache

_ALIASES = {
    alias.replace(" ", ""): name
    for name, aliases in {
        "Notes": ("nodes", "note"),
        "RustDesk": ("rush desk", "ratch desk", "rust disk", "rusted disk", "rusty desk"),
        "Claude": ("claud", "clawed", "clawd", "clod", "claude code", "claude app"),
        "Google Chrome": ("chrome", "crome", "grow"),
        "Microsoft Word": ("word",),
        "IntelliJ IDEA Ultimate": ("intellij", "intelli j", "intellij idea"),
        "Visual Studio Code": ("vs code",),
        "System Settings": ("settings", "mac settings"),
    }.items()
    for alias in aliases
}
# Ordinary words too: an app name only where one is expected ("open word").
_WORDS = {"note", "word", "grow"}
# OpenTarget checks these folders before looking for an app.
FOLDERS = {"home", "desktop", "documents", "downloads", "pictures", "music", "movies", "public", "applications"}


def installed() -> tuple[str, ...]:
    return _scan(int(time.monotonic() // 60)) if sys.platform == "darwin" else ()


@lru_cache(maxsize=1)
def _scan(minute: int) -> tuple[str, ...]:
    names = set()
    for folder in (
        "/Applications", "/Applications/Utilities", "/System/Applications",
        "/System/Applications/Utilities", os.path.expanduser("~/Applications"),
    ):
        try:
            for entry in os.listdir(folder):
                if entry.lower().endswith(".app") and entry.isprintable() and len(entry) > 4:
                    names.add(entry[:-4])
        except OSError:
            continue
    return tuple(sorted(names))


def running(name: str) -> bool:
    if sys.platform != "darwin":
        return False
    try:
        from AppKit import NSWorkspace

        for app in NSWorkspace.sharedWorkspace().runningApplications():
            url = app.bundleURL()
            if url and str(url.lastPathComponent()).casefold() == name.casefold() + ".app":
                return True
    except Exception:
        pass
    return False


def _plain(name):
    return "".join(c for c in name.casefold() if c.isalnum())


def _distance(a, b):
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        prev, row = row, [i]
        for j, y in enumerate(b, 1):
            row.append(min(row[-1] + 1, prev[j] + 1, prev[j - 1] + (x != y)))
    return row[-1]


def _consonants(key):
    """Speech-to-text guesses at vowels first: "Restedisk" for RustDesk."""
    sound = key[:1] + "".join(c for c in key[1:] if c not in "aeiouy")
    return re.sub(r"(.)\1+", r"\1", sound)


_SOUNDS = tuple((re.compile(p), to) for p, to in (
    (r"ph", "f"), (r"gh", ""), (r"tch|ch|sh|j", "j"), (r"c(?=[eiy])", "s"), (r"[cqg]|ck", "k"), (r"x", "ks"),
    (r"z", "s"), (r"d", "t"), (r"b", "p"), (r"v", "f"), (r"(.)\1+", r"\1"),
))


def _spoken(text) -> str:
    """A name with the pairs an accent swaps (d and t, b and p, v and f)
    written alike: "Night Flicks" is nitfliks, Netflix is netfliks."""
    key = _plain(text)
    for pattern, to in _SOUNDS:
        key = pattern.sub(to, key)
    return key


def sound(text) -> str:
    """Only the consonants of that: ntflks for both."""
    return re.sub(r"(.)\1+", r"\1", re.sub(r"[aeiouyhw]", "", _spoken(text)))


def sounds_like(heard, names) -> str | None:
    """The one name that sounds like `heard`, for a name nothing else explains."""
    said, key = sound(heard), _spoken(heard)
    if len(said) < 3 or _plain(heard) in _WORDS | {"commit", "execute", "escape", "notice"}:
        return None
    if len(said) == 3 and len(re.findall(r"[aeiouy]+", key)) < 2:
        return None  # "bugs" is not Books
    alike = {n for n in names if sound(n) == said and _distance(key, _spoken(n)) <= 0.4 * len(key)}
    return alike.pop() if len(alike) == 1 else None


# How speech-to-text writes ChatGPT: "Chargivity", "Chargipati", "charge GPT".
_CHATGPT = re.compile(r"cha(?:t|d|r|rt|rd|rg|rge)?[gj]e?(?:p|b|pi|bi|ip|ib|ipa|iba|iv|ivi)t[iy]?")


def open_now() -> list[str]:
    """Apps with a window or a Dock icon, by the name macOS shows."""
    if sys.platform != "darwin":
        return []
    try:
        out = subprocess.run(["/usr/bin/lsappinfo", "list"], capture_output=True, text=True, timeout=2).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    found = re.findall(r'^ *\d+\) "([^"\n]{1,60})"(?:(?!^ *\d+\) ).)*?type="Foreground"', out, re.M | re.S)
    return sorted({n for n in found if n.isprintable() and n not in ("Finder", "Freefall")})


_CLOSE_OTHERS = re.compile(
    r"\b(?:close|quit)\b[^.?!]*\b(?:(?:other|remaining|all|every|rest of (?:the|my))\s+(?:\w+\s+)?(?:apps?|applications?)|everything else)\b", re.I
)


def others_hint(request) -> str | None:
    """What is open, for "close the other apps": the screen shows only the front."""
    if not _CLOSE_OTHERS.search(request) or not (names := open_now()):
        return None
    return (
        f"Apps open now: {', '.join(names)}. To close the other apps, keep the ones the user named (and the one in "
        'front when they named none), then for each of the rest write open "Name" and press cmd+q. Each quit asks the user first. '
        "Do not ask which apps to close."
    )


def _index(names):
    """A collision blocks both the alias and the spelling fallback."""
    index = {}
    for name in names:
        key = _plain(name)
        index[key] = name if index.get(key, name) == name else None
    for alias, target in _ALIASES.items():
        installed_name = index.get(_plain(target))
        if installed_name and installed_name.casefold() == target.casefold():
            index.setdefault(alias, installed_name)
    return index


def resolve(heard, names, *, spelling=True, spoken=True) -> str | None:
    """Typed names need a literal match. Quitting and planner hints skip spelling."""
    if not spoken:
        return next((n for n in names if n.casefold() == heard.casefold()), None)
    key = _plain(heard)
    if not key:
        return None
    names = set(names)
    index = _index(names)
    if key in index:
        return index[key]
    if _CHATGPT.fullmatch(key) and index.get("chatgpt"):
        return index["chatgpt"]
    if not spelling or sum(c.isalpha() for c in key) < 4:
        return None
    limit = 1 if len(key) <= 7 else 2
    # Include names just outside the limit: they can still make a match uncertain.
    ranked = []
    for name in names:
        candidate = _plain(name)
        if abs(len(candidate) - len(key)) <= limit + 1:
            ranked.append((_distance(key, candidate), name))
    ranked.sort()
    if not ranked or ranked[0][0] > limit:
        sound = _consonants(key)
        alike = [n for n in names if _consonants(_plain(n)) == sound] if len(sound) >= 5 else []
        return alike[0] if len(alike) == 1 else None
    distance, name = ranked[0]
    if len(ranked) > 1 and ranked[1][0] < distance + 2:
        return None
    return name if _plain(name).startswith(key[0]) else None


def hint(request, names):
    """Only the matching name goes into context. Leave literal content alone."""
    if not names:
        return None
    prefix = re.split(
        r"""["'“”‘’/~:]|\b(?:type|dictate|find|search|google\s+for|ask)\b""", request, maxsplit=1, flags=re.I
    )[0]
    index = _index(names)
    words = prefix.split()
    i = 0
    while i < len(words):
        for size in range(min(3, len(words) - i), 0, -1):
            heard = " ".join(words[i : i + size]).strip(".,!?")
            if not re.fullmatch(r"[\w -]{1,60}", heard):
                continue
            key = _plain(heard)
            if key not in index and _CHATGPT.fullmatch(key) and index.get("chatgpt"):
                key = "chatgpt"
            if key in index and key not in _WORDS:
                name = index[key]
                folder = i + size < len(words) and words[i + size].lower().rstrip(".,!?") == "folder"
                if name and name.casefold() != heard.casefold() and not folder:
                    return f'"{heard}" probably means the installed app {name}.'
                i += size
                break
        else:
            i += 1
    return None



def meant(text: str, names=None) -> list[str]:
    """The apps on this computer whose name is in `text` or sounds like a word
    of it: "nodes" is Notes, "cloud" is Claude. A hint for the model, which
    sees the screen. It is told only these, never the whole list."""
    names = installed() if names is None else names
    split = {n: re.findall(r"[a-z0-9]+", n.lower()) for n in names}
    words = re.findall(r"[a-z0-9]+", re.sub(r"[\"“”][^\"“”]*[\"“”]", " ", text).lower())  # not a text to type
    whole = {*words, *(a + b for a, b in zip(words, words[1:]))}
    sounds = {k for w in whole if len(k := sound(w)) >= 3}
    said, like = [], []
    for name, parts in split.items():
        # "Chrome" is enough for Google Chrome, "code" is not for one of three.
        own = [p for i, p in enumerate(parts) if len(p) >= 4 and sum(p in other for other in split.values()) <= (1 if i else 2)]
        if parts and (all(p in words for p in parts) or "".join(parts) in whole or any(p in words for p in own)):
            said.append(name)
        elif sound(name) in sounds:
            like.append(name)
    return [*said, *like][:6]
