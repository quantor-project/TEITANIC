from __future__ import annotations

import re

from shared.models import CleanNode, SentenceBoundary


# Vocabulary observed in the actual ICE <O>...</O> spoken content (frequency-ranked
# sample across all spoken corpora). Anything not matching falls back to <gap>, so an
# unrecognized variant never gets silently misclassified as a vocal sound.
ANTHROPOPHONIC_TERMS = {
    "laugh", "laughs", "laughter", "chuckle", "chuckles",
    "cough", "coughs", "sigh", "sighs", "sniff", "sniffs",
    "inhale", "inhales", "exhale", "exhales", "breath",
    "tut", "clears throat", "applause", "music", "noise",
    "all laugh", "laugh starts", "laugh ends",
}

# Vocabulary observed in the actual ICE <O>...</O> written content.
FIGURE_TERMS = {
    "photo", "photos", "photograph", "photographs",
    "picture", "pictures", "caption", "captions",
    "illustration", "illustrations", "drawing", "drawings",
    "diagram", "diagrams", "graph", "graphs", "figure", "figures",
}
LEADING_ARTICLE_RE = re.compile(r"^(?:a|an|the)\s+")

ClsChild = "str | CleanNode | SentenceBoundary"


def retarget_children(children: list, channel: str) -> list:
    return _pair_normative(_pair_discontinuous([_retarget_item(item, channel) for item in children]))


NORMATIVE_REG_TAGS = {"normative_ins"}


def _pair_normative(children: list) -> list:
    # ICE normative corrections, <}> ... </}> (the wrapper itself is dropped earlier):
    # - <-> marks words that were said/written but that a normalised version leaves out.
    # - <+> marks words the compilers added that were never said/written:
    #   "<}> <-> gonna </-> <+> going to </+> </}>" ->
    #   <choice><orig>gonna</orig><reg>going to</reg></choice>. The added form must stay
    #   inside <choice>: as a separate element after it, a parser reading the running text
    #   saw "gonna going to". Whitespace between the halves is dropped.
    # - <=> marks words that WERE said, the part kept in the normalised version after a
    #   repetition or false start: "<}> <-> they </-> <=> they </=> </}>" (the speaker said
    #   "they they"). Its content is ordinary text, not an alternative:
    #   <choice><orig>they</orig><reg/></choice> they. Reading <orig> gives what was
    #   said, reading <reg> the normalised "they".
    # A <-> with no <+> gets an empty <reg/>; a <+> with no <-> gets an empty <orig/>.
    output: list = []
    index = 0
    while index < len(children):
        item = children[index]
        if isinstance(item, CleanNode) and item.tag == "normative_equ":
            output.extend(item.children)
            index += 1
            continue
        if isinstance(item, CleanNode) and item.tag in {"normative_del", *NORMATIVE_REG_TAGS}:
            orig_children: list = []
            if item.tag == "normative_del":
                orig_children = item.children
                index += 1
            reg_children: list = []
            while True:
                next_index = index
                while next_index < len(children) and isinstance(children[next_index], str) and not children[next_index].strip():
                    next_index += 1
                partner = children[next_index] if next_index < len(children) else None
                if not (isinstance(partner, CleanNode) and partner.tag in NORMATIVE_REG_TAGS):
                    break
                reg_children.extend(partner.children)
                index = next_index + 1
            output.append(
                CleanNode(
                    tag="choice",
                    attrs={},
                    children=[
                        CleanNode(tag="orig", attrs={}, children=orig_children),
                        CleanNode(tag="reg", attrs={}, children=reg_children),
                    ],
                )
            )
            continue
        output.append(item)
        index += 1
    return output


def _pair_discontinuous(children: list) -> list:
    # "<(> o' bloody clock </(> <)> bloody o'clock </)>" -> "o' bloody clock": the form as
    # written or spoken stays as plain text, the normalized form is dropped
    # (entscheidung_ice-tags.xlsx: <(> "remove tag, keep corpus text", <)> "remove tag
    # and contents").
    output: list = []
    for item in children:
        if isinstance(item, CleanNode) and item.tag == "discontinuous":
            output.extend(item.children)
        elif isinstance(item, CleanNode) and item.tag == "discontinuous_reg":
            continue
        else:
            output.append(item)
    return output


def _retarget_item(item, channel: str):
    if isinstance(item, (str, SentenceBoundary)):
        return item
    node = CleanNode(tag=item.tag, attrs=dict(item.attrs), children=retarget_children(item.children, channel))
    if node.tag == "unclear":
        return _with_cert(node, cert="0.0", channel=channel)
    if node.tag == "uncertain":
        return _with_cert(CleanNode(tag="unclear", attrs=node.attrs, children=node.children), cert="0.5", channel=channel)
    if node.tag == "editorialcomment":
        return CleanNode(tag="note", attrs={"type": "editorial"}, children=node.children)
    if node.tag == "incomplete":
        return CleanNode(tag="del", attrs={"cause": "repetition"}, children=node.children)
    # normative_del/_equ/_ins stay as they are here; _pair_normative() turns them into
    # <choice><orig/><reg/></choice> (and <=> into plain text) once their siblings are known.
    if node.tag == "untranscribed":
        return _retarget_untranscribed(node, channel)
    if node.tag == "supplied":
        # Every <@> (changed name or word) is marked reason="pseudonymization"
        # (ICE-Tags.ods), also an empty one, an anonymised name with no pseudonym (ICE_NIG
        # <x-anonym-x/>, ICE_EA <name/>/<number/>/...): without the attribute the sentence
        # writer would drop it as content-free, losing the fact that a name was there.
        return CleanNode(tag="supplied", attrs={**node.attrs, "reason": "pseudonymization"}, children=node.children)
    return node


def _with_cert(unclear_node: CleanNode, cert: str, channel: str) -> CleanNode:
    reason = "inaudible" if channel == "spoken" else "illegible"
    attrs = dict(unclear_node.attrs)
    attrs.setdefault("reason", reason)
    attrs["cert"] = cert
    return CleanNode(tag="unclear", attrs=attrs, children=unclear_node.children)


def _retarget_untranscribed(node: CleanNode, channel: str) -> CleanNode:
    normalized = _normalize(_plain_text(node.children))
    if channel == "spoken":
        if normalized in ANTHROPOPHONIC_TERMS:
            # @type is a token datatype (no whitespace allowed).
            return CleanNode(tag="vocal", attrs={"type": normalized.replace(" ", "-")}, children=[])
        return _gap(node.children, reason="irrelevant")
    if "table" in normalized:
        # <table>'s content model doesn't allow <desc> at all, only a <head> caption
        # (real row/cell data would need modules we haven't included and don't have
        # data for). sentence_writer.py promotes the whole <table> out to a <div>/<body>
        # sibling and renders this nested "head" as a real <head> child.
        return CleanNode(tag="table", attrs={}, children=[CleanNode(tag="head", attrs={}, children=node.children)])
    if LEADING_ARTICLE_RE.sub("", normalized) in FIGURE_TERMS:
        return CleanNode(tag="figure", attrs={}, children=[_desc(node.children)])
    return _gap(node.children, reason="irrelevant")


def _gap(desc_children: list, reason: str) -> CleanNode:
    return CleanNode(tag="gap", attrs={"reason": reason}, children=[_desc(desc_children)])


def _desc(children: list) -> CleanNode:
    # <desc> is TEI's "short description" element -- it doesn't allow rich transcription
    # apparatus (pause/unclear/del/gap/note/...) as children, only a handful of inline
    # elements (hi/foreign/quote/q/...). Source markup nested inside an untranscribed <O>
    # span (a pause or an unclear stretch within it, say) is common enough that we just
    # flatten everything to plain text here rather than only doing this for special cases.
    text = re.sub(r"\s+", " ", _plain_text(children)).strip()
    return CleanNode(tag="desc", attrs={}, children=[text] if text else [])


def _plain_text(children: list) -> str:
    parts: list[str] = []
    for child in children:
        if isinstance(child, str):
            parts.append(child)
        elif isinstance(child, CleanNode):
            parts.append(_plain_text(child.children))
    return " ".join(parts)


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip(" .,!?;:").lower()
