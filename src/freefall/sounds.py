"""Known commands by how they sound: "Goto class", "Step in tool", "Next, Deb".

Speech-to-text writes accents and short commands almost right. The whole
request is compared with the commands that make sense in the app in front, by
spelling and by consonant sounds. Only a close, clear winner runs, and never
one that closes, cuts, commits or pushes: those must be heard exactly. A near
miss becomes a hint for the model.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from functools import lru_cache

from . import shortcuts

# Said to a local Whisper before it reads a short request again. No numbers and
# nothing that closes: on plain noise it can repeat a phrase from here.
_LISTEN_IDE = (
    " Open IntelliJ. Open VS Code. Open Claude. Next tab. Previous tab. Run the app. Debug. Find usages. Step over. "
    "Step into. Step out. Commit. Push. Undo. Redo. Rename. Save. Add a breakpoint. Open a class."
)
_LISTEN = (
    " Open Chrome. Open IntelliJ. Open Claude chat. Open YouTube. Open Gmail. Open WhatsApp. New tab. Next tab. "
    "Previous tab. Last tab. Third tab. Reopen the last tab. Scroll down. Paste. Undo. Redo. Save. Mute. Unmute."
)
RUN, HINT, LEAD, LIKELY = 0.80, 0.62, 0.05, 0.60
# Heard almost right is not enough for these.
_EXACT = re.compile(r"\b(?:close|quit|cut|commit|push|delete|remove|stop|replace|print|save|minimi[sz]e|hide|paste|mute|resume|run|debug)\b")
# "No refresh" is not "refresh".
_NOT = re.compile(r"\b(?:no|not|don|dont|do not|never|nope|cancel|wait|without|stop)\b")
_GENERAL = (
    "undo|redo|copy|paste|select all|save|new tab|next tab|previous tab|scroll down|scroll up|scroll down a little|"
    "scroll up a little|page down|page up|zoom in|zoom out|volume up|volume down|take a screenshot|"
    "show all windows|next window|switch window"
).split("|")
_BROWSER = ("go back|go forward|refresh|reload|find|new window|last tab|open developer tools|hard refresh|"
            "first tab|second tab|third tab|fourth tab|fifth tab|scroll to the top|scroll to the bottom").split("|")
_JOINED = (
    (re.compile(r"^[\s–—-]+"), ""),
    (re.compile(r"\bgoto\b", re.I), "go to"),
    (re.compile(r"\bbreak points?\b", re.I), "breakpoint"),
    (re.compile(r"\bre[ -](do|name|format|factor|fresh|load|sume)\b", re.I), r"re\1"),
    (re.compile(r"\bun[ -](do|comment|mute)\b", re.I), r"un\1"),
    (re.compile(r"\bscreen shot\b", re.I), "screenshot"),
    (re.compile(r"\bdev ?tools\b", re.I), "dev tools"),
    (re.compile(r"^(?:jit|get|gate) ?pull?\b", re.I), "git pull"),
    (re.compile(r"\b(?:vis|vs|v s) ?(?:code|cord)\b", re.I), "VS Code"),
    (re.compile(r"\bwhat'?s app\b", re.I), "WhatsApp"),
    (re.compile(r"\bbook mark\b", re.I), "bookmark"),
    (re.compile(r"\bfull ?screen\b", re.I), "full screen"),
)
_CONTENT = re.compile(r"\b(?:type|dictate|ask|tell|search|google|look up|write|say)\b|://|\w\.\w", re.I)
_CLASS = {c: n for n, cs in enumerate(("bfpvw", "cgjkqsxz", "dt", "l", "mn", "r"), 1) for c in cs}


def joined(request: str) -> str:
    """Words speech-to-text joins or splits, as the commands write them."""
    if len(request) > 60 or any(q in request for q in "\"“”‘") or _CONTENT.search(request):
        return request  # the words may be content
    request = request.replace("’", "'")
    for pattern, to in _JOINED:
        request = pattern.sub(to, request)
    return request


@lru_cache(maxsize=1024)
def _letters(text: str) -> str:
    return "".join(re.findall(r"[a-z0-9]+", text.lower()))


@lru_cache(maxsize=1024)
def _sound(text: str) -> str:
    out = [_CLASS.get(c, 0) for c in _letters(text)]
    return "".join(str(c) for i, c in enumerate(out) if c and (i == 0 or c != out[i - 1]))


def alike(a: str, b: str, least: float = 0.0) -> float:
    """0 to 1; 0.0 at once when it cannot reach `least`."""
    spelling = SequenceMatcher(None, _letters(a), _letters(b))
    # Cheap upper bounds first; the full comparison is only for what is close.
    if 0.55 * spelling.real_quick_ratio() + 0.45 < least or 0.55 * (most := spelling.quick_ratio()) + 0.45 < least:
        return 0.0
    sound = SequenceMatcher(None, _sound(a), _sound(b))
    if 0.55 * most + 0.45 * sound.quick_ratio() < least:
        return 0.0
    spelled = spelling.ratio()
    if 0.55 * spelled + 0.45 < least:
        return 0.0
    return 0.55 * spelled + 0.45 * sound.ratio()


def closest(request: str, app: str | None, browser: bool) -> tuple[str, float, bool] | None:
    """(command, likeness, clear winner) among what makes sense in `app`."""
    said = " ".join(re.findall(r"[a-z0-9]+", request.lower()))
    if not 3 <= len(said) <= 40 or len(said.split()) > 6 or _NOT.search(said):
        return None
    phrases = {p: p for p in _GENERAL + (_BROWSER if browser else [])}
    phrases |= {p: keys for p, keys in shortcuts.phrases(app, browser).items() if "control" not in keys[:1] or "cmd" in keys}
    scored = sorted(((alike(said, p, HINT - LEAD), p) for p in phrases), reverse=True)
    best, phrase = scored[0]
    rival = next((s for s, p in scored[1:] if phrases[p] != phrases[phrase]), 0.0)
    return phrase, best, best - rival >= LEAD


def command(request: str, app: str | None, browser: bool) -> str | None:
    """The command to run instead of what was heard, or None."""
    found = closest(request, app, browser)
    if not found or not found[2] or found[1] < RUN or _EXACT.search(found[0]) or len(found[0].split()) < 2:
        return None
    said, want = shortcuts.words(request).split(), found[0].split()
    if re.search(r"\b(?:one|two|three|four|five|six|seven|eight|nine|ten|\d+)\b", " ".join(set(said) - set(want))):
        return None  # "comment out line one" is not "comment out line"
    if len(said) < len(want) and set(said) < set(want):
        return None  # "move the line" does not say which way
    if len(said) == len(want):
        # Word by word: "next step" is not "next desktop".
        good = all(alike(a, b) >= 0.59 for a, b in zip(said, want))
    else:
        good = SequenceMatcher(None, "".join(said), "".join(want)).ratio() >= 0.88
    return found[0] if good else None


def hint(request: str, app: str | None, browser: bool) -> str | None:
    """For the model, which can weigh it against the screen."""
    found = closest(request, app, browser)
    if not found or found[1] < HINT:
        return None
    return f'If the request makes no sense as written, speech-to-text may have misheard the command "{found[0]}".'


_NEVER = re.compile(r"\b(?:close|quit|cut|commit|push|delete|remove|stop|replace|print|hide|minimi[sz]e|cancel|control|paste)\b")
_OPENS = ("open", "go to", "switch to", "show", "close", "quit")
_KNOWN = ("notes", "chrome", "intellij", "claude", "terminal", "whatsapp", "vs code", "photos", "spotify", "slack",
          "mail", "calendar", "finder", "settings", "youtube", "gmail")


def likely(said: str, app: str | None, browser: bool, n: int = 8) -> list[str]:
    """The `n` commands spelled or sounding most like `said`, for a speech
    model to weigh against the sound itself. None for words that carry content
    ("Tell Sam to run the app.") or resemble no command."""
    if _CONTENT.search(said):
        return []
    phrases = {*_GENERAL, *(_BROWSER if browser else ()), *shortcuts.phrases(app, browser)}
    phrases |= {p.strip().lower() for p in listen_for(app).split(".") if p.strip()}
    phrases |= {f"{verb} {name}" for verb in _OPENS for name in _KNOWN}
    phrases |= {f"{way} the volume" for way in ("lower", "decrease", "raise", "increase", "turn up", "turn down")}
    if shortcuts.is_ide(app):
        phrases |= {"find a class", "search for a class", "search for a file", "open a file", "run the current test"}
    phrases |= {f"scroll {way} {how}" for way in ("up", "down") for how in ("slowly", "one page")}
    ranked = sorted(((alike(said, p), p) for p in phrases), key=lambda row: (-row[0], row[1]))[:n]
    return [p for _, p in ranked] if ranked[0][0] >= LIKELY else []


def may_guess(phrase: str, said: str = "") -> bool:
    """One word alone sounds like too many others, what closes, cuts or sends
    must be heard, and "Open OrderService class" is not "Open class"."""
    return len(said.split()) <= len(phrase.split()) + 1 and len(phrase.split()) > 1 and not _NEVER.search(phrase.lower())


def listen_for(app: str | None) -> str:
    """The commands to have in mind while listening in this app."""
    return _LISTEN_IDE if app and shortcuts.is_ide(app) else _LISTEN
