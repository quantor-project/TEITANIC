from __future__ import annotations

from shared.models import Action


def dispatch(label: str) -> Action | None:
    lowered = label.lower()
    if lowered == "<o>":
        return Action(kind="open", tag="untranscribed", mode="node_children")
    if lowered in {"</o>", "<o/>"}:
        return Action(kind="close", tag="untranscribed")
    return None

