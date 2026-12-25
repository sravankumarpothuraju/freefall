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
    (ANY, "cmd+grave", "next window|go to next window|switch to next window|switch window|switch windows"),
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
    (ANY, "option+shift+left", "select previous word|select word before|select word to left|select one word back"),
    (ANY, "option+shift+right", "select next word|select word after|select word to right|select one word forward"),
    (ANY, "cmd+shift+left", "select to start of line|select start of line|select back to beginning of line|select everything to start of line|select to beginning of line|select back to start of line"
     "|select from here to start of line|select everything before cursor on line"),
    (ANY, "cmd+shift+right", "select to end of line|select end of line|select everything to end of line|select until end of line|select rest of line|select till end of line"
     "|select from here to end of line"),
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
     "|where is used|where used|who uses|find references|show references|find all references|find all usages"),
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
    (IDE, "cmd+o", "open class|go to class|find class|search for class|search class|look up class|look for class"),
    (IDE, "cmd+shift+o", "open file|go to file|find file|search for file|search file|look up file|look for file"),
    (IDE, "cmd+e", "recent files|open recent files|show recent files"),
    (IDE, "cmd+1", "show project files|show project|open project files|project files"
     "|show project tree|project tree"),
    (IDE, "option+f12", "show terminal|hide terminal"),
    (IDE, "cmd+shift+]", "next tab|go to next tab|switch to next tab|next file|tab right|go tab right|move tab right|right tab"),
    (IDE, "cmd+shift+[", "previous tab|go to previous tab|switch to previous tab|previous file|tab left|go tab left|move tab left|left tab|go back tab"),
    (IDE, "cmd+w", "close file|close tab"),
    (IDE, "shift+f6", "rename|rename variable|rename method|rename class|rename field|rename file"),
    (IDE, "cmd+option+l", "format code|reformat code|format file|reformat file|reformat|format|format document"),
    (IDE, "control+option+o", "optimize imports|optimise imports|clean up imports"
     "|remove unused imports|organize imports|organise imports"),
    (IDE, "cmd+/", "comment line|uncomment line|comment out line|comment out|comment|uncomment"),
    (IDE, "cmd+d", "duplicate line|duplicate"),
    (IDE, "cmd+option+m", "extract method|pull into method|pull out into method|turn into method|make method from|move into method|extract into method|extract to method"),
    (IDE, "cmd+option+v", "extract variable|pull into variable|pull out into variable|turn into variable|extract into variable|extract to variable"),
    (IDE, "cmd+n", "generate code|generate"
     "|generate getters and setters|generate getters|generate setters|generate constructor"),
    # The gate always asks for these two in an IDE (COMMIT_COMBOS).
    (IDE, "cmd+k", "commit|commit changes|commit code"),
    (IDE, "cmd+shift+k", "push|push changes|push code|push commits"),
    # Editing and moving in code. Keys read from IntelliJ's own macOS keymap.
    (IDE, "cmd+delete", "delete line|remove line"),
    (IDE, "cmd+c", "copy line"),
    (IDE, "cmd+x", "cut line"),
    (IDE, "option+shift+up", "move line up"),
    (IDE, "option+shift+down", "move line down"),
    (IDE, "cmd+shift+up", "move method up|move statement up|move block up"),
    (IDE, "cmd+shift+down", "move method down|move statement down|move block down"),
    (IDE, "option+up", "select word|expand selection|extend selection|select more"),
    (IDE, "option+down", "shrink selection|select less"),
    (IDE, "cmd+left", "go to start of line|go to beginning of line|start of line|beginning of line"),
    (IDE, "cmd+right", "go to end of line|end of line"),
    (IDE, "cmd+home", "go to start of file|go to beginning of file|go to top of file|go to top|top of file"),
    (IDE, "cmd+end", "go to end of file|go to bottom of file|go to bottom|end of file"),
    (IDE, "shift+return", "new line|new line below|add new line|add line below|start new line"),
    (IDE, "control+shift+j", "join lines|join line"),
    (IDE, "control+space", "autocomplete|auto complete|complete|complete code|code completion"),
    (IDE, "shift+f2", "previous error|go to previous error|show previous error|last error"),
    (IDE, "option+return", "fix|fix error|show fixes"),
    (IDE, "cmd+6", "show errors|show problems|show all errors|open problems|problems"),
    (IDE, "cmd+4", "show run window|open run window|show console|open console|show output|run window"),
    (IDE, "cmd+5", "show debug window|open debug window|debug window|show debugger|open debugger"),
    (IDE, "cmd+9", "show git log|open git log|git log|show commits|show git|open git"),
    (IDE, "cmd+0", "show changes|open changes|show commit window|open commit window|show changed files"),
    (IDE, "shift+escape", "hide panel|hide project|hide project panel|hide project files|hide tool window"
     "|hide console|hide run window|hide debug window"),
    (IDE, "cmd+shift+f12", "hide all panels|hide panels|maximize editor|maximise editor|hide all tool windows|only show editor|only editor"),
    (IDE, "escape", "focus editor|back to editor|go back to editor|back to code|go back to code"),
    (IDE, "control+shift+down", "next method|go to next method"),
    (IDE, "control+shift+up", "previous method|go to previous method"),
    (IDE, "control+option+shift+down", "next change|go to next change"),
    (IDE, "control+option+shift+up", "previous change|go to previous change"),
    (IDE, "cmd+option+o", "go to symbol|find symbol|find method|search for method|search method|search symbol"),
    (IDE, "cmd+o", "search everywhere"),
    (IDE, "cmd+u", "go to super method|go to parent method|super method"),
    (IDE, "cmd+shift+t", "go to test|create test|go to test class|create test class|show test"),
    (IDE, "cmd+g", "find next|next match|next result|go to next match|go to next result"),
    (IDE, "cmd+shift+g", "find previous|previous match|previous result|go to previous match|go to previous result"),
    (IDE, "control+j", "show documentation|what does do|what does method do|quick documentation|documentation|show docs|open documentation"),
    (IDE, "cmd+p", "show parameters|what parameters does take|what are parameters|what does take|parameter info|show parameter info|parameters"),
    (IDE, "control+option+h", "call hierarchy|show call hierarchy|who calls|who calls method|what calls|show callers"),
    (IDE, "control+h", "type hierarchy|show type hierarchy|class hierarchy|show class hierarchy"),
    (IDE, "cmd+-", "collapse|collapse method|collapse class|collapse block|fold|fold method|fold block"),
    (IDE, "cmd+=", "expand method|expand class|expand block|unfold|unfold method|unfold block"),
    (IDE, "cmd+shift+-", "collapse all|fold all|collapse everything|collapse all methods"),
    (IDE, "cmd+shift+=", "expand all|unfold all|expand everything|expand all methods"),
    (IDE, "cmd+option+c", "extract constant|turn into constant|extract into constant|extract to constant"),
    (IDE, "cmd+option+f", "extract field"),
    (IDE, "cmd+option+p", "extract parameter"),
    (IDE, "cmd+option+n", "inline|inline variable|inline method"),
    (IDE, "cmd+option+t", "surround|surround with|surround with try catch|surround with try|surround with if|surround code"),
    (IDE, "control+t", "refactor|refactor code|refactor method|show refactorings|refactor menu"),
    (IDE, "control+o", "override method|override methods|override"),
    (IDE, "control+i", "implement method|implement methods|implement interface"),
    (IDE, "option+f8", "evaluate expression|evaluate"),
    (IDE, "option+f9", "run to cursor|run to line|run to here"),
    (IDE, "cmd+shift+f8", "show breakpoints|show all breakpoints|view breakpoints|open breakpoints"),
    (IDE, "f3", "bookmark|bookmark line|add bookmark"),
    (IDE, "control+shift+r", "run tests|run test class|run test method|run main|run main method"),
    (IDE, "control+shift+d", "debug test|debug tests|debug file|debug class|debug method|debug main"),
    (IDE, "control+r", "run again|rerun|rerun app|restart app|restart server|restart application"),
    (IDE, "cmd+s", "save all|save everything|save all files"),
    (ANY, "f11", "show desktop|go to desktop"),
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

_SMALL = frozenset("the a an this that these it my current".split())
_NUMBER = {w: str(n) for n, w in enumerate("one two three four five six seven eight".split(), 1)}
_IDES = re.compile(
    r"^(?:intellij|pycharm|webstorm|goland|clion|rider|rubymine|phpstorm|datagrip|rustrover|android studio"
    r"|com\.jetbrains\.|com\.google\.android\.studio)\b", re.I
)
_TERMINALS = frozenset({"terminal", "iterm", "iterm2", "ghostty", "warp"})


def is_terminal(app: str | None) -> bool:
    return isinstance(app, str) and app.strip().lower() in _TERMINALS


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
    if (keys := _ROWS.get((ANY, said))) and not (where == TERMINAL and "shift" in keys and said.startswith("select ")):
        return keys, False  # a terminal has no selection by keys
    return None


_KINDS = {
    "class": ("cmd", "o"), "interface": ("cmd", "o"), "enum": ("cmd", "o"), "record": ("cmd", "o"),
    "file": ("cmd", "shift", "o"),
    "method": ("cmd", "option", "o"), "function": ("cmd", "option", "o"), "symbol": ("cmd", "option", "o"),
}
_FIND = r"(?:open up|open|go over to|go to|jump to|take me straight to|bring up|pull up|look up|look for|switch to|find|show|show me|search for|search|take me to)"
_BY_NAME = tuple(re.compile(p, re.I) for p in (
    rf"{_FIND} (?:the )?(?P<kind>{'|'.join(_KINDS)}) (?:named |called )?(?P<name>[\w. -]+)",
    rf"{_FIND} (?:the )?(?P<name>[\w. -]+?) (?P<kind>{'|'.join(_KINDS)})",
))
# Words that say which one by its place, not by its name.
_NO_NAME = re.compile(
    r"\b(?:the|a|an|this|that|these|those|my|new|old|next|previous|last|first|second|third|other|another|current|same|main|"
    r"recent|all|any|every|parent|super|test|and|or|then|of|in|on|to|for|with|from|where|which|it|is|are|was|"
    r"i|we|you|he|she|they|just|now|here|there|today|yesterday|tomorrow|later|one|two|three|log|config|configuration|settings|readme|text|pdf|word|excel|image|video|audio|downloaded|abstract|inner|usages?|"
    r"tabs?|windows?|structure|hierarchy|menu|search|finder|lookup|box|view|picker|chooser|dialog|panel|implementing|concrete|"
    r"implementation|definition|declaration|run|output|project|open|opened|closed|edited|changed|failing|broken|by|name|list|"
    r"diagram|body|references?|diff|location|containing|contains|returning|signature|contents?|permissions?|size|path|history|having|using|called|calling|"
    r"matching|selected|cursor|caret|whole|entire|bottom|top|end|start|beginning|left|right|line|lines|"
    r"parent|child|base|related|corresponding|source|code|git|commit|error|errors)\b", re.I
)
_EXTENSIONS = r"java|kt|py|js|ts|tsx|jsx|html|css|xml|yml|yaml|json|md|txt|properties|gradle|sql|sh|go|rs|swift"

_BY_EXTENSION = re.compile(rf"{_FIND} (?:the |my )?(?P<name>[\w -]+(?: dot |\.)(?:{_EXTENSIONS}))(?: file)?", re.I)


def by_name(request: str, app: str | None) -> tuple[tuple[str, ...], str] | None:
    """"Open class order service" in an IDE -> (keys of its box, "OrderService").
    Only a plain name of one to four words; anything else is for the model."""
    if not is_ide(app):
        return None
    s = " ".join(request.rstrip(" .!?").split())
    m = next((m for p in _BY_NAME if (m := p.fullmatch(s))), None) or _BY_EXTENSION.fullmatch(s)
    if not m or not 1 <= len(m["name"].split()) <= 4 or _NO_NAME.search(m["name"]):
        return None
    kind, name = (m.groupdict().get("kind") or "file").lower(), re.sub(r" ?(?:\bdot\b|\.) ?", ".", m["name"], flags=re.I)
    if kind == "file":
        name = re.sub(rf" ({_EXTENSIONS})$", r".\1", name, flags=re.I)
    words = re.split(r"[ -]", name)
    if len(words) > 1:  # as the code writes it: OrderService, processPayment
        name = "".join(w[:1].upper() + w[1:] for w in words)
        if kind in ("method", "function"):
            name = name[:1].lower() + name[1:]
    return _KINDS[kind], name


# A second look for the same command in other words: "take me to the next
# error", "step out of here", "jump to the test for this class". Only words
# that change nothing are dropped; hide, close, stop, delete and the like stay.
_LEAD = re.compile(
    r"^(?:(?:let me|let us|lets|i want to|i need to|need to|want to) )?"
    r"(?:open up|open|show me|show|see|view|display|go over to|go on to|go to|jump over to|jump to|jump|get me to|get to|get me|get|"
    r"take me back to|take me to|bring me to|bring up|bring|pull up|give me|switch over to|switch to|move to|navigate to|look at|check|do|go) "
)
_FILLER = re.compile(
    r"\b(?:for me|of here|from here|in here|out here|right here|over here|one more time|once more|by name|a little|a bit|"
    r"for class|for method|for file|for project|in file|in class|in editor|in intellij|of code|"
    r"(?<=up )one|(?<=down )one|here|again|now|just|please|quickly|local|separate|built in|builtin|entire|whole|quick|code|menu|popup|pop up|dialog|execution|there|all)\b"
)
_KEEP_ALL = re.compile(r"\b(?:collapse|expand|fold|unfold|hide|save|stop|close|replace)\b")
_SAME = (
    (r"\b(?:java ?docs?|docs?)\b", "documentation"), (r"\b(?:shift|push|bump) (?=line|method|block)", "move "),
    (r"\b(?:pane|tool window)\b", "panel"), (r"\bremove\b", "delete"), (r"\b(?:problem|issue|mistake)\b", "error"),
    (r"\bprior\b", "previous"), (r"\bfunction\b", "method"), (r"\b(?:tidy|beautify|clean)\b", "format"),
    (r"\b(?:break point)", "breakpoint"), (r"\blaunch\b|\bexecute\b", "run"), (r"\bapplication\b|\bprogram\b", "app"),
    (r"\b(?:where s|wheres)\b", "where is"), (r"\bimports\b", "imports"), (r"\btests\b", "test"),
)


def _plain(said: str) -> tuple[str, bool]:
    """(the words that matter, whether a neutral verb came first)"""
    for a, b in _SAME:
        said = re.sub(a, b, said)
    said, led = _LEAD.subn("", said + " ")
    everything = _KEEP_ALL.search(said)
    said = _FILLER.sub(lambda m: m[0] if m[0] == "all" and everything else "", said)
    return " ".join(w for w in said.split() if w not in _SMALL), bool(led)


def _loose_rows() -> dict[tuple[str, str], tuple[str, ...] | None]:
    rows: dict = {}
    for (where, phrase), keys in _ROWS.items():
        if where == IDE and (said := _plain(phrase)[0]):
            # Two commands that differ only in dropped words: neither.
            rows[said] = keys if rows.get(said, keys) == keys else None
    return rows


_LOOSE = _loose_rows()
_LED = frozenset(said for (where, phrase) in _ROWS if where == IDE for said, led in [_plain(phrase)] if led)
# Looking at one of these is not doing it.
_DOES = re.compile(
    r"(?:run|debug|stop|build|compile|commit|push|pull|update|delete|cut|copy|duplicate|rename|extract|format|comment|"
    r"uncomment|breakpoint$|bookmark|new line|add|toggle|set|put|replace|move|inline|refactor|generate|override|implement|save|step|resume|rerun|restart|find|rebuild)\b"
)
_LOOKS = re.compile(r"(?:let me |lets |i want to )?(?:see|show|view|display|look at|check|give me)\b")
_HARMLESS = re.compile(r"\b(?:execution|here|again|now|just|please|quickly|one)\b ?")
_BARE = frozenset("line class file method test type app error change project editor match result word file".split())


def loose(request: str, app: str | None) -> tuple[str, ...] | None:
    """An IDE command said in other words, or None."""
    if not is_ide(app) or len(request.split()) > 10 or re.match(r"(?:move|bring|get|take|pull) (?:this|it|that)\b", request, re.I) and not re.search(
        r"\b(?:line|method|block|into|up|down)\b", request, re.I
    ):
        return None
    whole = words(re.sub(r"['’]s ", " is ", request.replace("-", " ")))
    said, led = _plain(whole)
    if not said:
        return None
    if led and said not in _LED and (_DOES.match(said) or _LOOKS.match(whole)):
        return None  # "look at the commit" is not "commit"
    if len(said.split()) == 1 and (said in _BARE or not led and said != _HARMLESS.sub("", whole).strip()):
        return None  # one word left of a longer sentence is no command
    return _LOOSE.get(said)


_ONES = {w: n for n, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen "
    "nineteen".split())}
_TENS = {w: 10 * n for n, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}


def _digits(said: str) -> str:
    """"line one hundred and five" -> "line 105"."""
    ones, teens = "one|two|three|four|five|six|seven|eight|nine", "|".join([*_ONES][10:])
    small = rf"(?:(?:{'|'.join(_TENS)})(?: (?:{ones}))?|{teens}|{ones})"
    hundreds = rf"(?:(?:{ones}) hundred(?: (?:and )?{small})?|{small})"
    grammar = re.compile(rf"{small}|{hundreds}|(?:{hundreds}) thousand(?: (?:and )?{hundreds})?|hundred|thousand")

    def number(m):
        if not grammar.fullmatch(m[0]):
            return m[0]  # "one twenty three": which line is unclear
        total = part = 0
        for w in m[0].split():
            if w == "hundred":
                part = max(part, 1) * 100
            elif w == "thousand":
                total, part = total + max(part, 1) * 1000, 0
            elif w != "and":
                part += _ONES.get(w, _TENS.get(w, 0))
        return str(total + part)
    word = "|".join((*_ONES, *_TENS, "hundred", "thousand"))
    return re.sub(rf"\b(?:{word})(?: (?:and )?(?:{word}))*\b", number, said)


def line_number(request: str, app: str | None) -> str | None:
    """"Go to line 42" in an IDE -> "42"."""
    m = re.fullmatch(
        r"(?:(?:go|jump|take me|move|skip)(?: straight| over| down| up| back)? to|check|show|show me|see|open)? ?(?:line (?:number )?(\d{1,6})|(\d{1,6})(?:st|nd|rd|th)? line)",
        _digits(words(request.rstrip("?").replace("-", " "))),
    )
    return (m[1] or m[2]) if m and is_ide(app) else None
