"""Word counting for the XML writer (a sentence with no countable word is merged or dropped)."""
from __future__ import annotations

import re

from lxml import etree


# Unicode letter/number tokens, which may contain internal hyphens or apostrophes; the ICE
# clitics 's, 'm, 're, 've, 'll, 'd and n't count as separate tokens.
WORD_TOKEN_RE = re.compile(
    r"(?i)(?:n't|'s|'m|'re|'ve|'ll|'d)\b|[^\W_]+(?:[-'][^\W_]+)*",
    re.UNICODE,
)

MAIN_LEXICAL_ATTRS: dict[str, tuple[str, ...]] = {}
AUX_UNTRANSCRIBED_ATTRS = {"vocal": ("type",)}

# Elements whose text is not corpus text: desc describes omitted material (inside
# gap/figure/table); reg is the normalised alternative in <choice><orig/><reg/></choice>
# (ICE <+>), the running text being <orig>; <note type="editorial"> is a compilers'
# comment (ICE <&>). Footnotes (<note>) and marginalia (<note place="margin">) are the
# author's own text and count as corpus text.
AUX_TEXT_TAGS = {"desc", "reg"}
AUX_NOTE_TYPES = {"editorial"}


def count_words(text: str) -> int:
    return len(WORD_TOKEN_RE.findall(text))


def cleaned_lexical_texts(text_el: etree._Element) -> tuple[str, str]:
    """(corpus text, non-corpus text) of an element, each joined with spaces."""
    main_parts: list[str] = []
    aux_parts: list[str] = []
    append_cleaned_lexical_texts(text_el, main_parts, aux_parts)
    return (" ".join(main_parts), " ".join(aux_parts))


def is_aux_text_element(element: etree._Element) -> bool:
    if element.tag in AUX_TEXT_TAGS:
        return True
    return element.tag == "note" and element.attrib.get("type") in AUX_NOTE_TYPES


def append_cleaned_lexical_texts(element: etree._Element, main_parts: list[str], aux_parts: list[str], in_aux: bool = False) -> None:
    in_aux = in_aux or is_aux_text_element(element)
    target_parts = aux_parts if in_aux else main_parts
    if element.text:
        target_parts.append(element.text)
    for attr_name in MAIN_LEXICAL_ATTRS.get(element.tag, ()):
        value = element.attrib.get(attr_name, "")
        if value:
            main_parts.append(value)
    for attr_name in AUX_UNTRANSCRIBED_ATTRS.get(element.tag, ()):
        value = element.attrib.get(attr_name, "")
        if value:
            aux_parts.append(value)
    for child in element:
        append_cleaned_lexical_texts(child, main_parts, aux_parts, in_aux)
        if child.tail:
            target_parts.append(child.tail)
