"""Instant commands: a small English grammar matched before any model call.

    open <app or folder>       -> open "<name>"
    hide | minimise <app>      -> open "<name>", press cmd+h | cmd+m (running apps only)
    spoken macOS Drive commands can chain up to three steps (_spoken_match)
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
                                  (spoken Drive searches use the default browser for any browser name)
    save, mute, run, commit, third tab ...  -> one table: shortcuts.py (spoken macOS Drive)
    go to line 42              -> press cmd+l, type "42", press return (in an IDE)
    go to the Gmail tab | what tabs are open  -> Chrome is asked directly (chrome_tabs.py)
    open Claude Code | tell Claude to X | talk to Claude  -> the Claude app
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
from dataclasses import dataclass, replace
from functools import partial
from urllib.parse import quote_plus

from . import apps, chrome_tabs, other_words, shortcuts, sounds
from .act.keys import parse_combo
from .platforms import resolve_platform
from .commands import MAX_TYPE_CHARS, quote
from .commands import MAX_OPEN_CHARS as MAX_LINK_CHARS
from .open_links import instant_link, link_error
from .side_by_side import (
    HIDE_OTHERS, LEFT, NEXT, POSITIONS, RIGHT, is_freefall, match_side_by_side, missing_right,
    arrangement, practice, window_app, window_request, window_size,
)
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
_CODE_TASK = re.compile(
    r"\b(?:and|then|into|onto)\b|^(?:in|on|at|to|here|there)\b|\b(?:in|on|at|to|for|with|about|after|before) (?:the|an?|this|that|my|every|each)\b"
    r"|[,;:!?]", re.I
)
_ARTICLE = re.compile(r"^(a|an|the|my|some|this|that|new)\b", re.I)
_OPEN_NAME = re.compile(r"^[\w .'&+~/-]+$")
_POLITE = re.compile(r"^(?:please\s+|hey\s+freefall[,\s]+|freefall[,\s]+|can you\s+|could you\s+)+", re.I)
# For trailing words (also app, folder and key below), match only the last
# separator and strip the rest. On a miss, \s+ retries at every space in a run.
_PLEASE_SUFFIX = re.compile(r"\splease[.!]*$", re.I)
_SPOKEN_PREFIX = re.compile(
    r"^(?:(?:hey|um|uh|ok(?:ay)?(?:,?\s+so)?|yeah|so(?=,)|no(?=,)|sorry|my bad|actually|please|freefall|"
    r"a|i want (?:you )?to|(?:can|could)\s+you)[,\s]+)+", re.I
)
_SPOKEN_SUFFIX = re.compile(r"\s(?:please|for me|now)[.!?]*$", re.I)
_LITERAL = re.compile(r"^(?:type|dictate|ask|google|look up|search|(?:open|go to|use) .+? and search)\b", re.I)


_SEARCHING = re.compile(r"(?:google|look up|search)\b", re.I)


def _spoken_request(text: str) -> str:
    prefix = _SPOKEN_PREFIX.match(text)
    request = text[prefix.end():] if prefix else text
    if prefix and "you" in prefix[0].lower() and not request.lower().startswith("ask "):
        request = request.removesuffix("?")

    bare = request
    for _ in range(3):  # "for me now, please"
        if not (suffix := _SPOKEN_SUFFIX.search(bare)):
            break
        bare = bare[:suffix.start()].rstrip().removesuffix(",").rstrip()

    # Only strip a suffix outside literal content, e.g. after "on Google".
    if _LITERAL.match(request) or re.search(r"(?:, |\b(?:then|and) )(?:search|look up|google) ", request, re.I):
        if request[len(bare):].startswith(","):
            return bare
        if bare.lower().startswith("search for ") and bare.lower().endswith(" on google"):
            return bare
        if bare.lower().startswith("type ") and _quoted(bare[5:]) is not None:
            return bare
        if _SEARCHING.match(request) and (words := request.rstrip(" .!?")).lower().endswith(" please"):
            return words[:-7].rstrip(" ,")
        return request
    # Keep punctuation that can belong to a URL.
    if bare.lower().startswith("open ") and (any(c in bare for c in "/#:") or "?" in bare[:-1]):
        return bare
    return bare.removesuffix("?")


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
    "close_tab": r"close (?:the |this |current |the current )?tab",
    "reopen_tab": r"reopen (?:the )?(?:last )?(?:closed )?tab",
    "minimize": r"minimi[sz]e (?:(?:the |this )?window|this|it)",
    "fullscreen": r"(?:go |enter )?full ?screen",
    "copy": r"copy(?: this| that| it)?",
    "paste": r"paste(?: this| that| it)?",
    "select_all": r"select all",
}
_SHORTCUT = re.compile("^(?:" + "|".join(f"(?P<{name}>{rx})" for name, rx in _SHORTCUT_PHRASES.items()) + ")$", re.I)
# These keys mean something else outside a browser: cmd+r is Run in Xcode and
# Reply in Mail, cmd+[ outdents in code editors, cmd+t opens the Fonts panel
# in Mail, cmd+f finds in the source, not on a page. They run locally only
# when the app input goes to is a known browser; anywhere else (or when the
# brain does not know the app) the phrase goes to the model. Undo is global.
BROWSER_ONLY = frozenset({"find", "back", "forward", "reload", "new_tab", "close_tab", "reopen_tab"})
_DRIVE_KEYS = {
    "close_tab": ("cmd", "w"),
    "reopen_tab": ("cmd", "shift", "t"),
    "minimize": ("cmd", "m"),
    "fullscreen": ("control", "cmd", "f"),
    "copy": ("cmd", "c"),
    "paste": ("cmd", "v"),
    "select_all": ("cmd", "a"),
}
# The same app verbs apply on their own and after a join. Only "open"
# can also take an unknown name, folder or link.
_APP_VERBS = {
    "open": "open", "close": "close", "quit": "quit", "exit": "quit",
    "switch to": "switch", "go to": "switch", "launch": "switch",
    "start": "switch", "bring up": "switch", "show me": "switch", "take me to": "switch",
    "hide": "hide", "minimize": "minimize", "minimise": "minimize",
}
_APP_PHRASE = re.compile(r"(" + "|".join(_APP_VERBS) + r")\s+(.+)", re.I)
_SITES = {
    "gmail": "https://mail.google.com", "youtube": "https://www.youtube.com", "google": "https://www.google.com",
    "github": "https://github.com", "linkedin": "https://www.linkedin.com", "google maps": "https://maps.google.com",
    "netflix": "https://www.netflix.com", "amazon": "https://www.amazon.com",
}
GMAIL = _SITES["gmail"]
PRACTICE = "https://leetcode.com"
UNREAD = GMAIL + "/mail/u/0/#search/is%3Aunread"
# Requests as shortcuts.words() writes them.
_PLACES = {
    **{f"{verb} gmail": GMAIL for verb in ("check", "show", "show me", "open", "go to")},
    **{f"{verb} unread {mail}": UNREAD for verb in ("check", "show", "show me", "open")
       for mail in ("emails", "email", "mails", "mail")},
}
_LOCALHOST = re.compile(r"(?:open|go to) local ?host(?: port)?[ :](\d{2,5})", re.I)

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
_BROWSER_SEARCH = re.compile(
    rf"(?:(?:open|go to|use)\s+(?P<browser>[\w ]{{2,30}}?)\s+and\s+)search(?:\s+(?:on\s+)?{_WEB})?\s+for\s+(?P<q>.+)",
    re.I,
)
_SEARCHES = (
    _BROWSER_SEARCH,
    re.compile(rf"search\s+(?:on\s+)?{_WEB}\s+for\s+(?P<q>.+)", re.I),
    re.compile(r"google\s+(?P<q>.+)", re.I),
    re.compile(rf"search\s+for\s+(?P<q>.+?)\s+(?:on\s+(?:google|the web|the internet)|online)", re.I),
)
_DRIVE_SEARCHES = (
    re.compile(r"search (?:on )?(?P<youtube>youtube) for (?P<q>.+)", re.I),
    re.compile(r"look up (?P<q>.+)", re.I),
    re.compile(r"search for (?P<q>.+)", re.I),
)
# "Fish and chips" is one query. A second instruction is not.
_NEXT_ACTION = {verb.split()[0] for verb in _APP_VERBS} | set(
    "move put snap tile place make center centre maximize maximise calculate run execute "
    "volume louder quieter turn mute unmute scroll new reload refresh back forward do "
    "type dictate press copy paste undo select pay delete share buy change search google look ask".split()
)
_NOT_THE_WEB = re.compile(
    r"^(?:my|our|his|her|their|at|and|from|here)\b|\b(?:my|this|the|that) (?:\w+ )?(?:screen|page|window|tab|file|folder|"
    r"document|email|mail|message|chat|button|link|field|menu|setting)s?\b|"
    r"\b(?:in|on|from) (?:the |my )?(?:mail|notes|finder|contacts|messages|calendar|files|desktop|downloads|"
    r"documents|slack|teams|whatsapp|claude|here)\b|\band (?:tell|show|give|read|summari[sz]e|explain|write|"
    r"message|text|email|call|let|find|check|see|then)\b", re.I,
)
# More steps after the search, or a search inside a site: for the model.
_MORE_STEPS = re.compile(
    r"\b(then|after|before|click|open|send|email|"
    r"(?:on|in) (?:youtube|amazon|gmail|github|reddit|maps|wikipedia|images|this|my))\b|[,;:!\n]",
    re.I,
)
MAX_SEARCH_CHARS = 120


def _browser_key(name: str | None) -> str:
    """ "Google Chrome", "chrome", "/Applications/Google Chrome.app" -> "chrome"."""
    n = re.sub(r"\.app/?$", "", (name or "").strip().lower()).rpartition("/")[2]
    return re.sub(r"^(?:the|google|microsoft|mozilla)\s+|\s+browser$", "", n)


def web_search(
    request: str,
    default_browser: Callable[[], str | None] | None = None,
    *,
    spoken_apps: tuple[str, ...] | None = None,
) -> str | None:
    """One results URL opens a new tab without typing into the current app."""
    spoken = spoken_apps is not None
    s = request.rstrip(" .!") if spoken else " ".join(request.split()).rstrip(" .")
    if spoken and len(s) > MAX_SEARCH_CHARS + 100:
        return None
    searches = _SEARCHES + _DRIVE_SEARCHES if spoken else _SEARCHES
    m = next((m for p in searches if (m := p.fullmatch(s))), None)
    if m is None:
        return None
    q = m["q"].strip()
    words = " ".join(q.removesuffix("?").split())
    first = words.split()[0].lower() if words else ""
    if not words or len(q) > MAX_SEARCH_CHARS or not q.isprintable():
        return None
    if _MORE_STEPS.search(words) or (spoken and re.search(r"\bpasswords?\b", words, re.I)):
        return None
    for tail in re.split(r"\band\b", words.lower())[1:]:
        if not spoken or _SPOKEN_PREFIX.sub("", tail.strip()).partition(" ")[0] in _NEXT_ACTION:
            return None
    if first in {"chrome", "maps", "docs", "drive", "sheets", "calendar", "it", "this", "that"} and len(q.split()) < 3:
        return None  # "google maps": an app or site, or something on screen
    if spoken and s.lower().startswith(("look up ", "search for ")):
        # Only what is plainly a web search leaves the Mac: not something on
        # the screen, in the user's own things, or an instruction.
        if _NOT_THE_WEB.search(words):
            return None
    if m.groupdict().get("youtube"):
        return "https://www.youtube.com/results?search_query=" + quote_plus(q)
    if browser := m.groupdict().get("browser"):
        # Only asked when a browser is named: looking it up takes a moment.
        key = _browser_key(browser)
        if spoken_apps and key != "google":
            target = apps.resolve(browser, spoken_apps, spelling=False)
            if not is_browser(target):
                return None
        elif key != "google" and (default_browser is None or key != _browser_key(default_browser())):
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


def ask_claude(
    request: str, failed: tuple[str, str] | None = None, *, literal: bool = False
) -> str | None:
    """The Claude address with a question filled in, else None. "Ask Claude"
    alone takes the user's last request that failed, as (request, reason).
    Only these words send anything: a failure never opens it by itself."""
    s = (request if literal else " ".join(request.split())).rstrip(" .!")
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


CLAUDE_CODE = "https://claude.ai/code"  # the Mac app opens it as claude://code/new
_CLAUDE_NAME = r"(?:claude|claud|clawed|clawd|clod|clog|cloud)"  # as speech-to-text writes it
_CLAUDE_OPEN = re.compile(
    rf"(?:open|start|launch|go to|switch to|take me to) (?:a )?(?:new )?(?!cloud code){_CLAUDE_NAME}(?: (code|chat)(?: chat| session)?| ?(?:jet|jack|chad|chart))",
    re.I,
)
_CLAUDE_VOICE = re.compile(
    rf"(?:(?:talk|speak) to|(?:start|open) (?:a )?voice (?:call|chat|mode) (?:with|in)) {_CLAUDE_NAME}(?: (code|chat))?",
    re.I,
)
_CLAUDE_TELL = re.compile(
    rf"(?:tell (?!cloud (?:support|team|services?|providers?|storage|nine)\b){_CLAUDE_NAME}( code)?(?: to)?"
    rf"|ask {_CLAUDE_NAME}( code)(?: to)?"
    r"|ask cloud(?: to)?(?= (?:what|how|why|who|when|where|explain)\b)"
    rf"|(?:open|go to|switch to) {_CLAUDE_NAME}( code)?(?: chat)? and (?:ask|tell)(?: it| {_CLAUDE_NAME})?(?: to)?"
    r"|open (?:cloth|clothes) and ask(?: it)?(?: to)?(?= (?:what|how|why|who|when|where|explain)\b)"
    rf"|(?:open|go to|switch to) {_CLAUDE_NAME}( code)?(?: chat)? and(?= (?:search|look up|explain|find)\b)"
    rf"|search {_CLAUDE_NAME}( code)? for) (?P<q>.+)", re.I,
)
_DIAGRAM = re.compile(
    r"(?:show|draw|give|make|open)(?: me)? (?:a |the |your )?diagram (?P<q>(?:of|for|about|showing) .+)", re.I
)
# "... without Claude", "... in Excalidraw": the user named how, so the model decides.
_NOT_CLAUDE = re.compile(r"\b(?:without|don'?t|do not|not|never|offline|locally|private|using|with|in)\b", re.I)
_POINTS_AT_SCREEN = re.compile(r"\b(?:this|that|it|these|those|here|my|screen)\b", re.I)


def claude_link(request: str) -> tuple[str, bool] | None:
    """(address, True to talk) for the Claude app. It only fills the words in;
    the user sends them. "Send this to Claude" is not here: what "this" is
    needs the screen."""
    s = request.rstrip(" .!")
    if len(s) > 1000 or not s.isprintable():
        return None
    if m := _CLAUDE_OPEN.fullmatch(s):
        return (CLAUDE_CODE if (m[1] or "").lower() == "code" else CLAUDE), False
    if m := _CLAUDE_VOICE.fullmatch(s.rstrip("?")):
        return (CLAUDE_CODE if (m[1] or "").lower() == "code" else CLAUDE), True
    if m := _CLAUDE_TELL.fullmatch(s):
        code = any(m.groups()[:5])
        return (CLAUDE_CODE if code else CLAUDE) + "?q=" + quote_plus(m["q"].strip()), False
    if (m := _DIAGRAM.fullmatch(s)) and not _POINTS_AT_SCREEN.search(m["q"]) and not _NOT_CLAUDE.search(s):
        return CLAUDE + "?q=" + quote_plus("Draw a diagram " + m["q"]), False
    return None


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
    if name in _DRIVE_KEYS:
        return _DRIVE_KEYS[name]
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
    kind: str  # open | pair | quit | hide | sequence | ask | scroll | press | click | type | repeat | sum | tile | window | resize
    # | tabs | talk | line | named | layout
    text: str = ""  # open: the name; type: the text; sum: the keys
    keys: tuple[str, ...] = ()  # press: the chord; tile: the left and the right app; layout: its apps
    dx: int = 0
    dy: int = 0
    button: str = "left"
    count: int = 1
    scale: float = 1.0  # repeat: 1 = again, 0.5 = a little more
    pages: float = 0.0  # scroll: signed pages (down > 0); plan() turns it into pixels of the frame
    parts: tuple[Intent, ...] = ()  # two or three independently matched commands
    heard: str = ""  # original app name for the history note
    app: str = ""  # press, line: keys that are right only in this app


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


# An app's other name that is also an ordinary word: "open word", not "word".
_BARE_WORDS = frozenset({"note", "word", "grow", "settings"})
# Named actions share the session's running-app check for hide.
_APP_KEYS = {"hide": ("cmd", "h"), "minimize": _DRIVE_KEYS["minimize"]}
_JOIN = re.compile(r",(?:\s*please,)?\s*(?:(?:and then|and|then)\s+)?|\s(?:and then|and|then)\s+", re.I)
_SEARCH_START = re.compile(r"(?:google|search|look up)\s", re.I)
_CHAIN_KEYS = {
    ("volumeup",), ("volumedown",), ("cmd", "m"), ("cmd", "t"), ("cmd", "r"), ("cmd", "["), ("cmd", "]"),
}


_CLAUDE_CODE = re.compile(r"(?:(?:open|launch|start|go to|switch to)\s+)?(?:cloud|clawed|claude) (?:code|corden|cordon)", re.I)
_CLOUD = re.compile(r"(open|launch|start|go to|switch to)\s+(?:clouds?|clawed)(?:\s?app)?", re.I)
_INTELLIJ = re.compile(
    r"(open|launch|start|go to|switch to|close|quit|minimi[sz]e|hide)\s+(?:the )?(?:intelligent|intelligence|intelligen)", re.I
)
_OPEN_SIDE = re.compile(r"open (.+?) (?:on|to|in|at) (?:the )?(left|right)(?:[ -](?:half|side))?(?: of the screen)?", re.I)
_CLOSE_THIS = re.compile(r"(close|quit)\s+(?:this|that|the)\s+(.+)", re.I)


# Other ways to say what a rule below already does.
_FOLDER = r"(downloads|documents|desktop|pictures|movies)"
_SAME_AS = tuple((re.compile(p, re.I), to) for p, to in (
    (r"(?:come|go|move|scroll it) down", "scroll down"),
    (r"(?:come|go|move|scroll it) up", "scroll up"),
    (r"scroll (?:a little|a bit|slightly) (up|down)", r"scroll \1 a little"),
    (r"scroll one page (up|down)", r"page \1"),
    (r"(?:bring|pull) (.+) to (?:the )?front", r"open \1"),
    (r"(?:turn up|increase|raise) (?:the )?(?:volume|sound)", "volume up"),
    (r"(?:turn down|decrease|reduce|lower) (?:the )?(?:volume|sound)", "volume down"),
    (rf"(?:show|open|go to)(?: me)? (?:my |the )?{_FOLDER} folder", r"open \1 folder"),
    (rf"(?:show|open)(?: me)? my {_FOLDER}", r"open \1 folder"),
    (r"(?:go to|visit|take me to|show me) (youtube|github|google|linkedin|netflix|amazon|google maps)", r"open \1"),
    (r"search (?:for )?(?!(?:the |this |my )?(?:page|project|files?)\b)(.+) on google", r"search for \1"),
    (r"(?:open |go to |jump to )?(?:the )?line (?:number )?(\d{1,6})", r"go to line \1"),
))
_BROWSER_APP = re.compile(r"(?:open|launch|start|switch to|go to|go back to) (?:the |my )?(?:web |google chrome |chrome )?browser", re.I)


# Words speech-to-text puts in place of a command's own.
_HEARD_AS = tuple((re.compile(p, re.I), to) for p, to in (
    (r"opened (.+)", r"open \1"),
    (r"(open|launch|start|go to|switch to) (?:versus|verses|vs\.?) code", r"\1 VS Code"),
    (r"(?:open|go to|show)(?: me)?(?: my| the)? (?:download|down loads?)(?: folder)?", "open Downloads"),
    (r"(open|start) (?:and|in|the) (incognito|private) (window|tab)", r"\1 an \2 \3"),
    (r"(.+) on the left (?:end|hand)(?: side)?(?: and)? (.+ on the right)", r"\1 on the left and \2"),
    (r"((?:show|check|open)(?: me)?(?: my)?) (?:on|one|an|un)[ -]?(?:red|read) (e?-?mails)", r"\1 unread \2"),
    (rf"(?:tell|stell|tail|tel) ({_CLAUDE_NAME}) 2 (?!plus|times|minus|\d)(.+)", r"tell \1 to \2"),
))
_HEARD_TAB = re.compile(r"((?:go to )?(?:the )?(?:previous|(?:next|last|first|second|third|fourth|fifth)(?! t(?:ime|erm)))) (?:time|term|tap|tag)", re.I)
_HEARD_LOCAL = re.compile(  # "OpenLockLhost 8080", "Local Herstate 8080", "La Calhaz 8080"
    r"(?:open|go to) ?l ?[oa] ?c?k?[aeiou]* ?l? ?l?h[aeiou]+r? ?(?:st|state|z|s) ?(\d{2,5})", re.I
)
_HEARD_NAME = re.compile(r"(?:open|launch|start|go to|switch to) (?!(?:the|my|an?) )([a-z]+(?: [a-z]+)?)", re.I)


def _misheard_words(s, names, app):
    """The command a wrong word stands for, or None."""
    if len(s) > 120:
        return None
    for pattern, to in _HEARD_AS:
        if m := pattern.fullmatch(s):
            return m.expand(to)
    tabs = is_browser(app) or shortcuts.match("next tab", app, False)
    if tabs and (m := _HEARD_TAB.fullmatch(s)):
        return f"{m[1]} tab"
    if m := _HEARD_LOCAL.fullmatch(s):
        return f"open localhost {m[1]}"
    # A name that is nothing here: the one app or site that sounds like it.
    # In a code editor it can be a class or a method.
    if (m := _HEARD_NAME.fullmatch(s)) and not shortcuts.is_ide(app) and _plain_app(m[1]) and not apps.resolve(m[1], names):
        if m[1].lower() not in _SITES and (name := apps.sounds_like(m[1], {*names, *_SITES})):
            return f"open {name}"
    return None


def _misheard(request, names, app=None):
    """Whole requests that speech-to-text writes with the wrong name, or that
    say a known command another way. All from real recordings."""
    s = request.rstrip(" .!?")
    low = s.lower()
    # An installed app of exactly that name is what they meant.
    if quoted := re.fullmatch(rf'"((?:tell|stell|tail|ask) {_CLAUDE_NAME} [^"]+)"', s, re.I):
        s = request = quoted[1].strip(" .!?")  # Whisper puts a message in quotes
    said = re.sub(r"^(?:open|launch|start|show|go to|switch to|close|quit|minimi[sz]e|hide)\s+", "", s, flags=re.I)
    if any(apps.resolve(n, names, spoken=False) for n in (said, re.sub(r"^the ", "", said, flags=re.I))):
        return f"open {said}" if low.startswith("show ") and "terminal" not in low else request
    s = _misheard_words(s, names, app) or s
    if s != request.rstrip(" .!?"):
        request, low = s, s.lower()
    for pattern, to in _SAME_AS:
        if m := pattern.fullmatch(s):
            return m.expand(to)
    if _BROWSER_APP.fullmatch(s) and "Google Chrome" in names:
        return "open Google Chrome"
    if (m := re.fullmatch(r"(?:open up|show|go back to|open(?= .+ again$)) (?:the |my )?(.+?)(?: again)?", s, re.I)) and _plain_app(m[1]) and low != "show the terminal":
        if name := apps.resolve(m[1], names, spelling=False):
            return f"open {name}"
    if (m := re.fullmatch(r"(close|quit|exit|hide|minimi[sz]e) (?:the )?(.+) app", s, re.I)) and apps.resolve(m[2], names, spelling=False):
        return f"{m[1]} {m[2]}"
    if m := re.fullmatch(r"scroll (up|down) slowly", low):
        return f"scroll {m[1]} a little"
    if _CLAUDE_CODE.fullmatch(s):
        return "open Claude Code"
    if m := _CLOUD.fullmatch(s):
        return f"{m[1]} Claude"
    if m := _INTELLIJ.fullmatch(s):
        return f"{m[1]} IntelliJ"
    if (m := _OPEN_SIDE.fullmatch(s)) and window_app(m[1], names):
        return f"move {m[1]} to the {m[2]}"
    if (m := _CLOSE_THIS.fullmatch(s)) and _plain_app(m[2]) and apps.resolve(m[2], names, spelling=False):
        return f"{m[1]} {m[2]}"
    return request


def _other_words(request, names, app, clause):
    """A command said in other words, for this window or a named app's."""
    if other_words.states(request):
        return None
    if other := other_words.command(request, app):
        return clause(other, app=app)
    said = request.rstrip(" .!?").split()
    if not 3 <= len(said) <= 12:
        return None
    for size in (3, 2, 1):
        for i in range(len(said) - size + 1):
            if re.search(r"\b(?:in|from|with|inside|into)(?: an?| the| my)?$", " ".join(said[:i]), re.I):
                continue  # "center this window in a note"
            if not (target := window_app(" ".join(said[i:i + size]), names)):
                continue
            other = other_words.window(" ".join([*said[:i], "this window", *said[i + size:]]))
            item = clause(other, app=app) if other else None
            if item and app and target.lower() == app.lower():
                return item
            if item and item.kind == "window" and not item.keys and item.text in POSITIONS:
                return replace(item, keys=(target,))
            return None
    return None


# Said around a command without changing it: "let me rename this", "run it once".
_AROUND = re.compile(r"^(?:(?:just|let me|let us|let['’]?s|now|quickly|i want to|i need to) )+|(?: (?:once|for(?: now)?|for a moment|quickly|for me|right now))+(?=[ .!]*$)", re.I)


def _spoken_match(request, names, app, clause):
    if item := _said_match(request, names, app, clause):
        return item
    bare = _AROUND.sub("", request).strip()
    if bare == request or len(bare.split()) < 2 or other_words.states(request) or _LITERAL.match(request) or _LITERAL.match(bare):
        return None  # typed words stay as said, and "I need to type ..." is not an order
    item = _said_match(bare, names, app, clause)
    return None if item and any(i.kind == "type" for i in (item, *item.parts)) else item


def _said_match(request, names, app, clause):
    request = re.sub(r"^type, ", "type ", request, flags=re.I)
    request = re.sub(r"^((?:just )?type )in[- ]valid\b", r"\1invalid", request, flags=re.I)
    request = re.sub(r"^highlight (?=.*\b(?:words?|line)\b)", "select ", request, flags=re.I)
    if re.match(r"select [\"“][^\"“”]+[\"”][.!]?$", request, re.I):
        request = re.sub(r"[\"“”]", "", request)
    # "Put" as speech-to-text writes it.
    request = re.sub(r"^(?:foot|good) (?=.+ (?:left|right|top|bottom|corner|case)\b)", "put ", request, flags=re.I)
    if not _LITERAL.match(request):
        request = re.sub(r"\b(left|right), half (?=\w)", r"\1 half, ", request, flags=re.I)
    terminal = shortcuts.is_terminal(app)
    if terminal or shortcuts.is_ide(app):
        request = _MAVEN.sub(r"\1mvn \2", request)
        # "Type get status" in code can be a name; with Enter it is a command.
        if terminal or _TYPE_ENTER.fullmatch(request):
            request = _GIT.sub(lambda m: f"{m[1]}git {'pull' if m[2].lower() == 'pool' else m[2]}", request)
    if (m := _TYPE_ENTER.fullmatch(request)) and not re.search(r'"[^"]*"[^"]*"[^"]*"', request):
        # An app named anywhere after "in" is somewhere else to type.
        if any(apps.resolve(name, names, spelling=False) for name in re.findall(r"\b(?:in|on|to|into) (?:the )?(\w+)", m[1], re.I)):
            return None
        cased = _cased(m[1], app, names)
        typed = cased or clause(re.sub(r"^type, ", "type ", m[1], flags=re.I), app=app)
        if not typed or typed.kind != "type" or m["sep"] == " " or re.search(r"\b(?:when|if|once|i|you|later|not|never|without|dont|no|but|before|until)\b|n['’]t\b", request, re.I):
            return None
        # Both steps are for the app the user was in; the session looks again before each.
        return Intent("sequence", parts=(replace(typed, app=app or ""), Intent("press", keys=("return",), app=app or "")))
    if cased := _cased(request, app, names):
        return cased
    if (m := _WRITE.fullmatch(request)) and (m["plain"] or not _WRITTEN.search(m["text"])):
        literal = re.search(r" the (?:text|words?)[,:]? ", request[:m.start("text")], re.I) and '"' not in m["text"]
        typed = clause(f'type "{m["text"].rstrip(".")}"' if literal else "type " + m["text"], app=app)
        return typed if typed and typed.kind == "type" else None
    request = _misheard(sounds.joined(request), names, app)
    if item := _other_words(request, names, app, clause):
        return item
    # Try intact forms first. A pair, sum or literal query can contain "and".
    if item := clause(request, app=app):
        return item
    if len(request) > 320 or _LITERAL.match(request):
        return None
    if not _JOIN.search(request):
        if keys := shortcuts.loose(request, app):
            return Intent("press", keys=keys, app=app)
        near = sounds.command(request, app, is_browser(app))
        return clause(near, app=app) if near else None

    parts = []
    carry = None
    while len(parts) < 3:
        join = _JOIN.search(request)
        phrase = _spoken_request(request[:join.start()].strip()) if join else request
        if not phrase:
            return None
        verb = phrase.split(maxsplit=1)[0].lower()
        if verb in {"type", "dictate", "ask", "press", "click", "quit", "close", "exit"}:
            return None
        name = phrase.rstrip(".!")
        if carry and _plain_app(name) and apps.resolve(name, names):
            verb = carry
            phrase = f"{carry} {phrase}"
        elif _SEARCH_START.match(request) or _BROWSER_SEARCH.fullmatch(request):
            # Leave the entire query to the search grammar.
            phrase, join = request, None
        item = clause(phrase, app=app)
        if not item:
            return None
        if item.kind == "open":
            if item.text not in names and item.text.lower() not in apps.FOLDERS and not item.text.startswith("https://"):
                return None
            app = item.text
        elif item.kind == "window":
            # Keep the session's focus checks by returning one named window action.
            if (
                not join and len(parts) == 1 and parts[0].kind == "open"
                and app in names and not item.keys and item.text in POSITIONS
            ):
                return Intent("window", text=item.text, keys=(app,))
            return None
        elif item.kind == "press" and item.keys in _CHAIN_KEYS:
            if item.keys == _APP_KEYS["minimize"]:
                if parts and app not in names:
                    return None
                app = None
        elif item.kind == "hide":
            app = None
        elif item.kind != "scroll":
            return None
        parts.append(item)
        if not join:
            return Intent("sequence", parts=tuple(parts))
        carry = verb if verb == "open" or _APP_VERBS.get(verb) in _APP_KEYS else None
        request = _spoken_request(request[join.end():].strip())
    return None


def spoken_request(text: str) -> str:
    return _spoken_request(text.strip())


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
    mac = resolve_platform(platform) == "macos"
    everyday = mac and spoken and drive
    clause = partial(
        _clause, names=names, mac=mac, spoken=spoken, drive=drive, everyday=everyday,
        platform=platform, browser=browser, failed=failed, pending_left=pending_left,
        last_scroll=last_scroll, now=now,
    )
    if everyday:
        return _spoken_match(_spoken_request(text.strip()), names, app, clause)
    request = _POLITE.sub("", text.strip())
    if please := _PLEASE_SUFFIX.search(request):
        request = request[: please.start()].rstrip().removesuffix(",")
    return clause(request, app=app)


_MARKS = {
    "comma": ",", "semicolon": ";", "semi colon": ";", "colon": ":", "full stop": ".", "period": ".", "dot": ".",
    "question mark": "?", "exclamation mark": "!", "open bracket": "(", "close bracket": ")",
    "open parenthesis": "(", "close parenthesis": ")", "open brace": "{", "close brace": "}",
    "open curly bracket": "{", "close curly bracket": "}", "open curly brace": "{", "close curly brace": "}",
    "open square bracket": "[", "close square bracket": "]", "equals sign": "=", "equal sign": "=",
    "double equals": "==", "not equals": "!=", "plus sign": "+", "minus sign": "-", "underscore": "_",
    "quote": '"', "double quote": '"', "single quote": "'", "at sign": "@", "slash": "/", "arrow": "->",
}
# Whisper writes Pascal as "fascal" and "case is valid" as "cases valid".
_CASE = r"(?P<case>(?:camel|campbell|kamel|[pf]as[ck]h?al|pascal's|(?:upper |screaming )?snake|constant)[ -]?(?:cased?|caste|cases(?= \w)))"
_CASED = re.compile(
    r"(?P<verb>(?:(?:just )?(?:type|write|right|enter|insert|dictate|put)(?: in| out)?[,:]? )?)(?:(?:in|a|the) )?"
    + _CASE + r"[,:.]? (?P<name>.+)", re.I
)
_CASED_AFTER = re.compile(
    r"(?P<verb>(?:type|write|right|enter|insert|dictate|put)(?: out)?[,:]? )(?P<name>.+?),? (?:in|as) (?:a )?" + _CASE, re.I
)


def _cased(request, app, names):
    """'Type camel case customer account service' -> customerAccountService. Only
    when the case is said: every other "Type ..." stays as spoken."""
    if re.match(r"\w+(?: in| out)? the (?:text|words?)\b", request, re.I):
        return None  # "type the words ..." is always literal
    s = re.sub(r",? please$", "", " ".join(re.sub(r"[\"“”]", "", request.replace("’", "'")).split()).rstrip(" .!?,"), flags=re.I)
    m = _CASED.fullmatch(s) or _CASED_AFTER.fullmatch(s)
    if not m or not re.fullmatch(r"[A-Za-z][\w' .-]*", m["name"]) or re.search(r"\.\s", m["name"]):
        return None
    spoken = re.sub(r"^in (?=(?:valid|sufficient|active|complete|correct|eligible|consistent)\b)", "in", m["name"], flags=re.I)
    if m["case"].lower().endswith("cases"):
        spoken = "is " + spoken
    said = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|[ ._-]+", " ", spoken.replace("'", "")).split()
    if not 1 <= len(said) <= 10 or "then" in map(str.lower, said):
        return None
    if not m["verb"] and re.match(r"(?:in|a|the)\b", s, re.I):
        return None
    if not m["verb"] and (not shortcuts.is_ide(app) or re.match(r"(?:is|are|was|or|and|vs|versus|names?|naming|style|means|variables?|we|you|they|for|because|when|has|should)$", said[0], re.I)):
        return None  # "camel case is better"
    if (to := re.search(r"\b(?:in|on|to|into) (?:the )?([\w ]{2,30})$", re.sub(r"(?: for me| now)+$", "", m["name"], flags=re.I), re.I)) and apps.resolve(to[1], names, spelling=False):
        return None  # somewhere else to type
    low, case = [w.lower() for w in said], m["case"].lower()
    if "snake" in case or "constant" in case:
        name = "_".join(low)
        return Intent("type", text=name if case.startswith("snake") else name.upper())
    name = "".join(w[:1].upper() + w[1:] for w in low)
    return Intent("type", text=name if case[:3] in ("pas", "fas") else name[:1].lower() + name[1:])


_MARK = re.compile(rf"type (?:an? |the )?({'|'.join(sorted(map(re.escape, _MARKS), key=len, reverse=True))})", re.I)
_TIMES_N = {"once": 1, "twice": 2, "two times": 2, "three times": 3, "four times": 4, "five times": 5}
_TIMES_KEYS = {"backspace": "delete"}
_HOW_MANY = r"(?P<n{}>two|three|tree|four|five|[2-9])"
_SELECT_WORDS = re.compile(
    rf"select (?:the )?(?:(?P<way>previous|last|next) {_HOW_MANY.format(1)} words?"
    rf"|{_HOW_MANY.format(2)} words? (?:to the )?(?P<side>back|backwards?|before|left|forwards?|ahead|after|right))", re.I
)
_TIMES = re.compile(
    rf"press (?:the )?(up|down|left|right|tab|delete|backspace)(?: arrow)?(?: key)?(?: ({'|'.join(k for k in _TIMES_N)}))?", re.I
)
# "Add three blank lines", "put some enters here": Return, in a code editor only.
_ADD_LINES = re.compile(
    r"(?:add|put|insert|give|make|press|hit)(?: me)? (?P<n>a|an|one|some|a few|a couple of|two|three|tree|four|five|six|seven|eight|nine|ten|\d{1,2})"
    r"(?: more)?(?: (?:blank|empty|new))? ?(?:lines?|enters?|returns?|line breaks?)(?: here| there| at the cursor| below)?", re.I
)
_LINES_N = {"a": 1, "an": 1, "some": 3, "a few": 3, "a couple of": 2, "tree": 3, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10} | _NUM
MAX_LINES_ADDED = 10
_REMOVE_LINES = re.compile(
    r"(?:remove|delete|clear|undo|take out|take away)(?: all)?(?: of)? (?:(?:the|those|these|that) )?(?:(?:two|three|four|five|\d{1,2}|extra|added|new) )?"
    r"(?:(?:blank|empty) (?:lines?|spaces?)|enters?|line breaks?)(?: (?:that )?(?:you|i|we)(?: just)?(?: have)? added)?(?: again)?", re.I
)


def removes_lines(text: str) -> bool:
    """"Remove the blank lines": the ones Freefall just added, when it did."""
    return bool(_REMOVE_LINES.fullmatch(_spoken_request(text.strip()).rstrip(" .!?")))


# "Enter the text hello", "write out hello". "Write release notes" is a task.
_WRITE = re.compile(
    r"(?:(?P<plain>(?:type|write|enter|insert|dictate)(?: in)? the (?:text|words?)|type out|type in)|(?:put in|write out)(?= \w+ \w))[,:]? (?P<text>.+)", re.I
)
_WRITTEN = re.compile(
    r"^(?:what|how|why|an?|the|my|me|some|this|that|it|down|up|back|new|another|more|unit|down)\b|\b(?:tests?|method|class|function|code|"
    r"program|query|comments?|emails?|message|letter|reply|note|script|getters?|setters?|constructor|documentation|docs?|"
    r"summary|report|essay|story|poem|loop|interface|readme|notes|to|for|about)\b", re.I
)
# Dictated commands that speech-to-text writes as other words.
_GIT = re.compile(
    r"^((?:type|write),? )(?:get|grid|geat|geet|kit|gate|git) ?(status|pull|pool|push|commit|add|log|diff|stash|checkout|branch|merge|fetch|rebase|clone)\b", re.I
)
_MAVEN = re.compile(r"^((?:type|write),? )(?:m\.?v\.?n\.?|m ?v and|mv ?en|maven) ?(test|clean|install|package|verify|compile|spring)\b", re.I)
_TYPE_ENTER = re.compile(r"(type .+?)(?P<sep>[,.] (?:and )?(?:then )?| and (?:then )?| then | )(?:press|hit|give) (?:the |an? )?(?:enter|return|center)(?: key)?[ .!]*", re.I)


def _clause(request, *, names, mac, spoken, drive, everyday, platform, app, browser, failed,
            pending_left, last_scroll, now):
    if everyday:
        named = re.sub(r"^(?:open|launch|start|go to|switch to) ", "", request.rstrip(" .!?"), flags=re.I)
        if (to_claude := claude_link(request)) and not apps.resolve(named, names, spoken=False):
            return Intent("talk" if to_claude[1] else "open", text=to_claude[0])
        said = shortcuts.words(request)
        if (place := _PLACES.get(said)) and not apps.resolve("gmail", names, spelling=False):
            return Intent("open", text=place)
        if (local := _LOCALHOST.fullmatch(said)) and 1 <= int(local[1]) <= 65535:
            return Intent("open", text=f"http://localhost:{int(local[1])}")
        if number := shortcuts.line_number(request, app):
            return Intent("line", text=number, app=app)
        if (box := shortcuts.by_name(request, app)) and not shortcuts.match(request, app, False):
            return Intent("line", text=box[1], keys=box[0], app=app)
        if shortcuts.is_ide(app) and (lines := _ADD_LINES.fullmatch(request.rstrip(" .!?"))):
            said_n = lines["n"].lower()
            n = _LINES_N.get(said_n) or (int(said_n) if said_n.isdigit() else 0)
            if 1 <= n <= MAX_LINES_ADDED:
                return Intent("press", keys=("return",), count=n, app=app, heard="lines")
        if mark := _MARK.fullmatch(request.rstrip(" .!")):
            return Intent("type", text=_MARKS[" ".join(mark[1].lower().split())])
        if times := _TIMES.fullmatch(request.rstrip(" .!")):
            return Intent("press", keys=(_TIMES_KEYS.get(times[1].lower(), times[1].lower()),),
                          count=_TIMES_N.get((times[2] or "once").lower()) or int(times[2]))
        if (chosen := _SELECT_WORDS.fullmatch(request.rstrip(" .!"))) and not shortcuts.is_terminal(app):
            way, n = (chosen["way"] or chosen["side"]).lower(), (chosen["n1"] or chosen["n2"]).lower().replace("tree", "three")
            return Intent("press", keys=("option", "shift", "right" if way[:3] in ("nex", "for", "ahe", "aft", "rig") else "left"),
                          count=_NUM.get(n) or int(n))
        if keys := shortcuts.match(request, app, is_browser(app)):
            return Intent("press", keys=keys[0], app=app if keys[1] else "")
        if tab := chrome_tabs.parse(request.rstrip(" .!?")):
            return Intent("tabs", text=tab.kind, heard=tab.name)
    if link := ask_claude(request, failed, literal=everyday) or web_search(
        request, browser, spoken_apps=names if everyday else None
    ):
        return Intent("open", text=link)
    if mac and (keys := match_sum(request)):
        return Intent("sum", text=keys)
    if everyday and len(request) <= 160:
        if (not app or not is_freefall(app)) and (size := window_size(request)):
            return Intent("resize", text=size)
        if (kind := practice(request)) and all(at := [window_app(n, names) for n in ("claude", "chrome", "intellij")]):
            # The editor comes last, so it is in front and ready to type in.
            if kind == "interview":
                return Intent("layout", text="hide,right,link,left", keys=(*at[:2], PRACTICE, at[2]))
            return Intent("layout", text="bottom right,top right,link,left", keys=(*at[:2], PRACTICE, at[2]))
        if window := window_request(request, names, app):
            return Intent("window", text=window[0], keys=window[1])
    if mac and (pair := match_side_by_side(request, names if spoken else (), strict=everyday)):
        return Intent("tile", keys=pair)
    if everyday and (placed := arrangement(request, names)):
        return Intent("layout", text=",".join(p for _, p in placed), keys=tuple(a for a, _ in placed))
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
    s = request.rstrip(" .!").strip()
    if not everyday or not re.match(r"type\s", s, re.I):
        s = s.replace("’", "'")
    if not s:
        return None
    low = s.lower()
    # Split the verb on any whitespace run, not just a literal space: pasted
    # or dictated text may carry a tab or nonbreaking space after the verb
    # ("press\tcmd+t"), which must not send the command to the model (#422).
    words = s.split(maxsplit=1)
    verb = words[0].lower()
    rest = words[1] if len(words) == 2 else ""
    action = None
    if everyday and (phrase := _APP_PHRASE.fullmatch(s)):
        action = _APP_VERBS[phrase[1].lower()]
        verb, rest = action, phrase[2]
    if everyday and low == "turn the volume down":
        low = "volume down"

    if mac and drive:
        if low in {"volume up", "turn the volume up", "louder", "volume down", "quieter"}:
            key = "volumedown" if low in {"volume down", "quieter"} else "volumeup"
            return Intent("press", keys=(key,), count=2)
        if names and len(s) <= 160:
            if pending_left and spoken and _plain_app(s):
                right = window_app(s, names)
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
        if m and m.lastgroup and (everyday or m.lastgroup not in _DRIVE_KEYS):
            if m.lastgroup in BROWSER_ONLY and not is_browser(app):
                # Not here, and not as anything else either: "open the find
                # bar" must not become `open "find bar"`.
                return None
            return Intent("press", keys=_shortcut_keys(m.lastgroup, platform))

    # Only the name: "WhatsApp." A name heard almost right is not enough here.
    if everyday and low not in _BARE_WORDS and _plain_app(s) and (target := apps.resolve(s, names, spelling=False)):
        return Intent("open", text=target)

    if names and (action == "switch" or action in _APP_KEYS):
        name = re.sub(r"^the | app$", "", rest, flags=re.I).strip()
        if _plain_app(name) and (target := apps.resolve(name, names)):
            if verb == "switch":
                return Intent("open", text=target, heard=name if name.lower() != target.lower() else "")
            if target.lower() != "finder" and not is_freefall(target):
                return Intent("hide", text=target, keys=_APP_KEYS[verb])

    if verb == "type" and rest:
        q = _quoted(rest)
        if q is not None:
            body = q
        else:
            # Unquoted: literal text only when it does not read like a task
            # ("type a reply to Anna" goes to the model; quote it to type it).
            body = rest
            code = everyday and shortcuts.is_ide(app)  # "new", "if" and "for" are what code is made of
            if (_CODE_TASK if code else _TASKY).search(body) or (
                _ARTICLE.match(body) and not (code and re.match(r"new\s+\w", body, re.I))
            ) or (code and (to := re.search(r"\b(?:in|on|to|into|for|with|from) (?:the )?([\w ]{2,30})$", re.sub(r"(?: for me)?[ .]*$", "", body, flags=re.I), re.I))
                  and apps.resolve(to[1], names, spelling=False)):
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
        if everyday and re.search(
            r"^'|\.\s|\b(?:or|but|delete|send|pay|passwords?|email|message|file|run|sudo)\b", name, re.I
        ):
            return None
        if everyday and rest.lower() in _SITES and not apps.resolve(rest, names, spelling=False):
            return Intent("open", text=_SITES[rest.lower()])
        if mac and spoken and _app_name(rest) and _app_name(name):
            target = apps.resolve(heard, names, spelling=False) if heard != name else None
            target = target or apps.resolve(name, names)
            if target:
                return Intent("open", text=target, heard=heard if heard.lower() != target.lower() else "")
        if everyday and names and len(rest.split()) > 1 and rest.lower() not in apps.FOLDERS and not (
            rest.lower().endswith(" folder") and name.lower() in apps.FOLDERS
        ):
            return None  # not an app, folder or site here: "open OrderService class"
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


# Whole commands that nothing follows and that are easy to take back. Not
# "click", "type", "press", "go back" (to the inbox), "start practice" (without Claude) or anything that asks first.
_COMPLETE = re.compile(
    r"(?:please )?(?:(?:scroll|page) (?:up|down)|scroll (?:up|down) a (?:little|bit|little bit|lot|page)|zoom (?:in|out)"
    r"|(?:go to (?:the )?)?(?:next|previous) tab|step (?:over|out)|(?:go to (?:the )?)?(?:next|previous) error)(?: please)?[.!]?", re.I
)


def short_pause(text: str, platform: str | None = None) -> bool:
    """Plain app names and short whole commands. Searches, links and Ask Claude also plan an open."""
    text = text.strip()
    if _COMPLETE.fullmatch(text) and resolve_platform(platform) == "macos":
        return True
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
    if k == "sequence":
        return [line for item in intent.parts for line in plan(item, width, height, pointer)]
    if k == "hide":
        return ["open " + quote(intent.text), "press " + "+".join(intent.keys or _APP_KEYS["hide"])]
    if k == "scroll":
        dy = intent.dy
        if intent.pages:
            dy = int(math.copysign(max(NOTCH_PX, round(abs(intent.pages) * height * PAGE_FRACTION)), intent.pages))
        return [f"scroll {x} {y} {intent.dx} {dy}"]
    if k == "repeat":
        return [f"scroll {x} {y} {_scaled(intent.dx, intent.scale)} {_scaled(intent.dy, intent.scale)}"]
    if k == "line" and intent.keys:  # a class, file or method: the list needs time to fill
        return ["press " + "+".join(intent.keys), "wait 500", "type " + quote(intent.text), "wait 900", "press return"]
    if k == "line":
        # Its small window needs a moment before it takes keys.
        return ["press cmd+l", "wait 400", "type " + quote(intent.text), "press return"]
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
    if k == "resize":
        return ["resize " + intent.text]
    if k == "window":
        lines = ["open " + quote(intent.keys[0])] if intent.keys else []
        if intent.text == "hide":
            return lines + [HIDE_OTHERS] + ["open " + quote(n) for n in intent.keys[1:]]
        if intent.text in POSITIONS:
            return lines + [POSITIONS[intent.text]]
        return lines + [LEFT, NEXT, RIGHT]
    if k == "tile":
        left, right = intent.keys
        return ["open " + quote(left), LEFT, "open " + quote(right), RIGHT]
    if k == "layout":
        lines = []
        for name, place in zip(intent.keys, intent.text.split(","), strict=True):
            lines.append("open " + quote(name))
            if place != "link":
                lines.append("press cmd+h" if place == "hide" else POSITIONS[place])
        return lines
    if k in ("open", "talk"):
        if error := link_error(intent.text):
            raise InstantError(error)
        if len(intent.text) > MAX_LINK_CHARS:
            raise InstantError(f"open address exceeds {MAX_LINK_CHARS} characters")
        return ["open " + quote(intent.text)]
    if k == "named":
        return [intent.text]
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
