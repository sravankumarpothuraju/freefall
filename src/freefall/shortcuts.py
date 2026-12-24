"""One table of spoken shortcuts: what people say, the keys, and where they apply.

To add a command, add a row or another way to say it; there is no rule per
sentence. A request must match a whole phrase, after small words ("the",
"this", "my") are dropped. IntelliJ rows use its standard macOS keymap.
The safety gate still decides every key (safety/gate.py).
"""

from __future__ import annotations

import re

ANY, BROWSER, IDE, TERMINAL, CLAUDE = "any", "browser", "ide", "terminal", "claude"

_TABLE = (
    (ANY, "cmd+s", "save|save file|save document|save changes|save document"),
    (ANY, "cmd+shift+z", "redo"),
    (ANY, "cmd+x", "cut|cut text|cut selection|cut selected text"),
    (ANY, "cmd+p", "print|print page|print file|print document"),
    (ANY, "cmd+grave", "next window|switch window|switch windows"),
    (ANY, "control+cmd+f", "make full screen|exit full screen|leave full screen"),
    (ANY, "control+up", "show all windows|mission control|open mission control"),
    (ANY, "control+right", "next desktop|go to next desktop|switch to next desktop|next space"),
    (ANY, "control+left", "previous desktop|go to previous desktop|switch to previous desktop|previous space"),
    (ANY, "mute", "mute|unmute|mute sound|unmute sound|mute volume|unmute volume|mute mac|unmute mac"),
    (ANY, "cmd+shift+3", "screenshot|take screenshot|take screenshot of screen|take full screenshot"
     "|capture screen"),
    (ANY, "cmd+shift+4", "take screenshot of part of screen|take partial screenshot|screenshot part of screen"),
    (ANY, "cmd+z", "undo last change|undo change"),
    (ANY, "cmd+c", "copy selection|copy text|copy selected text"),
    (ANY, "cmd+v", "paste here|paste text"),
    (ANY, "cmd+a", "select everything|select all text"),
    (ANY, "return", "hit enter|enter|hit return"),
    (ANY, "escape", "escape|hit escape"),
    (ANY, "cmd+f", "find|open find"),
    (ANY, "cmd+=", "make text bigger|bigger text|increase text size"),
    (ANY, "cmd+-", "make text smaller|smaller text|decrease text size"),
    (ANY, "cmd+m", "minimize|minimise"),
    (ANY, "cmd+space", "open spotlight|spotlight|spotlight search|open spotlight search"),
    (ANY, "cmd+tab", "switch app|switch apps|previous app|go to previous app|last app|go back to previous app"),
    (BROWSER, "cmd+shift+w", "close window"),
    (ANY, "cmd+w", "close window|close"),
    (BROWSER, "cmd+down", "scroll to bottom|go to bottom|go to end of page|scroll all way down|bottom of page|go to bottom of page"),
    (BROWSER, "cmd+up", "scroll to top|go to top|go to top of page|scroll all way up|top of page"),
    (BROWSER, "cmd+[", "go back one page|previous page|go to previous page"),
    (BROWSER, "cmd+]", "go forward one page"),
    (BROWSER, "cmd+shift+t", "open last closed tab|open closed tab again"),
    (BROWSER, "cmd+l", "go to address bar|address bar|focus address bar|click address bar|click on address bar|url bar|search bar"),
    (IDE, "control+shift+r", "run test|run file|run class|run method"),
    (IDE, "cmd+f12", "show methods|file structure|show file structure|show structure|show all methods"),
    (IDE, "f2", "next error|go to next error|show next error|go to error"),
    (IDE, "cmd+shift+a", "find action|search actions|open find action"),
    (IDE, "option+return", "quick fix|show quick fixes|show quick fix|show suggestions"),
    # Opens the update window; nothing is merged before its own OK.
    (IDE, "cmd+t", "pull|pull changes|update project|pull latest code|pull latest changes|git pull"),
    (TERMINAL, "control+c", "stop command|cancel command|control c"),
    (BROWSER, "cmd+n", "new window|open new window"),
    (BROWSER, "cmd+d", "bookmark|bookmark page"),
    (BROWSER, "cmd+9", "last tab|go to last tab|switch to last tab"),
    (BROWSER, "cmd+option+i", "open developer tools|show developer tools|developer tools|open dev tools|dev tools"),
    (IDE, "control+r", "run|run app|run application|run project|run program|start app"
     "|run code|run server|start server|start application"),
    (IDE, "control+d", "debug|debug app|debug application|debug project|start debugging|start debugger"),
    # A bare "stop" always stops Freefall itself (server/session.py).
    (IDE, "cmd+f2", "stop app|stop application|stop program|stop running|stop debugging|stop debugger"
     "|stop server|stop project"),
    (IDE, "f8", "step over|next step|step over line"),
    (IDE, "f7", "step into|step in|step into method"),
    (IDE, "shift+f8", "step out|step out of method"),
    (IDE, "cmd+option+r", "resume|resume program|resume debugging|continue debugging|continue"),
    (IDE, "cmd+f8", "add breakpoint|toggle breakpoint|remove breakpoint|breakpoint"
     "|put breakpoint here|set breakpoint|add breakpoint here|put breakpoint|set breakpoint here"),
    (IDE, "cmd+f9", "build|build project|compile|compile project|rebuild"),
    (IDE, "cmd+l", "go to line"),
    (IDE, "option+f7", "find usages|find usages of method|find usages of class|find usages of variable|show usages"
     "|where is used|find references|show references|find all references|find all usages"),
    (IDE, "cmd+b", "go to definition|go to declaration|open definition|show definition"
     "|open method|go to method|jump to definition"),
    (IDE, "cmd+option+b", "go to implementation|go to implementations|show implementations"),
    (IDE, "cmd+[", "go back|back|go back to previous place|go back to previous location"),
    (IDE, "cmd+]", "go forward"),
    (IDE, "cmd+f", "find|find in file"),
    (IDE, "cmd+r", "replace|find and replace|replace in file"),
    (IDE, "cmd+shift+f", "find in files|find in project|search project|search whole project|search in project"
     "|search in files|search everywhere in project|search files"),
    (IDE, "cmd+shift+r", "replace in files|replace in project"),
    (IDE, "cmd+o", "open class|go to class|find class|search for class|search class"),
    (IDE, "cmd+shift+o", "open file|go to file|find file|search for file|search file"),
    (IDE, "cmd+e", "recent files|open recent files|show recent files"),
    (IDE, "cmd+1", "show project files|show project|open project files|project files"
     "|show project tree|project tree"),
    (IDE, "option+f12", "show terminal|hide terminal"),
    (IDE, "cmd+shift+]", "next tab|go to next tab|next file"),
    (IDE, "cmd+shift+[", "previous tab|go to previous tab|previous file"),
    (IDE, "cmd+w", "close file|close tab"),
    (IDE, "shift+f6", "rename|rename variable|rename method|rename class|rename field|rename file"),
    (IDE, "cmd+option+l", "format code|reformat code|format file|reformat file|reformat|format|format document"),
    (IDE, "control+option+o", "optimize imports|optimise imports|clean up imports"
     "|remove unused imports|organize imports|organise imports"),
    (IDE, "cmd+/", "comment line|uncomment line|comment out line|comment out|comment|uncomment"),
    (IDE, "cmd+d", "duplicate line|duplicate"),
    (IDE, "cmd+option+m", "extract method"),
    (IDE, "cmd+option+v", "extract variable"),
    (IDE, "cmd+n", "generate code|generate"
     "|generate getters and setters|generate getters|generate setters|generate constructor"),
    # The gate always asks for these two in an IDE (COMMIT_COMBOS).
    (IDE, "cmd+k", "commit|commit changes|commit code"),
    (IDE, "cmd+shift+k", "push|push changes|push code|push commits"),
    (TERMINAL, "control+l", "clear terminal|clear screen|clear"),
    (TERMINAL, "cmd+t", "new tab|open new tab"),
    (CLAUDE, "cmd+n", "new chat|open new chat|start new chat|new session|new conversation"),
    *((BROWSER, f"cmd+{n}", f"{word} tab|go to {word} tab|switch to {word} tab|open {word} tab|tab {n}|go to tab {n}")
      for n, word in enumerate("first second third fourth fifth sixth seventh eighth".split(), 1)),
)
# Firefox and Safari use other keys for these.
_NOT_FIREFOX = {
    "cmd+shift+n": "open incognito|open private|private window|open private window|new private window|incognito window|open incognito window"
                   "|new incognito window",
    "cmd+y": "show history|open history",
}
_CHROMIUM = {"cmd+shift+r": "hard refresh|hard reload"}

_ROWS = {(where, phrase): tuple(keys.split("+")) for where, keys, said in _TABLE for phrase in said.split("|")}
_NOT_FIREFOX = {p: tuple(k.split("+")) for k, said in _NOT_FIREFOX.items() for p in said.split("|")}
_CHROMIUM = {p: tuple(k.split("+")) for k, said in _CHROMIUM.items() for p in said.split("|")}

_SMALL = frozenset("the a an this that it my current".split())
_NUMBER = {w: str(n) for n, w in enumerate("one two three four five six seven eight".split(), 1)}
_IDES = re.compile(
    r"^(?:intellij|pycharm|webstorm|goland|clion|rider|rubymine|phpstorm|datagrip|rustrover|android studio"
    r"|com\.jetbrains\.|com\.google\.android\.studio)\b", re.I
)
_TERMINALS = frozenset({"terminal", "iterm", "iterm2", "ghostty", "warp"})


def is_ide(app: str | None) -> bool:
    return isinstance(app, str) and bool(_IDES.match(app.strip()))


def words(request: str) -> str:
    """The request as the table writes it. Quoted words are never a command."""
    if any(q in request for q in "\"'“”‘’«»`"):
        return ""
    said = request.lower().rstrip(" .!").split()
    if len(said) > 1 and said[-1] in ("please", "now"):
        said.pop()
    # "My resume." is a thing, not the order to resume.
    if said and said[0] in _SMALL:
        return ""
    kept = [w for w in said if w not in _SMALL]
    # A bare "close" or "comment" says too little; "close this" does not.
    return "" if kept == ["close"] and len(said) == 1 else " ".join(_NUMBER.get(w, w) if kept[:-1][-1:] == ["tab"] else w for w in kept)


def _where(name: str, app: str | None, browser: bool) -> str | None:
    return (
        BROWSER if browser else IDE if is_ide(app) else TERMINAL if name in _TERMINALS
        else CLAUDE if name == "claude" else None
    )


def phrases(app: str | None, browser: bool) -> dict[str, tuple[str, ...]]:
    """Every phrase of the table that works in `app`, with its keys."""
    where = _where((app or "").strip().lower(), app, browser)
    rows = {p: k for (w, p), k in _ROWS.items() if w == ANY}
    return rows | {p: k for (w, p), k in _ROWS.items() if where and w == where}


def match(request: str, app: str | None, browser: bool) -> tuple[tuple[str, ...], bool] | None:
    """(keys, True when they are only right in `app`), or None."""
    said = words(request)
    if not said:
        return None
    name = (app or "").strip().lower()
    if browser:
        if not name.startswith(("firefox", "mozilla")) and (keys := _NOT_FIREFOX.get(said)):
            return keys, True
        if not name.startswith(("firefox", "mozilla", "safari")) and (keys := _CHROMIUM.get(said)):
            return keys, True
    where = _where(name, app, browser)
    if keys := _ROWS.get((where, said)):
        return keys, True
    if keys := _ROWS.get((ANY, said)):
        return keys, False
    return None


def line_number(request: str, app: str | None) -> str | None:
    """"Go to line 42" in an IDE -> "42"."""
    m = re.fullmatch(
        r"(?:(?:go|jump) to|check|show|see) (?:line (?:number )?(\d{1,6})|(\d{1,6})(?:st|nd|rd|th)? line)",
        words(request.rstrip("?")),
    )
    return (m[1] or m[2]) if m and is_ide(app) else None
