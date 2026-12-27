"""Voice can answer only a subset of the gate's existing questions."""

import re
import unicodedata

from ..audio.utterance import is_stop
from ..decide.local import risky
from ..safety.gate import CLOSE_REASON, COMMIT_REASON, LINK_SCHEME, SENSITIVE_FIELD, plain_line
from ..shortcuts import is_ide


def normalized(text):
    words = "".join(" " if unicodedata.category(c).startswith("P") else c for c in text.casefold())
    return " ".join(words.split())


# Said twice or together is the same answer: "yes yes", "okay go ahead", "no thanks".
# Anything else in it ("yes but wait") is not an answer.
_YES = re.compile(r"(?:(?:yes|yeah|yea|yah|yep|yup|sure|ok|okay|approved?|allow(?: it)?|go ahead|do (?:it|that)|please)(?: |$))+")
_NO = re.compile(
    r"(?:no|nope|nah|don t|do not|cancel|stop|deny)"
    r"(?: (?:no|nope|nah|don t|do it|do that|cancel|stop|it|that|thanks|thank you|please))*"
)


# A yes in a short sentence: "yes, close it", "I said yes", "Hey Freefall, yes".
# Every word must be one of these, so "yes but wait", "yes no" and "is it
# approved" stay unclear.
_SAYS_YES = frozenset("yes yeah yea yah yep yup approve approved allow confirm confirmed".split())
_AROUND_YES = frozenset(
    "i said told you already just again sure ok okay it this that the app window tab please "
    "go ahead and now sir of course thank thanks close quit press can do".split()
)


# Said right after a question, any sentence that begins so declines it.
_BEGINS_NO = re.compile(r"(?:no|nope|nah|don t|do not|not|never|cancel|stop|deny)\b")
# Never taken from the question's own words: they turn a yes around.
_TURNS = frozenset("no nope nah not don t never stop cancel deny wait but or except until unless later without".split())


def answer_verdict(text, question=None):
    """`question`: the words of the open question this can only be an answer
    to. "Yes, delete it" repeats the question, and "no, leave it open" is a no.
    Without it (hands-free, where a new request may come) only plain answers count."""
    after_wake = wake_request(text)
    words = normalized(after_wake or text)
    said = words.split()
    says, around = _SAYS_YES, _AROUND_YES
    if question is not None:
        if _BEGINS_NO.match(words) and not _SAYS_YES.intersection(said):
            return "no"
        asked = set(normalized(question).split())
        # A word of the question itself is no yes: "Are you sure", 'Press "OK"'.
        says = (says | {"sure", "ok", "okay"}) - asked
        around = around | (asked - _TURNS)
    if len(said) <= 12 and says.intersection(said) and (says | around).issuperset(said):
        return "yes"
    if words.replace("please", "").strip() and _YES.fullmatch(words):
        return "yes"
    if _NO.fullmatch(words):
        return "no"
    if words in {"yes", "yeah", "yep", "yes please", "approve", "approved", "allow", "allow it",
                 "go ahead", "do it", "ok", "okay"}:
        return "yes"
    if words in {"no", "nope", "stop", "cancel", "don t", "deny"}:
        return "no"
    return "unclear"


def new_request(text):
    """Said to an open question, and no answer to it: "scroll down instead".
    Anything with a yes or a no in it may be about the question and is not."""
    said = normalized(wake_request(text) or text).split()
    return len(said) >= 4 and not (_SAYS_YES | _TURNS | {"sure", "ok", "okay"}).intersection(said)


# The score can hide a target floor. Check both, including the receiving app.
SENSITIVE = re.compile(
    r"terminal|iterm|shell|console|powershell|command|script|settings|preferences|permissions?|install|"
    r"password|passcode|credential|keychain|secret|token|api key|checkout|purchase|buy|pay|send|submit|"
    r"post|publish|delete|remove|trash|erase|sudo|\b(?:bash|zsh|ssh|curl|rm|sh|brew|pip|npm|git|ls|chmod|python3?|osascript|wget|warp|alacritty|ghostty|kitty|wezterm)\b", re.I
)


# Sending the user's own prompt to an assistant app. Mail, messages and web
# pages are not here: a send there still needs a click.
ASSISTANTS = frozenset({"chatgpt", "claude"})
_SEND = re.compile(r'target is button "(?:send|submit|ask)(?: (?:now|prompt|message|question))?"', re.I)
_RETURN_SENDS = re.compile(r"the focused element is .+, where Return may send", re.S)


def sends_prompt(cmd, verdict, receiver):
    if (receiver or "").casefold() not in ASSISTANTS:
        return False
    if cmd.verb in {"click", "el_press"}:
        return bool(_SEND.fullmatch(verdict.reason))
    return cmd.raw == "press return" and not verdict.force and bool(_RETURN_SENDS.fullmatch(verdict.reason))


def unseen_typing(cmd, verdict):
    """A question about where a single line of plain text will land."""
    return (
        verdict.action == "confirm" and cmd.verb == "type"
        and verdict.reason.removeprefix("always asks: ") == "the focused element is unknown"
        and plain_line(cmd.args["text"])
    )


UNSEEN_BOX = "could not see the box that opens"


def ide_box(cmd, verdict, front):
    """Typing or Return in a code editor's own search, go to line or popup
    box, which names nothing. It asks, and one spoken yes answers it."""
    reason = verdict.reason.removeprefix("always asks: ")
    return verdict.action == "confirm" and is_ide(front) and (
        cmd.raw == "press return" and (reason in ("the focused element is unknown", UNSEEN_BOX)
                                       or reason.startswith("the focused element is ") and reason.endswith("where Return may send"))
        or unseen_typing(cmd, verdict)
    )


def voice_allowed(cmd, verdict, app="", receiver=None):
    """`app` is in front. `receiver` is the app keys really go to ("" when
    unknown, as in Background); None: the same as `app`."""
    receiver = app if receiver is None else receiver
    opened = cmd.quit_app
    context = f"{app} {receiver} {opened} {cmd.raw} {cmd.args.get('element', '')}"
    if verdict.action == "confirm" and verdict.reason == f"{CLOSE_REASON}: cmd+q" and not verdict.force and not verdict.sensitive:
        # Quitting is the same question for every app, a terminal too: macOS
        # asks again when a command still runs in it.
        return cmd.raw == "press cmd+q" and bool(opened or receiver)
    if verdict.reason.startswith(f"{COMMIT_REASON}: "):
        return is_ide(receiver) and not verdict.sensitive
    if verdict.action == "confirm" and sends_prompt(cmd, verdict, receiver):
        return True
    # Editors and web views often do not name their text area. The question
    # reads out the text and typing alone sends nothing, so a yes is enough.
    # The same for a click in ChatGPT or Claude, which name none of their controls.
    typing = verdict.unnamed and not verdict.force and (
        cmd.verb == "type" and bool(receiver)
        or cmd.verb in {"click", "el_press"} and (receiver or "").casefold() in ASSISTANTS
    )
    if unseen_typing(cmd, verdict) or ide_box(cmd, verdict, receiver):
        return bool(receiver) and not risky(context) and not SENSITIVE.search(context)
    if verdict.action != "confirm" or (verdict.sensitive and not typing) or risky(context) or SENSITIVE.search(context):
        return False
    if cmd.verb in {"press", "type"} and not receiver and not opened:
        return False  # keys go to an app nobody can name
    if verdict.reason.startswith(f"{CLOSE_REASON}: ") and not verdict.force:
        # One spoken yes closes the front window or app, when we know which it is.
        return bool(receiver) and cmd.raw in {"press cmd+w", "press cmd+shift+w", "press cmd+q"}
    if not re.fullmatch(r"risk [01]\.\d\d >= [01](?:\.\d+)?", verdict.reason):
        return False
    if cmd.verb in {"type", "el_type"}:
        text = cmd.args["text"]
        return plain_line(text) and not SENSITIVE_FIELD.search(text) and not re.search(r"[;&|`$<>]", text)
    if cmd.verb == "open":
        return not LINK_SCHEME.match(cmd.args["text"].strip())
    if cmd.raw in {"press return", "press space"}:
        # Not sensitive here means the gate knows what has focus and it does not send.
        return bool(receiver)
    if cmd.verb == "press":
        return cmd.raw in {"press cmd+a", "press cmd+c", "press cmd+f", "press cmd+z", "press cmd+l",
                           "press cmd+t", "press cmd+n", "press tab", "press escape"}
    return cmd.verb in {"click", "el_press"}


_MIC_OFF_ONCE = (
    r"(?:(?:hey|ok|okay|fine|please|now|no|freefall|free fall) )*(?:stop listening(?: please)?|(?:stop|turn off|close|mute) (?:the |my )?(?:mic|mike|microphone)|(?:mic|mike) off)"
)
# Said again and again when it did not work the first time.
_MIC_OFF = re.compile(rf"{_MIC_OFF_ONCE}(?: {_MIC_OFF_ONCE})*(?: (?:please|now))?")


def too_late(words):
    """Words that only made sense for the task that just ended."""
    return answer_verdict(words) != "unclear" or bool(
        re.fullmatch(r"(?:please )?(?:stop|cancel|wait|never mind)(?: (?:it|this|that|now|please|listening|a (?:second|minute)))*", words)
    )


_STOPS = re.compile(
    r"(?:(?:no|oh|ok|okay|hey|please|just|wait|freefall|free fall) )*"
    r"(?:stop (?!listening\b)[a-z]+ing|stop|cancel|wait|hold on|halt|abort|never mind|nevermind)"
    r"(?: (?:it|this|that|now|right now|please|stop|wait|everything|all|working|there|a (?:second|minute|moment)"
    r"|the task|this task|doing (?:it|this|that)|freefall|free fall))*"
)


def stops_task(text):
    """Said while a task runs, when nothing but a stop is acted on. One sentence
    is enough: a voice or a video near the microphone may talk before and after it."""
    for part in (text, *re.split(r"[.!?…。।]+", text)):
        said = wake_request(part) or part
        if is_stop(said) or _STOPS.fullmatch(normalized(said)):
            return True
    return False


def mic_off(words):
    """"Stop, Mike" is how speech-to-text writes "stop mic"."""
    return bool(_MIC_OFF.fullmatch(words))


# How speech-to-text writes "Hey Freefall" said in Telugu, Hindi and Indian
# English voices. A greeting nobody puts before "free fall" in a sentence may be
# followed by anything. After a word that could start one ("a free fall")
# a pause, the end or a command must follow.
_ENDS = r"(?=$|[\s,.!?…:;—-])"
_NEXT = (
    r"(?=\s*(?:$|[,.!?…:;—-])|\s+(?:open|close|quit|put|move|go to|go back|click|scroll|search|switch to|minimi[sz]e"
    r"|maximi[sz]e|next tab|new tab)\b)"
)
_FALL = r"free\s*(?:fall|falls|fallen|full|ful)"
_WAKE = re.compile(
    rf"^\s*(?:(?:(?:hey|hi|here|ok(?:ay)?|air|aire|ayr|yay)[,\s]+{_FALL}|hey[,\s]+free\s*(?:call|paul|ball|follow|fault|fal)){_ENDS}"
    rf"|(?:he|a|ay|eh|hay|yeah|yeh|her|er)[,\s]+(?:you'?re\s+)?{_FALL}{_NEXT}"
    rf"|air[,\s]+free\s*(?:call|paul|ball|follow){_NEXT})[\s,.!?…:;—-]*", re.I,
)


# How Whisper is asked whether a sound was the phrase (local_speech.wake_by_sound).
WAKE_WRITTEN = ("Hey Freefall", "Hey, Freefall", "Hey free fall")

_NEAR_WAKE = re.compile(r"\W*(?:hey|hi|here|ok(?:ay)?|he|a|ay|eh|hay|air|yay|yeah|her)\W+(?:you're\W+)?(?:free|fre|three|tree|fee|fall)", re.I)


def near_wake(text):
    """Probably "Hey Freefall" heard wrongly. Starts nothing."""
    return bool(_NEAR_WAKE.match(text)) and wake_request(text) is None


def garbled_wake(text):
    """What follows a phrase that music garbled ("Hey Freephones, open Notes."),
    None when it does not begin like it. Only to be used for the user's own
    voice. Without a pause nobody can say where the name ended: then ""."""
    if not (begins := re.match(r"\W*(?:hey|hay|ay|eh)\W+(?:free|fre(?=[fp]))[^,.!?…:;]*", text, re.I)):
        return None
    return text[begins.end() :].lstrip(" ,.!?…:;—-").strip()


def wake_request(text):
    """None means no wake. An empty request opens the mic without starting a task."""
    match = _WAKE.match(text)
    return text[match.end():].strip() if match else None
