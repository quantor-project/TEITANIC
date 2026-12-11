from __future__ import annotations

import re

from shared.models import Action


STANDALONE_UNCLEAR_RE = re.compile(r"^<unclear-(?P<label>[a-z-]+)>$", re.IGNORECASE)
RAW_UNCERTAIN_OPEN_RE = re.compile(r"^<\?(?P<payload>[^>]*)>$")
RAW_UNCERTAIN_CLOSE_RE = re.compile(r"^</\?(?P<payload>[^>]*)>$")


def dispatch(label: str) -> Action | None:
    match = STANDALONE_UNCLEAR_RE.match(label)
    if match:
        return Action(kind="self", tag="unclear", attrs={"extent": normalize_descriptor(match.group("label"))})
    match = RAW_UNCERTAIN_CLOSE_RE.match(label)
    if match:
        return Action(kind="close", tag="uncertain")
    match = RAW_UNCERTAIN_OPEN_RE.match(label)
    if match:
        payload = match.group("payload").strip()
        if not payload:
            return Action(kind="open", tag="uncertain", mode="node_children")
        return Action(
            kind="open",
            tag="uncertain",
            mode="node_children",
            default_payload=payload,
        )
    return None


def normalize_descriptor(value: str) -> str:
    return re.sub(r"\s+", " ", value.replace("-", " ").replace("_", " ")).strip()

