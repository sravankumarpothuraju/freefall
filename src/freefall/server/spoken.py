"""Voice can answer only a subset of the gate's existing questions."""

import re
import unicodedata

from ..decide.local import risky
from ..safety.gate import CLOSE_REASON, LINK_SCHEME, SENSITIVE_FIELD, plain_line


def normalized(text):
    words = "".join(" " if unicodedata.category(c).startswith("P") else c for c in text.casefold())
    return " ".join(words.split())


def answer_verdict(text):
    words = normalized(text)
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


def voice_allowed(cmd, verdict, app=""):
    opened = cmd.quit_app
    context = f"{app} {opened} {cmd.raw} {cmd.args.get('element', '')}"
    if verdict.action != "confirm" or verdict.sensitive or risky(context) or SENSITIVE.search(context):
        return False
    if verdict.reason == f"{CLOSE_REASON}: cmd+q":
        return bool(opened and cmd.raw == "press cmd+q")
    if not re.fullmatch(r"risk [01]\.\d\d >= [01](?:\.\d+)?", verdict.reason):
        return False
    if cmd.verb in {"type", "el_type"}:
        text = cmd.args["text"]
        return plain_line(text) and not SENSITIVE_FIELD.search(text) and not re.search(r"[;&|`$<>]", text)
    if cmd.verb == "open":
        return not LINK_SCHEME.match(cmd.args["text"].strip())
    if cmd.verb == "press":
        return cmd.raw in {"press cmd+a", "press cmd+c", "press cmd+f", "press cmd+z", "press cmd+l",
                           "press cmd+t", "press cmd+n", "press tab", "press escape"}
    return cmd.verb in {"click", "el_press"}


_WAKE = re.compile(
    r"^\s*(?:(?:hey|hi|here|ok(?:ay)?)[,\s]+free\s*fall|hey[,\s]+free(?:\s+fault|fal))"
    r"(?=$|[\s,.!?…:;—-])[\s,.!?…:;—-]*", re.I,
)


def wake_request(text):
    """None means no wake. An empty request opens the mic without starting a task."""
    match = _WAKE.match(text)
    return text[match.end():].strip() if match else None
