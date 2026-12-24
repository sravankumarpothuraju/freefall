"""Click a control by its name: "click Run", "press the Save button".

The words are matched against the app's own list of controls (elements.py), so
no model has to guess a place on a picture. Only a clear, single match counts;
anything else goes to the model, which gets the same list.
"""

from __future__ import annotations

import difflib
import re

from .commands import element_name

TEXT = {"AXTextField", "AXTextArea", "AXSearchField", "AXComboBox"}
_KINDS = {
    "button": {"AXButton", "AXMenuButton", "AXPopUpButton", "AXCheckBox", "AXRadioButton"},
    "icon": {"AXButton", "AXMenuButton", "AXPopUpButton", "AXLink", "AXImage"},
    "link": {"AXLink"},
    "tab": {"AXTab", "AXRadioButton", "AXButton", "AXLink"},
    "menu": {"AXMenuButton", "AXPopUpButton", "AXMenuItem", "AXButton"},
    "menu item": {"AXMenuItem"},
    "option": {"AXMenuItem", "AXRadioButton", "AXCheckBox", "AXButton", "AXCell", "AXRow"},
    "checkbox": {"AXCheckBox"},
    "dropdown": {"AXPopUpButton", "AXComboBox", "AXMenuButton"},
    "field": TEXT,
    "box": TEXT,
    "bar": TEXT,
}
PRESSABLE = set().union(*_KINDS.values()) - {"AXImage"} | {"AXCell", "AXRow", "AXDisclosureTriangle"}
_ASK = re.compile(
    r"(?:(click|tap|hit|press|select|choose)(?: on)?|(focus)(?: on)?|(?:go to|put (?:the )?cursor in)(?= .*(?:field|box|bar)$)) "
    r"(?:the )?(.+?)(?: (button|icon|link|tab|menu item|menu|option|check ?box|drop ?down|field|box|bar))?",
    re.I,
)
# Places, orders and more than one step need the model's eyes.
_NOT_A_NAME = re.compile(
    r"\b(?:it|this|that|these|those|here|there|first|second|third|last|next|previous|top|bottom|left|right|middle|"
    r"above|below|near|under|and|then|or|with|for|which|where|all|every|any|twice|double|blue|red|green|"
    r"key|keys|file named|times)\b",
    re.I,
)

_WIDER = {"all", "as", "and", "or", "with", "without", "everything", "every", "selected", "permanently", "forever"}


def _words(text: str) -> str:
    text = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text or "")
    return " ".join(re.findall(r"[a-z0-9+#]+", text.lower()))


def parse(request: str) -> tuple[str, str] | None:
    """(name, kind) of the one control `request` asks to click or focus."""
    s = " ".join(request.strip().rstrip(".!?").split())
    m = _ASK.fullmatch(s) if len(s) <= 80 else None
    if not m or "," in s or _NOT_A_NAME.search(m[3]):
        return None
    kind = (m[4] or "").lower().replace(" ", "") if (m[4] or "").lower() != "menu item" else "menu item"
    name = _words(m[3])
    if not name or len(name.split()) > 6:
        return None
    return name, kind or ("field" if m[2] else "")


def find(name: str, kind: str, elements: dict[int, dict]) -> int | None:
    """The number of the only control that fits, or None."""
    roles = _KINDS.get(kind, PRESSABLE)
    known = [
        (n, el, said)
        for n, el in elements.items()
        if el["role"] in roles and el.get("enabled") is not False and (said := _words(element_name(el)))
    ]
    whole = _words(f"{name} {kind}")
    if kind in ("field", "box", "bar") and name == "search":
        # The page's own search field, not the browser's address bar.
        known = [k for k in known if k[1]["role"] == "AXSearchField" or "search" in k[2].split()]
        known = [k for k in known if "address" not in k[2].split()] or known
        return known[0][0] if len(known) == 1 else None

    def longer(said):  # "Run" is "Run 'Main'", not "Run all" or "Run and close"
        more = said[len(name):].split()
        return said.startswith(name + " ") and len(more) <= 3 and not _WIDER.intersection(more)

    def misheard(said):  # never "Unpublish" for "Publish"
        return (len(name) >= 5 and len(said.split()) == len(name.split())
                and all(a[0] == b[0] for a, b in zip(name.split(), said.split()))
                and difflib.SequenceMatcher(None, name, said).ratio() >= 0.86)

    tiers = (
        lambda said: said in (name, whole),
        longer,
        misheard,
    )
    for fits in tiers:
        hits = [(n, el) for n, el, said in known if fits(said)]
        # What is open on top wins over the same name behind it.
        hits = [h for h in hits if h[1].get("layer")] or hits
        if len(hits) > 1 and any(el["role"] not in ("AXCell", "AXRow") for _, el in hits):
            hits = [h for h in hits if h[1]["role"] not in ("AXCell", "AXRow")]
        if hits:
            return hits[0][0] if len(hits) == 1 else None
    return None


def line(target: str, table) -> str | None:
    """`press @"name|kind"` as `press #N` on this table."""
    m = re.fullmatch(r'press @"([^"|]+)\|([^"|]*)"', target)
    n = find(m[1], m[2], table.elements) if m and table else None
    return f"press #{n}" if n else None
