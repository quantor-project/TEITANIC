from __future__ import annotations

import re

from shared.models import Action


EDITORIAL_OPEN_RE = re.compile(r"^<&(?P<payload>[^>]*)>$", re.IGNORECASE)
EDITORIAL_CLOSE_RE = re.compile(r"^</&(?P<payload>[^>]*)>$", re.IGNORECASE)


def dispatch(label: str) -> Action | None:
    close_match = EDITORIAL_CLOSE_RE.match(label)
    if close_match:
        return Action(kind="close", tag="editorialcomment")
    open_match = EDITORIAL_OPEN_RE.match(label)
    if not open_match:
        return None
    payload = open_match.group("payload").strip()
    default_payload = payload if payload else None
    return Action(
        kind="open",
        tag="editorialcomment",
        mode="node_children",
        default_payload=default_payload,
    )

