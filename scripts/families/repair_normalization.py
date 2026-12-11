from __future__ import annotations

from shared.models import Action


def dispatch(label: str) -> Action | list[Action] | None:
    lowered = label.lower()
    # One-off raw-source corruptions where a transcript word got merged into its own
    # open/close marker, or a marker's punctuation got garbled/transposed. Each of
    # these exact strings occurs exactly once in the entire corpus (verified against
    # the source files listed below), so an exact match can't misfire on any other,
    # well-formed occurrence of a similar-looking tag.
    if lowered == "<(=>":
        # ICE_Jamaica/Spoken/S1B-001.txt: "...reality of enslavement<(=></}>..." --
        # "(" typo for "/" in the close-normative_equ marker.
        return Action(kind="close", tag="normative_equ")
    if lowered == "<-/>":
        # ICE_Jamaica/Spoken/S2A-053.txt: "<->children<-/>" -- the close marker's
        # "/" and "-" are transposed ("-/" instead of "/-").
        return Action(kind="close", tag="normative_del")
    if lowered == "</-l>":
        # ICE_Jamaica/Written/W1A-004.txt: "<-> privelege </-l> <+> privilege </+>"
        # -- a stray "l" glued onto the close-normative_del marker; the "l" carries
        # no transcript content (the deleted word is "privelege" alone).
        return Action(kind="close", tag="normative_del")
    if lowered == "</-just >":
        # ICE_Canada/Spoken/S1A-088.TXT: "<}> <-> it </-just > <=> it makes </=>" --
        # close-normative_del merged with the next word "just", which belongs
        # outside the deleted span, not inside it.
        return [Action(kind="close", tag="normative_del"), Action(kind="text", text="just")]
    if lowered == "<you /->":
        # ICE_Canada/Spoken/S1B-046.TXT: "<}> <-> <you /-> <=> uh you </=> </}>" --
        # the deleted word "you" merged with the close-normative_del marker.
        return [Action(kind="text", text="you"), Action(kind="close", tag="normative_del")]
    if lowered == "<->":
        return Action(kind="open", tag="normative_del", mode="node_children")
    if lowered == "</->":
        return Action(kind="close", tag="normative_del")
    if lowered in {"<=>", "<=+>"}:
        return Action(kind="open", tag="normative_equ", mode="node_children")
    if lowered in {"</=>", "</=+>"}:
        return Action(kind="close", tag="normative_equ")
    if lowered == "<+>":
        return Action(kind="open", tag="normative_ins", mode="node_children")
    if lowered == "</+>":
        return Action(kind="close", tag="normative_ins")
    if lowered == "<.>":
        return Action(kind="open", tag="incomplete", mode="node_children")
    if lowered in {"</.>", "<./>"}:
        return Action(kind="close", tag="incomplete")
    return None
