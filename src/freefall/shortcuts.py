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
    (ANY, "cmd+s", "save|save file|save document|save changes"),
    (ANY, "cmd+shift+z", "redo"),
    (ANY, "cmd+x", "cut|cut text|cut selection"),
    (ANY, "cmd+p", "print|print page|print file|print document"),
    (ANY, "cmd+grave", "next window|switch window|switch windows"),
    (ANY, "control+cmd+f", "make full screen|exit full screen|leave full screen"),
    (ANY, "control+up", "show all windows|mission control|open mission control"),
    (ANY, "control+right", "next desktop|go to next desktop|switch to next desktop|next space"),
    (ANY, "control+left", "previous desktop|go to previous desktop|switch to previous desktop|previous space"),
    (ANY, "mute", "mute|unmute|mute sound|unmute sound|mute volume|unmute volume|mute mac|unmute mac"),
    (ANY, "cmd+shift+3", "screenshot|take screenshot|take screenshot of screen|take full screenshot"),
    (ANY, "cmd+shift+4", "take screenshot of part of screen|take partial screenshot|screenshot part of screen"),
    (BROWSER, "cmd+n", "new window|open new window"),
    (BROWSER, "cmd+d", "bookmark|bookmark page"),
    (BROWSER, "cmd+9", "last tab|go to last tab|switch to last tab"),
    (BROWSER, "cmd+option+i", "open developer tools|show developer tools|developer tools|open dev tools|dev tools"),
    (IDE, "control+r", "run|run app|run application|run project|run program|start app"),
    (IDE, "control+d", "debug|debug app|debug application|debug project|start debugging|start debugger"),
    # A bare "stop" always stops Freefall itself (server/session.py).
    (IDE, "cmd+f2", "stop app|stop application|stop program|stop running|stop debugging|stop debugger"),
    (IDE, "f8", "step over"),
    (IDE, "f7", "step into|step in"),
    (IDE, "shift+f8", "step out"),
    (IDE, "cmd+option+r", "resume|resume program|resume debugging|continue debugging"),
    (IDE, "cmd+f8", "add breakpoint|toggle breakpoint|remove breakpoint|breakpoint"),
    (IDE, "cmd+f9", "build|build project"),
    (IDE, "cmd+l", "go to line"),
    (IDE, "option+f7", "find usages|find usages of method|find usages of class|find usages of variable|show usages"),
    (IDE, "cmd+b", "go to definition|go to declaration|open definition|show definition"),
    (IDE, "cmd+option+b", "go to implementation|go to implementations|show implementations"),
    (IDE, "cmd+[", "go back|back"),
    (IDE, "cmd+]", "go forward"),
    (IDE, "cmd+f", "find|find in file"),
    (IDE, "cmd+r", "replace|find and replace|replace in file"),
    (IDE, "cmd+shift+f", "find in files|find in project|search project|search whole project|search in project"),
    (IDE, "cmd+shift+r", "replace in files|replace in project"),
    (IDE, "cmd+o", "open class|go to class|find class"),
    (IDE, "cmd+shift+o", "open file|go to file|find file"),
    (IDE, "cmd+e", "recent files|open recent files|show recent files"),
    (IDE, "cmd+1", "show project files|show project|open project files|project files"),
    (IDE, "option+f12", "show terminal|hide terminal"),
    (IDE, "cmd+shift+]", "next tab|go to next tab|next file"),
    (IDE, "cmd+shift+[", "previous tab|go to previous tab|previous file"),
    (IDE, "cmd+w", "close file|close tab"),
    (IDE, "shift+f6", "rename|rename variable|rename method|rename class|rename field|rename file"),
    (IDE, "cmd+option+l", "format code|reformat code|format file|reformat file|reformat|format"),
    (IDE, "control+option+o", "optimize imports|optimise imports|clean up imports"),
    (IDE, "cmd+/", "comment line|uncomment line|comment out line|comment out"),
    (IDE, "cmd+d", "duplicate line|duplicate"),
    (IDE, "cmd+option+m", "extract method"),
    (IDE, "cmd+option+v", "extract variable"),
    (IDE, "cmd+n", "generate code|generate"),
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
    "cmd+shift+n": "private window|open private window|new private window|incognito window|open incognito window"
                   "|new incognito window",
    "cmd+y": "show history|open history",
}
_CHROMIUM = {"cmd+shift+r": "hard refresh|hard reload"}

_ROWS = {(where, phrase): tuple(keys.split("+")) for where, keys, said in _TABLE for phrase in said.split("|")}
_NOT_FIREFOX = {p: tuple(k.split("+")) for k, said in _NOT_FIREFOX.items() for p in said.split("|")}
_CHROMIUM = {p: tuple(k.split("+")) for k, said in _CHROMIUM.items() for p in said.split("|")}

_SMALL = frozenset("the a an this that it my current".split())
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
    # "My resume." is a thing, not the order to resume.
    if said and said[0] in _SMALL:
        return ""
    return " ".join(w for w in said if w not in _SMALL)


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
    where = (
        BROWSER if browser else IDE if is_ide(app) else TERMINAL if name in _TERMINALS
        else CLAUDE if name == "claude" else None
    )
    if keys := _ROWS.get((where, said)):
        return keys, True
    if keys := _ROWS.get((ANY, said)):
        return keys, False
    return None


def line_number(request: str, app: str | None) -> str | None:
    """"Go to line 42" in an IDE -> "42"."""
    m = re.fullmatch(r"(?:go|jump) to line (?:number )?(\d{1,6})", words(request))
    return m[1] if m and is_ide(app) else None
