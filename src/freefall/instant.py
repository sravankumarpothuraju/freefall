"""Instant commands: a small English grammar matched before any model call.

    open <app or folder>       -> open "<name>"
    scroll up|down [N]         -> scroll X Y 0 DY   (N notches of 3 lines, default 3)
    scroll down a [full] page | page down | scroll up 2 pages | half a page
                               -> scroll X Y 0 DY   (a page is 85% of the frame height)
    next tab | previous tab    -> press control+tab | press control+shift+tab
    zoom in | zoom out         -> press cmd+= | press cmd+-   (ctrl on Windows and Linux)
    find | open the find bar | go back | go forward | reload | new tab | undo
    (and Spanish: buscar en esta página, atrás, adelante, recargar, nueva pestaña, deshacer)
                               -> press cmd+f | cmd+[ | cmd+] | cmd+r | cmd+t | cmd+z
                                  (ctrl+f, alt+left, alt+right, ctrl+r, ctrl+t, ctrl+z off macOS)
                                  all but undo only in a known browser (is_browser)
    press <key chord>          -> press <chord>
    click | double click | right click   -> at the pointer
    type <text>                -> type "<text>"
    ask Claude | ask Claude X  -> open "https://claude.ai/new?q=..."
                                  (alone: about the last request that failed)
    google X | search google (or the web) for X | search for X on google
    open Calculator and type 25 times 4 | calculate 25 times 4
                               -> open "Calculator", clear it, type "25*4="
                                  (macOS; plain arithmetic only, sums.py)
    X on the left and Y on the right | X and Y side by side
                               -> open each app and give it that half of the screen (macOS)
    open <browser> and search for X
                               -> open "https://www.google.com/search?q=X"
                                  (a named browser must be the default one)
    again | a little more      -> within 15 s of a scroll: the same scroll
                                  (a little more: half of it)
    another page | one more page -> the same scroll again within 15 s, else one page down

A match becomes ordinary command lines. The session runs them through the
safety gate and its mode (dry-run, background, drive) exactly like lines a
model wrote. Anything else, including a phrase that only looks like one of
these ("open the settings and turn on dark mode", "type a reply to Anna"),
returns None and goes to the model as before. No model, network or key is
needed for a match.
"""

from __future__ import annotations

import math
import re
import sys
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import quote_plus

from . import apps
from .act.keys import parse_combo
from .platforms import resolve_platform
from .commands import MAX_TYPE_CHARS, quote
from .commands import MAX_OPEN_CHARS as MAX_LINK_CHARS
from .open_links import instant_link, link_error
from .side_by_side import LEFT, RIGHT, match_side_by_side, missing_right
from .sums import match_sum

REPEAT_WINDOW_S = 15.0
NOTCH_PX = 120  # one scroll notch: 3 lines of 40 px in screenshot space
DEFAULT_NOTCHES = 3
MAX_NOTCHES = 30
MAX_OPEN_CHARS = 60
PAGE_FRACTION = 0.85  # a page: this much of the frame height, so a little context stays
MAX_PAGES = 10

# Words that make a phrase a task for the model rather than an instant command.
_TASKY = re.compile(
    r"\b(and|then|in|into|on|onto|to|with|for|from|at|about|after|before|until|so|that|which|if)\b|[,;:!?]", re.I
)
_ARTICLE = re.compile(r"^(a|an|the|my|some|this|that|new)\b", re.I)
_OPEN_NAME = re.compile(r"^[\w .'&+~/-]+$")
_POLITE = re.compile(r"^(?:please\s+|hey\s+freefall[,\s]+|freefall[,\s]+|can you\s+|could you\s+)+", re.I)
# For trailing words (also app, folder and key below), match only the last
# separator and strip the rest. On a miss, \s+ retries at every space in a run.
_PLEASE_SUFFIX = re.compile(r"\splease[.!]*$", re.I)
_SCROLL = re.compile(
    r"^scroll\s+(up|down)(?:\s+(?:by\s+)?(\d{1,3})(?:\s+(?:times|notches|steps|lines))?|\s+(a\s+(?:little\s+)?bit|a\s+little|a\s+lot|more))?$",
    re.I,
)
_NUM = {"a": 1, "one": 1, "1": 1, "two": 2, "three": 3, "four": 4, "five": 5}
_PAGE_SCROLL = re.compile(
    r"^(?:scroll|go|move)\s+(up|down)\s+(?:by\s+)?"
    r"(?:(half)\s+(?:a\s+|of\s+a\s+)?|(a|one|two|three|four|five|\d{1,2})\s+(?:full\s+|whole\s+|entire\s+)?)"
    r"(?:page|screen)s?$",
    re.I,
)
_PAGE_KEY = re.compile(r"^page\s+(up|down)$", re.I)
_ANOTHER_PAGE = re.compile(r"^(?:another|one\s+more|next)\s+(?:full\s+)?(?:page|screen)$|^another(?:\s+one)?$", re.I)
_TAB = re.compile(r"^(?:(?:go|switch)\s+to\s+)?(?:the\s+)?(next|previous|prev)\s+tab$", re.I)
_ZOOM = re.compile(r"^zoom\s+(in|out)$", re.I)
_CLICK = re.compile(r"^(?:(double|right)[\s-]+)?click(?:\s+(?:here|there|it|that))?$", re.I)
# Common app shortcuts, English and Spanish, by exact phrasing only: anything
# longer ("find Jev on this page", "go back to the inbox") goes to the model.
# Each is one key chord, so nothing is typed and no text field is involved.
_SHORTCUT_PHRASES = {
    "find": (
        r"find|find\s+(?:on|in)\s+(?:this\s+|the\s+)?page|(?:open|show)\s+(?:the\s+)?find(?:\s+bar)?"
        r"|search\s+(?:on\s+)?(?:this|the)\s+page"
        r"|abr[ea]\s+(?:la\s+)?barra\s+de\s+b[uú]squeda|buscar\s+en\s+(?:la|esta)\s+p[aá]gina"
    ),
    "back": r"(?:go\s+)?back|go\s+back\s+a\s+page|(?:ir\s+)?atr[aá]s|vuelve\s+atr[aá]s|volver(?:\s+atr[aá]s)?|regresar",
    "forward": r"go\s+forward|(?:ir\s+)?adelante|avanzar",  # a bare "forward" could mean an email
    "reload": (
        r"(?:reload|refresh)(?:\s+(?:the|this)\s+page)?"
        r"|(?:recarga|recargar|actualiza|actualizar)(?:\s+(?:la|esta)\s+p[aá]gina)?"
    ),
    "new_tab": r"(?:open\s+)?(?:a\s+)?new\s+tab|(?:abr[ea]\s+)?(?:una\s+)?nueva\s+pesta[nñ]a",
    "undo": r"undo(?:\s+(?:that|it|this))?|deshac(?:er|e)(?:\s+eso)?",
}
_SHORTCUT = re.compile("^(?:" + "|".join(f"(?P<{name}>{rx})" for name, rx in _SHORTCUT_PHRASES.items()) + ")$", re.I)
# These keys mean something else outside a browser: cmd+r is Run in Xcode and
# Reply in Mail, cmd+[ outdents in code editors, cmd+t opens the Fonts panel
# in Mail, cmd+f finds in the source, not on a page. They run locally only
# when the app input goes to is a known browser; anywhere else (or when the
# brain does not know the app) the phrase goes to the model. Undo is global.
BROWSER_ONLY = frozenset({"find", "back", "forward", "reload", "new_tab"})
# Browser app names as the clients report them (macOS localizedName, the
# Windows and Linux target's name), lowercased, without ".exe".
_BROWSER_NAMES = frozenset(
    {
        "chrome",
        "msedge",
        "edge",
        "arc",
        "orion",
        "zen",
        "zen browser",
        "duckduckgo",
        "librewolf",
        "tor browser",
        "mullvad browser",
        "waterfox",
        "floorp",
        "vivaldi",
        "sigmaos",
        "dia",
        "comet",
        "thorium",
        "yandex",
        "whale",
        "naver whale",
        "epiphany",
        "gnome web",
        "konqueror",
    }
)
# Families with channels and editions: "Google Chrome Canary", "Firefox
# Developer Edition", "Safari Technology Preview", "Microsoft Edge Beta".
_BROWSER_FAMILY = re.compile(
    r"^(?:google\s+chrome|chromium|microsoft\s+edge|mozilla\s+firefox|firefox|safari|brave(?:\s+browser)?|opera)"
    r"(?:\s.*)?$"
)


def is_browser(app: str | None) -> bool:
    """True when `app` (a reported or target app name) is a known web browser."""
    if not isinstance(app, str):
        return False
    name = re.sub(r"\.exe$", "", app.strip().lower()).strip()
    return name in _BROWSER_NAMES or bool(_BROWSER_FAMILY.match(name))


_WEB = r"(?:google|the web|the internet|online)"
_SEARCHES = tuple(
    re.compile(p, re.I)
    for p in (
        rf"(?:(?:open|go to|use)\s+(?P<browser>[\w ]{{2,30}}?)\s+and\s+)search(?:\s+(?:on\s+)?{_WEB})?\s+for\s+(?P<q>.+)",
        rf"search\s+(?:on\s+)?{_WEB}\s+for\s+(?P<q>.+)",
        r"google\s+(?P<q>.+)",
        rf"search\s+for\s+(?P<q>.+?)\s+(?:on\s+(?:google|the web|the internet)|online)",
    )
)
# More steps after the search, or a search inside a site: for the model.
_MORE_STEPS = re.compile(
    r"\b(and|then|after|before|click|open|send|email|"
    r"(?:on|in) (?:youtube|amazon|gmail|github|reddit|maps|wikipedia|images|this|my))\b|[,;:!\n]",
    re.I,
)
MAX_SEARCH_CHARS = 120


def _browser_key(name: str | None) -> str:
    """ "Google Chrome", "chrome", "/Applications/Google Chrome.app" -> "chrome"."""
    n = re.sub(r"\.app/?$", "", (name or "").strip().lower()).rpartition("/")[2]
    return re.sub(r"^(?:the|google|microsoft|mozilla)\s+|\s+browser$", "", n)


def web_search(request: str, default_browser: Callable[[], str | None] | None = None) -> str | None:
    """The Google results address for a plain web search, else None. One step:
    no address bar, and no Return that could send something elsewhere. Links
    open in the default browser, so another named browser goes to the model."""
    s = " ".join(request.split()).rstrip(" .")
    m = next((m for p in _SEARCHES if (m := p.fullmatch(s))), None)
    if m is None:
        return None
    q = m["q"].strip()
    words = q.removesuffix("?").rstrip()
    first = words.split()[0].lower() if words else ""
    if not words or len(q) > MAX_SEARCH_CHARS or not q.isprintable() or _MORE_STEPS.search(words):
        return None
    if first in {"chrome", "maps", "docs", "drive", "sheets", "calendar", "it", "this", "that"} and len(q.split()) < 3:
        return None  # "google maps": an app or site, or something on screen
    if browser := m.groupdict().get("browser"):
        # Only asked when a browser is named: looking it up takes a moment.
        key = _browser_key(browser)
        if key != "google" and (default_browser is None or key != _browser_key(default_browser())):
            return None
    return "https://www.google.com/search?q=" + quote_plus(q)


CLAUDE = "https://claude.ai/new"
# Speech-to-text also writes the name as "Claud", "Clawed" or "Cloud".
_ASK_CLAUDE = re.compile(
    r"ask\s+(?:claude|claud|clawed|cloud)(?:\s+(?:for\s+(?:help|ideas|suggestions)|about\s+(?:it|this|that)|instead))?",
    re.I,
)
_ASK_CLAUDE_TOPIC = re.compile(
    r"ask\s+(?:claude|claud|clawed|clod)(?:\s+chat\s+app\b|\s+(?:chat|app)(?=\s*[,:?.]))?\s*[,:?.]?\s+"
    r"(?:(?:using|in|on)\s+(?:the\s+)?(?:claude|claud)\s+(?:chat|app)\s*,?\s+)?(?P<q>.+)",
    re.I,
)


def ask_claude(request: str, failed: tuple[str, str] | None = None) -> str | None:
    """The Claude address with a question filled in, else None. "Ask Claude"
    alone takes the user's last request that failed, as (request, reason).
    Only these words send anything: a failure never opens it by itself."""
    s = " ".join(request.split()).rstrip(" .!")
    if _ASK_CLAUDE.fullmatch(s):
        if failed is None:
            return CLAUDE
        what, why = (" ".join(t.split()).rstrip(" .") for t in failed)
        ask = f'My Mac voice assistant could not do "{what[:70]}". How can I do it?'
        # The reason in as many whole words as the address has room for.
        words = why.split()
        while words:
            longer = f'My Mac voice assistant could not do "{what[:70]}": {" ".join(words)}. How can I do it?'
            if len(CLAUDE + "?q=" + quote_plus(longer)) <= MAX_LINK_CHARS:
                ask = longer
                break
            words.pop()
        return CLAUDE + "?q=" + quote_plus(ask)
    m = _ASK_CLAUDE_TOPIC.fullmatch(s)
    if m is None or not m["q"].isprintable():
        return None
    return CLAUDE + "?q=" + quote_plus(m["q"])


def default_browser() -> str | None:
    """This Mac's default browser (its path); None elsewhere or when unknown."""
    if sys.platform != "darwin":
        return None
    try:
        from AppKit import NSWorkspace
        from Foundation import NSURL

        url = NSWorkspace.sharedWorkspace().URLForApplicationToOpenURL_(NSURL.URLWithString_("https://example.com"))
        return str(url.path()) if url else None
    except Exception:
        return None


def _shortcut_keys(name: str, platform: str | None) -> tuple[str, ...]:
    mac = resolve_platform(platform) == "macos"
    if name == "back":
        return ("cmd", "[") if mac else ("alt", "left")
    if name == "forward":
        return ("cmd", "]") if mac else ("alt", "right")
    key = {"find": "f", "reload": "r", "new_tab": "t", "undo": "z"}[name]
    return ("cmd" if mac else "control", key)


_REPEAT = re.compile(
    r"^(?:(again|once\s+more|one\s+more\s+time|keep\s+going|keep\s+scrolling|scroll\s+more|more)"
    r"|((?:a\s+)?(?:little|tiny|bit|wee)(?:\s+bit)?\s+more))$",
    re.I,
)


class InstantError(ValueError):
    """A matched command that cannot run here; the message is for the user."""


@dataclass(frozen=True)
class Intent:
    kind: str  # open | pair | quit | ask | scroll | press | click | type | repeat | sum | tile
    text: str = ""  # open: the name; type: the text; sum: the keys
    keys: tuple[str, ...] = ()  # press: the chord; tile: the left and the right app
    dx: int = 0
    dy: int = 0
    button: str = "left"
    count: int = 1
    scale: float = 1.0  # repeat: 1 = again, 0.5 = a little more
    pages: float = 0.0  # scroll: signed pages (down > 0); plan() turns it into pixels of the frame
    heard: str = ""  # original app name for the history note


def _quoted(s: str) -> str | None:
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'“":
        return s[1:-1]
    if len(s) >= 2 and s[0] == "“" and s[-1] == "”":
        return s[1:-1]
    return None


def _app_command(verb, rest, names, spoken):
    parts = re.split(r"\s+and\s+", rest, flags=re.I)
    closing = verb in ("close", "quit")
    if len(parts) == 2 and verb != "quit":
        second = re.match(r"open\s+", parts[1], re.I)
        if second:
            parts[1] = parts[1][second.end():]
        elif closing:
            return None
    elif len(parts) != 1 or not closing:
        return None
    resolved = []
    for i, part in enumerate(parts):
        if not _plain_app(part):
            return None
        name = apps.resolve(part, names, spoken=spoken, spelling=not (closing and i == 0))
        if not name or name.lower() in apps.FOLDERS:
            return None
        resolved.append(name)
    if closing and resolved[0].lower() in {"freefall", "finder"}:
        return None
    return Intent("quit" if closing else "pair", keys=tuple(resolved))


def _plain_app(text):
    return (
        _app_name(text) and not _TASKY.search(text)
        and not re.search(r"\b(?:open|close|quit|it|this|tab|window|type|search|find|ask)\b", text, re.I)
    )


def _app_name(text):
    return (
        len(text) <= MAX_OPEN_CHARS and re.fullmatch(r"[\w &+-]+", text)
        and text.lower() not in apps.FOLDERS and not text.lower().endswith(" folder")
    )


def match(
    text: str,
    *,
    names: tuple[str, ...] = (),
    spoken: bool = False,
    drive: bool = False,
    pending_left: str | None = None,
    last_scroll: tuple[float, int, int] | None = None,
    now: float | None = None,
    platform: str | None = None,
    app: str | None = None,
    browser: Callable[[], str | None] | None = None,
    failed: tuple[str, str] | None = None,
) -> Intent | None:
    """The instant command `text` asks for, or None (send it to the model).

    `last_scroll` is (time, dx, dy) of the last scroll that ran in this
    session; "again" and "a little more" match only within 15 s of it.
    `platform` (session.create; None: the brain's own OS): zoom uses ctrl off macOS.
    `app` is the app input goes to (the target app, else the frontmost app
    the client reports; None: unknown). Find, back, forward, reload and new
    tab match only when it is a known browser (BROWSER_ONLY).
    `browser` looks up the default browser (web_search); None: unknown.
    `failed` is the last request that failed and why (ask_claude).
    """
    if not isinstance(text, str) or "\n" in text.strip() or len(text) > MAX_TYPE_CHARS + 16:
        return None
    # Do this before stripping sentence punctuation: a final dot or ! may
    # belong to the address. Keep multi-part requests on the planner path.
    request = _POLITE.sub("", text.strip())
    if please := _PLEASE_SUFFIX.search(request):
        request = request[: please.start()].rstrip().removesuffix(",")
    if link := ask_claude(request, failed) or web_search(request, browser):
        return Intent("open", text=link)
    mac = resolve_platform(platform) == "macos"
    if mac and (keys := match_sum(request)):
        return Intent("sum", text=keys)
    if mac and (pair := match_side_by_side(request, names if spoken else ())):
        return Intent("tile", keys=pair)
    if match_open := re.fullmatch(r"open\s+(.+)", request, re.I):
        rest = match_open[1]
        quoted = _quoted(rest)
        if quoted is not None or not any(c.isspace() for c in rest):
            link = instant_link(quoted or rest)
            # A dictated sentence ends in a full stop: "Open Amazon.com."
            # Retry an unquoted bare name without one trailing period, and
            # keep the result only when it is an https link to a host with a
            # real TLD. Quoted addresses and anything with a path, query or
            # fragment keep the period, which may belong to the address.
            # App names win: "Notes." and "Safari.app." are no host, so they
            # stay app names below. The retry runs before accepting a
            # scheme-like reading ("example.org:8443." reads as a scheme).
            if (
                quoted is None
                and rest.endswith(".")
                and not any(c in rest for c in "/#?")
                and (link is None or not link.startswith("https://"))
            ):
                retry = instant_link(rest[:-1])
                if retry is not None and retry.startswith("https://"):
                    link = retry
            if link:
                return Intent("open", text=link)
    s = request.replace("’", "'").rstrip(" .!").strip()
    if not s:
        return None
    low = s.lower()
    # Split the verb on any whitespace run, not just a literal space: pasted
    # or dictated text may carry a tab or nonbreaking space after the verb
    # ("press\tcmd+t"), which must not send the command to the model (#422).
    verb_match = re.match(r"^(\S+)(?:\s+(.*))?$", s, re.S)
    if verb_match is None:
        return None
    verb = verb_match.group(1).lower()
    rest = (verb_match.group(2) or "").strip()

    if mac and drive:
        if low in {"volume up", "turn the volume up", "louder", "volume down", "quieter"}:
            key = "volumedown" if low in {"volume down", "quieter"} else "volumeup"
            return Intent("press", keys=(key,), count=2)
        if names and len(s) <= 160:
            if pending_left and spoken and _plain_app(s):
                right = apps.resolve(s, names)
                if right and right != pending_left and pending_left in names:
                    return Intent("tile", keys=(pending_left, right))
            if left := missing_right(s, names, spoken):
                return Intent("ask", text=left)
            if verb in {"open", "close", "quit"} and rest:
                if intent := _app_command(verb, rest, names, spoken):
                    return intent

    # Quoted words are text to act on, never a shortcut ("search 'undo'").
    if not any(q in s for q in "\"'“”‘«»"):
        # Dictation and some keyboards send decomposed accents ("atra" plus a
        # combining acute), which the phrases below never match. Normalise
        # only this copy: the text that gets typed must stay as it was sent.
        m = _SHORTCUT.match(unicodedata.normalize("NFC", low).lstrip("¡¿").strip())
        if m and m.lastgroup:
            if m.lastgroup in BROWSER_ONLY and not is_browser(app):
                # Not here, and not as anything else either: "open the find
                # bar" must not become `open "find bar"`.
                return None
            return Intent("press", keys=_shortcut_keys(m.lastgroup, platform))

    if verb == "type" and rest:
        q = _quoted(rest)
        if q is not None:
            body = q
        else:
            # Unquoted: literal text only when it does not read like a task
            # ("type a reply to Anna" goes to the model; quote it to type it).
            body = rest
            if _ARTICLE.match(body) or _TASKY.search(body):
                return None
        if not body or len(body) > MAX_TYPE_CHARS or "\n" in body or not body.isprintable():
            return None
        return Intent("type", text=body)

    if verb == "open" and rest:
        name = re.sub(r"^(the|my)\s+", "", rest, flags=re.I).strip()
        heard = name
        name = re.sub(r"\s(app|application)$", "", name, flags=re.I).strip()
        name = re.sub(r"\sfolder$", "", name, flags=re.I).strip()
        if (
            not name
            or len(name) > MAX_OPEN_CHARS
            or len(name.split()) > 4
            or not _OPEN_NAME.match(name)
            or _ARTICLE.match(name)
            or _TASKY.search(name)
            or name.lower() in {"tab", "window", "it", "this", "that", "up", "a new tab", "new tab"}
        ):
            return None
        if mac and spoken and _app_name(rest) and _app_name(name):
            target = apps.resolve(heard, names, spelling=False) if heard != name else None
            target = target or apps.resolve(name, names)
            if target:
                return Intent("open", text=target, heard=heard if heard.lower() != target.lower() else "")
        return Intent("open", text=name)

    m = _SCROLL.match(low)
    if m:
        sign = 1 if m.group(1) == "down" else -1
        notches = DEFAULT_NOTCHES
        if m.group(2):
            notches = int(m.group(2))
            if not 1 <= notches <= MAX_NOTCHES:
                return None
        elif m.group(3):
            word = m.group(3)
            notches = 8 if "lot" in word else DEFAULT_NOTCHES if word == "more" else 1
        return Intent("scroll", dy=sign * notches * NOTCH_PX)

    m = _PAGE_SCROLL.match(low)
    if m:
        sign = 1 if m.group(1) == "down" else -1
        if m.group(2):
            return Intent("scroll", pages=sign * 0.5)
        n = _NUM.get(m.group(3)) or int(m.group(3))
        if not 1 <= n <= MAX_PAGES:
            return None
        return Intent("scroll", pages=float(sign * n))

    m = _PAGE_KEY.match(low)
    if m:
        return Intent("scroll", pages=1.0 if m.group(1) == "down" else -1.0)

    if _ANOTHER_PAGE.match(low):
        if last_scroll is not None and now is not None:
            t, dx, dy = last_scroll
            if 0 <= now - t <= REPEAT_WINDOW_S and (dx or dy):
                return Intent("repeat", dx=dx, dy=dy)
        if low.startswith("another") and "page" not in low and "screen" not in low:
            return None  # a bare "another" means nothing without a scroll just before
        return Intent("scroll", pages=1.0)

    m = _TAB.match(low)
    if m:
        keys = ("control", "tab") if m.group(1) == "next" else ("control", "shift", "tab")
        return Intent("press", keys=keys)

    m = _ZOOM.match(low)
    if m:
        shortcut = "cmd" if resolve_platform(platform) == "macos" else "control"  # ctrl on Windows and Linux
        return Intent("press", keys=(shortcut, "=") if m.group(1) == "in" else (shortcut, "-"))

    if verb == "press" and rest:
        chord = re.sub(r"^(the\s+)", "", rest, flags=re.I)
        chord = re.sub(r"\s(key|keys)$", "", chord, flags=re.I).strip()
        words = chord.replace("+", " ").split()
        if not words or len(words) > 5:
            return None
        keys = parse_combo("+".join(words))
        if keys is None:
            return None
        return Intent("press", keys=tuple(keys))

    m = _CLICK.match(low)
    if m:
        modifier = m.group(1)
        if modifier == "double":
            return Intent("click", count=2)
        if modifier == "right":
            return Intent("click", button="right")
        return Intent("click")

    m = _REPEAT.match(low)
    if m and last_scroll is not None and now is not None:
        t, dx, dy = last_scroll
        if 0 <= now - t <= REPEAT_WINDOW_S and (dx or dy):
            return Intent("repeat", dx=dx, dy=dy, scale=0.5 if m.group(2) else 1.0)
    return None


def short_pause(text: str, platform: str | None = None) -> bool:
    """Only plain app names. Searches, links and Ask Claude also plan an open."""
    text = text.strip()
    if re.search(
        r"[?…]|\.\.|\.\s|^(?:is|are|do|does|will|why|what|how)\b"
        r"|\b(?:can|could|would|should|or|but|because|press|type|send|delete|search)\b",
        text,
        re.I,
    ):
        return False
    intent = match(text, platform=platform)
    if intent is None or intent.kind not in {"open", "tile"}:
        return False
    names = intent.keys if intent.kind == "tile" else (intent.text,)
    return all(re.fullmatch(r"\w[\w +&’-]*", name) for name in names)


def _scaled(v: int, k: float) -> int:
    """`v` times `k`, at least one 40 px line, same direction."""
    if not v:
        return 0
    return int(math.copysign(max(40, round(abs(v) * k)), v))


def plan(intent: Intent, width: int, height: int, pointer: tuple[int, int] | None = None) -> list[str]:
    """Command lines for `intent` on a frame of `width` x `height` pixels.

    `pointer` is the user's pointer in that frame's pixels, or None when it
    is unknown or outside the frame. Scrolls land at the pointer when known
    (the pointer then does not jump), else at the frame centre. A click
    needs the pointer.
    """
    if width <= 0 or height <= 0:
        raise InstantError("no screen frame yet")
    if pointer is not None and not (0 <= pointer[0] < width and 0 <= pointer[1] < height):
        pointer = None
    x, y = pointer if pointer is not None else (width // 2, height // 2)
    k = intent.kind
    if k == "scroll":
        dy = intent.dy
        if intent.pages:
            dy = int(math.copysign(max(NOTCH_PX, round(abs(intent.pages) * height * PAGE_FRACTION)), intent.pages))
        return [f"scroll {x} {y} {intent.dx} {dy}"]
    if k == "repeat":
        return [f"scroll {x} {y} {_scaled(intent.dx, intent.scale)} {_scaled(intent.dy, intent.scale)}"]
    if k == "press":
        return ["press " + "+".join(intent.keys)] * intent.count
    if k in ("pair", "quit"):
        lines = ["open " + quote(name) for name in intent.keys]
        if k == "quit":
            lines.insert(1, "press cmd+q")
        return lines
    if k == "type":
        return ["type " + quote(intent.text)]
    if k == "sum":
        # Its window needs a moment before it takes keys. Escape clears what
        # is left of the last sum, and a half-typed one needs it twice.
        return ['open "Calculator"', "wait 400", "press escape", "press escape", "type " + quote(intent.text)]
    if k == "tile":
        left, right = intent.keys
        return ["open " + quote(left), LEFT, "open " + quote(right), RIGHT]
    if k == "open":
        if error := link_error(intent.text):
            raise InstantError(error)
        if len(intent.text) > MAX_LINK_CHARS:
            raise InstantError(f"open address exceeds {MAX_LINK_CHARS} characters")
        return ["open " + quote(intent.text)]
    if k == "click":
        if pointer is None:
            raise InstantError(
                "Point at what to click, then hold the talk keys and say “click”: "
                "the pointer is not over the screen Freefall sees."
            )
        if intent.count == 2:
            return [f"double {x} {y}"]
        return [f"click {x} {y}" + (" right" if intent.button == "right" else "")]
    raise InstantError(f"unknown instant command {k!r}")


def pointer_in_frame(gx: float, gy: float, frame, displays: dict) -> tuple[int, int] | None:
    """Global Quartz point -> pixels of `frame`, or None when outside it.

    A cropped frame (target-app capture) carries `region` [x, y, w, h] in
    global points; a whole-display frame maps through its display's origin
    and size from `session.create`.
    """
    if not (isinstance(gx, (int, float)) and isinstance(gy, (int, float)) and math.isfinite(gx) and math.isfinite(gy)):
        return None
    region = frame.meta.get("region")
    if isinstance(region, list) and len(region) == 4 and all(isinstance(v, (int, float)) for v in region):
        ox, oy, w_pt, h_pt = region
    else:
        d = displays.get(frame.meta.get("display"))
        if not d:
            return None
        try:
            ox, oy = float(d["origin"][0]), float(d["origin"][1])
            w_pt, h_pt = float(d["width_pt"]), float(d["height_pt"])
        except (KeyError, IndexError, TypeError, ValueError):
            return None
    if not (w_pt > 0 and h_pt > 0):
        return None
    lx, ly = gx - ox, gy - oy
    if not (0 <= lx < w_pt and 0 <= ly < h_pt):
        return None
    return int(lx * frame.width / w_pt), int(ly * frame.height / h_pt)
