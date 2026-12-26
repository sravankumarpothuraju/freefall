"""Voice can answer only a subset of the gate's existing questions."""

import re
import unicodedata

from ..decide.local import risky
from ..safety.gate import CLOSE_REASON, COMMIT_REASON, LINK_SCHEME, SENSITIVE_FIELD, plain_line
from ..instant import is_browser
from ..shortcuts import is_ide


def normalized(text):
    words = "".join(" " if unicodedata.category(c).startswith("P") else c for c in text.casefold())
    return " ".join(words.split())


# Said twice or together is the same answer: "yes yes", "okay go ahead", "no thanks".
# Anything else in it ("yes but wait") is not an answer.
_YES = re.compile(r"(?:(?:yes|yeah|yep|yup|sure|ok|okay|approved?|allow(?: it)?|go ahead|do it|please)(?: |$))+")
_NO = re.compile(
    r"(?:no|nope|don t|do not|cancel|stop|deny)"
    r"(?: (?:no|nope|don t|do it|do that|cancel|stop|it|that|thanks|thank you|please))*"
)


# A yes in a short sentence: "yes, close it", "I said yes", "Hey Freefall, yes".
# Every word must be one of these, so "yes but wait", "yes no" and "is it
# approved" stay unclear.
_SAYS_YES = frozenset("yes yeah yep yup approve approved allow confirm confirmed".split())
_AROUND_YES = frozenset(
    "i said told you already just again sure ok okay it this that the app window tab please "
    "go ahead and now sir of course thank thanks close quit press".split()
)


def answer_verdict(text):
    after_wake = wake_request(text)
    words = normalized(after_wake or text)
    said = words.split()
    if len(said) <= 12 and _SAYS_YES.intersection(said) and _SAYS_YES.union(_AROUND_YES).issuperset(said):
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


REMOVES_AGAIN = "removes text again after a step that could not be checked"
UNSEEN_BOX = "could not see the box that opens"


def about_focus(cmd, verdict):
    """The question is only where the keys land: the focus could not be read, or
    it is a text field where Return may send. Not credentials or a payment."""
    reason = verdict.reason.removeprefix("always asks: ")
    return verdict.action != "deny" and (
        reason == UNSEEN_BOX
        or cmd.raw in ("press return", "press shift+return") and reason.startswith("the focused element is ")
        and (reason.endswith("is unknown") or "where Return may send" in reason)
        or cmd.verb == "type" and reason == "the focused element is unknown"
    )


def voice_allowed(cmd, verdict, app="", receiver=None):
    """`app` is in front. `receiver` is the app keys really go to ("" when
    unknown, as in Background); None: the same as `app`."""
    receiver = app if receiver is None else receiver
    if verdict.reason == REMOVES_AGAIN:
        return verdict.action == "confirm" and bool(receiver)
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
    if about_focus(cmd, verdict):
        # It still asks, and one spoken yes answers it. A click only where a
        # blind key could pay, delete or run something: a browser that does not
        # say what has focus, a terminal, or names that sound like it.
        unknown = "where Return may send" not in verdict.reason
        return bool(receiver) and not (unknown and is_browser(receiver)) and not risky(f"{context} {verdict.reason}") and not SENSITIVE.search(
            f"{context} {verdict.reason.replace('where Return may send', '')}")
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


_MIC_OFF = re.compile(
    r"(?:ok(?:ay)? )?(?:fine )?(?:(?:stop|turn off|close|mute) (?:the |my )?(?:mic|mike|microphone)|(?:mic|mike) off)"
)


def too_late(words):
    """Words that only made sense for the task that just ended."""
    return answer_verdict(words) != "unclear" or bool(
        re.fullmatch(r"(?:please )?(?:stop|cancel|wait|never mind)(?: (?:it|this|that|now|please|listening|a (?:second|minute)))*", words)
    )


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


def wake_request(text):
    """None means no wake. An empty request opens the mic without starting a task."""
    match = _WAKE.match(text)
    return text[match.end():].strip() if match else None
