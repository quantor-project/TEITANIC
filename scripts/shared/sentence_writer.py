from __future__ import annotations

import re
from pathlib import Path

from lxml import etree

from shared.id_policy import make_paragraph_id, make_sentence_id, sentence_id_speaker
from shared.models import SPEAKER_FAMILY, CleanNode, PreparedParagraph, PreparedText, SentenceBoundary
from shared.word_count import cleaned_lexical_texts, count_words


TEI_NAMESPACE = "http://www.tei-c.org/ns/1.0"
XML_ID = "{http://www.w3.org/XML/1998/namespace}id"
SENTENCE_BEARING_TAGS = {"p", "head", "table"}
FORCED_PAIR_TAGS = {"hi", "note", "s", "unclear"}
# A short atomic reading/correction/mention, never meant to span multiple sentences.
ATOMIC_READING_TAGS = {"unclear", "del", "add", "orig", "reg", "supplied", "q"}
# Inline wrappers whose attributes only classify their content (<surplus
# reason="extra-corpus">): an empty one is not material, unlike e.g. <pause type=...>.
ATTR_ONLY_WRAPPER_TAGS = {"surplus"}
PLACEHOLDER_RE = re.compile(r"\uFFF0(\d+)\uFFF1")
START_CLITIC_RE = re.compile(r"^(?P<leading>\s*)['’](?P<clitic>s|m|re|ve|d|ll)\b", re.IGNORECASE)
MID_SENTENCE_CLITIC_RE = re.compile(
    r"(?P<prefix>\b(?:in|of|for|from|to|with|by|on|at|into|onto|upon|under|over|about|around|through|between|among|within|without)\b)(?P<space>\s+)['’](?P<clitic>s|m|re|ve|d|ll)\b",
    re.IGNORECASE,
)


class SentenceCounter:
    def __init__(self) -> None:
        self.value = 0
        # Speaker of the current spoken unit, set by its SPEAKER_FAMILY boundary.
        self.speaker = ""

    def next_id(self, text_id: str) -> str:
        self.value += 1
        return make_sentence_id(text_id, self.value, self.speaker)


class ParagraphCounter:
    def __init__(self) -> None:
        self.value = 0

    def next_id(self, text_id: str) -> str:
        self.value += 1
        return make_paragraph_id(text_id, self.value)


def build_text_tree(text_item: PreparedText, title: str, source_note: str) -> etree._ElementTree:
    root = etree.Element("TEI")
    file_desc_el = etree.SubElement(etree.SubElement(root, "teiHeader"), "fileDesc")
    etree.SubElement(etree.SubElement(file_desc_el, "titleStmt"), "title").text = title
    etree.SubElement(etree.SubElement(file_desc_el, "publicationStmt"), "p").text = (
        "Cleaned release output from the TEITANIC pipeline."
    )
    etree.SubElement(etree.SubElement(file_desc_el, "sourceDesc"), "p").text = source_note

    text_el = etree.SubElement(root, "text", **{XML_ID: text_item.text_id})
    body_el = etree.SubElement(text_el, "body")
    # No counter: the source has no text-unit markup, so no <s> is written at all.
    sentence_counter = SentenceCounter() if text_item.has_sentence_markup else None
    paragraph_counter = ParagraphCounter()
    paragraphs = [
        paragraph
        for paragraph in inline_unit_internal_headings(text_item.paragraphs)
        # Anchor-only paragraphs (kept for the heading check) and ones a moved heading
        # left empty write nothing.
        if any(segment_has_material(child) for child in paragraph.children)
    ]
    blocks = paragraph_blocks(paragraphs)

    if not any(kind == "head" for kind, _ in blocks):
        # No headings anywhere in this text: keep the simple flat <p>/<s> structure
        # directly under <body> (TEI's "loose" body content model, no <div> needed).
        write_paragraph_blocks(body_el, blocks, text_item.text_id, sentence_counter, paragraph_counter)
        return etree.ElementTree(root)

    # At least one heading: TEI's <body> can hold EITHER loose paragraphs OR a sequence
    # of <div>s, not a mix, so every block (including any leading, headless content)
    # has to live inside some <div>. A new <div> starts at each heading, unless we're
    # still in the (optional) run of heads at the very start of the current <div>.
    current_div_el: etree._Element | None = None
    div_has_paragraph = False
    for kind, children in blocks:
        if kind == "head":
            if current_div_el is None or div_has_paragraph:
                current_div_el = etree.SubElement(body_el, "div")
                div_has_paragraph = False
            head_el = etree.SubElement(current_div_el, "head")
            write_sentence_container(head_el, children, text_item.text_id, sentence_counter)
            if not has_material(head_el):
                current_div_el.remove(head_el)
        else:
            if current_div_el is None:
                current_div_el = etree.SubElement(body_el, "div")
            write_paragraph_blocks(current_div_el, [(kind, children)], text_item.text_id, sentence_counter, paragraph_counter)
            div_has_paragraph = True
    for div_el in list(body_el):
        if not has_material(div_el):
            body_el.remove(div_el)
    return etree.ElementTree(root)


# What may stand directly in <body>/<div> (TEI model.global plus quote); <p> and <head>
# take everything an <s> can hold.
DIV_LEVEL_TAGS = {"note", "gap", "figure", "vocal", "pause", "quote"}


def resolve_wordless_sentences(tree: etree._ElementTree) -> None:
    """An <s> with no words (only a figure, a gap, an editorial note, a laugh, stray
    punctuation, ...) is not a sentence. Inside <p>/<head>, or when its content may stand
    directly in <body>/<div>, the <s> wrapper is removed and the content stays where it
    is; otherwise (extra-corpus <surplus>, <foreign>, bare punctuation between paragraphs)
    the <s> becomes a <p> of its own. An <s> holding only empty formatting
    (<hi rend="italics"/>) is dropped. Sentence and paragraph ids are then renumbered in
    document order. "Words" are the ones the word count counts (shared/word_count.py), so
    this runs after entity decoding (an undecoded "&rdquo;" would count as a word)."""
    for text_el in tree.getroot().iter("text"):
        _resolve_wordless_in_text(text_el, text_el.get(XML_ID, ""))


def _resolve_wordless_in_text(text_el: etree._Element, text_id: str) -> None:
    sentences = list(text_el.iter("s"))
    if not sentences:
        return
    for sentence_el in sentences:
        if count_words(cleaned_lexical_texts(sentence_el)[0]):
            continue
        if not "".join(sentence_el.itertext()).strip() and all(
            element.tag == "hi" and set(element.attrib) <= {"rend"} for element in sentence_el.iterdescendants()
        ):
            _remove_keeping_tail(sentence_el)
        elif sentence_el.getparent().tag in {"p", "head"} or _fits_div_level(sentence_el):
            _unwrap(sentence_el)
        else:
            sentence_el.tag = "p"
    for index, sentence_el in enumerate(text_el.iter("s"), start=1):
        sentence_el.set(XML_ID, make_sentence_id(text_id, index, sentence_id_speaker(sentence_el.get(XML_ID, ""))))
    for index, paragraph_el in enumerate(text_el.iter("p"), start=1):
        paragraph_el.set(XML_ID, make_paragraph_id(text_id, index))


def _remove_keeping_tail(element: etree._Element) -> None:
    previous = element.getprevious()
    if previous is not None:
        previous.tail = (previous.tail or "") + (element.tail or "")
    else:
        parent_el = element.getparent()
        parent_el.text = (parent_el.text or "") + (element.tail or "")
    element.getparent().remove(element)


def _fits_div_level(sentence_el: etree._Element) -> bool:
    if (sentence_el.text or "").strip():
        return False
    return all(child.tag in DIV_LEVEL_TAGS and not (child.tail or "").strip() for child in sentence_el)


def _unwrap(sentence_el: etree._Element) -> None:
    parent_el = sentence_el.getparent()
    index = parent_el.index(sentence_el)
    children = list(sentence_el)
    lead = sentence_el.text or ""
    if not children:
        lead += sentence_el.tail or ""
    else:
        children[-1].tail = (children[-1].tail or "") + (sentence_el.tail or "")
    previous = sentence_el.getprevious()
    if previous is not None:
        previous.tail = (previous.tail or "") + lead
    else:
        parent_el.text = (parent_el.text or "") + lead
    parent_el.remove(sentence_el)
    for offset, child in enumerate(children):
        parent_el.insert(index + offset, child)


HEAD_LIKE_TAGS = {"head", "table"}
ENTITY_RE = re.compile(r"&[A-Za-z0-9#]+;")


def inline_unit_internal_headings(paragraphs: list[PreparedParagraph]) -> list[PreparedParagraph]:
    """A heading that shares its source unit (anchor) with other text -- "<ICE-IND:W2A-030#14:1>
    <h> The Western Hilly Region </h> comprises isolated hills ...", "B) <h> SHAHU SAMSHODHAN
    KENDRA </h>" -- becomes <hi rend="head"> inside that unit's sentence instead of a <head>
    block of its own: TEI allows no <head> inside <s>, and as a block it would cut the unit
    into two sentences. If the rest of the unit is in another block outside any source <p>,
    the heading moves to the start (heading first) or end (text first) of that block's part
    of the unit. Headings next to a source <p>, before the first anchor, or containing an
    anchor, and units with no words besides headings and tables, are left as they are."""
    rows = [lift_sentence_bearing(paragraph.children) for paragraph in paragraphs]
    unit_of: list[list[int | None]] = []
    unit = 0
    for children in rows:
        units_here: list[int | None] = []
        for child in children:
            if isinstance(child, SentenceBoundary):
                # A speaker mark starts no new unit (the anchor, where there is one, does).
                unit += child.family != SPEAKER_FAMILY
                units_here.append(None)
            else:
                units_here.append(unit)
        unit_of.append(units_here)
    if unit == 0:
        return paragraphs

    def words_in(item: str | CleanNode | SentenceBoundary) -> int:
        if isinstance(item, str):
            return count_words(ENTITY_RE.sub(" ", item))
        if isinstance(item, SentenceBoundary) or item.tag in {"desc", "reg", "head", "table"}:
            return 0
        if item.tag == "note" and item.attrs.get("type") == "editorial":
            return 0
        return sum(words_in(child) for child in item.children)

    def contains_boundary(item: CleanNode) -> bool:
        return any(isinstance(c, SentenceBoundary) or (isinstance(c, CleanNode) and contains_boundary(c)) for c in item.children)

    moves: list[tuple[int, int, str, int]] = []  # (row, index, "here"/"before"/"after", target row)
    for row_index, children in enumerate(rows):
        for index, child in enumerate(children):
            unit_here = unit_of[row_index][index]
            if not (isinstance(child, CleanNode) and child.tag == "head") or not unit_here or contains_boundary(child):
                continue
            same_row = any(unit_of[row_index][i] == unit_here and words_in(c) for i, c in enumerate(children) if i != index)
            if same_row:
                moves.append((row_index, index, "here", row_index))
                continue
            before = next((r for r in range(row_index - 1, -1, -1) if any(u == unit_here and words_in(c) for u, c in zip(unit_of[r], rows[r]))), None)
            after = next((r for r in range(row_index + 1, len(rows)) if any(u == unit_here and words_in(c) for u, c in zip(unit_of[r], rows[r]))), None)
            # Never into a source <p>: "<ICE-HK:W2A-031#155:1> ... the best . </p> <h> 4.3
            # Special Requirement ... </h>" is a heading the compilers gave no anchor, not
            # part of unit 155. Text outside any <p> ("<ICE-IND:W1B-019#15:1> B) <h> SHAHU
            # ...") runs straight on into the heading.
            if before is not None:
                if not paragraphs[before].in_source_paragraph:
                    moves.append((row_index, index, "end_of_unit", before))
            elif after is not None and not paragraphs[after].in_source_paragraph:
                moves.append((row_index, index, "start_of_unit", after))
    if not moves:
        return paragraphs

    new_rows = [list(children) for children in rows]
    new_units = [list(units) for units in unit_of]
    # Remove moved headings first (from the back, so indexes stay valid), then insert.
    inserts: list[tuple[str, int, int, CleanNode]] = []
    for row_index, index, where, target in sorted(moves, key=lambda m: (m[0], m[1]), reverse=True):
        heading = new_rows[row_index][index]
        inline = CleanNode(tag="hi", attrs={"rend": "head"}, children=heading.children)
        if where == "here":
            new_rows[row_index][index] = inline
            continue
        unit_here = new_units[row_index][index]
        del new_rows[row_index][index]
        del new_units[row_index][index]
        inserts.append((where, target, unit_here, inline))
    for where, target, unit_here, inline in sorted(inserts, key=lambda m: m[2], reverse=True):
        positions = [i for i, u in enumerate(new_units[target]) if u == unit_here]
        at = positions[-1] + 1 if where == "end_of_unit" else positions[0]
        new_rows[target][at:at] = [" ", inline, " "] if where == "end_of_unit" else [inline, " "]
        new_units[target][at:at] = [unit_here] * (3 if where == "end_of_unit" else 2)
    return [
        PreparedParagraph(children=merge_adjacent_text(children), in_source_paragraph=paragraph.in_source_paragraph)
        for children, paragraph in zip(new_rows, paragraphs)
    ]


def paragraph_blocks(paragraphs: list[PreparedParagraph]) -> list[tuple[str, list[str | CleanNode | SentenceBoundary]]]:
    """Split each paragraph's content at embedded <head>/<table> boundaries, so a
    heading or table that appeared mid-paragraph in the source becomes its own block
    instead of nesting inside a <p> (neither is a legal <p> child in real TEI). A
    <head>/<table> nested inside ANOTHER <head>/<table> -- e.g. a sub-heading or byline
    nested inside a headline in the source -- is recursively pulled out to its own
    sibling block too, however deep the nesting goes, since neither element may legally
    contain another. Content on either side stays as separate blocks (never merged
    across the original paragraph boundaries): "p" blocks for paragraphs that were a <p>
    in the source, "s" blocks (sentences written straight into <body>/<div>) otherwise."""
    blocks: list[tuple[str, list[str | CleanNode | SentenceBoundary]]] = []
    for paragraph in paragraphs:
        blocks.extend(_extract_head_like_blocks(paragraph.children, "p" if paragraph.in_source_paragraph else "s"))
    return blocks


def _extract_head_like_blocks(
    children: list[str | CleanNode | SentenceBoundary],
    text_kind: str,
) -> list[tuple[str, list[str | CleanNode | SentenceBoundary]]]:
    blocks: list[tuple[str, list[str | CleanNode | SentenceBoundary]]] = []
    buffer: list[str | CleanNode | SentenceBoundary] = []
    for item in lift_sentence_bearing(children):
        if isinstance(item, CleanNode) and item.tag in HEAD_LIKE_TAGS:
            if buffer:
                blocks.append((text_kind, buffer))
                buffer = []
            if item.tag == "head":
                # Only <head>'s children get inspected for illegal nesting: a <table>'s
                # single <head> caption child is always our own retargeting output, and
                # is meant to stay nested (that's the whole point of the caption).
                own_content, nested_blocks = _split_head_like_nesting(item.children)
            else:
                own_content, nested_blocks = item.children, []
            blocks.append((item.tag, own_content))
            blocks.extend(nested_blocks)
            continue
        buffer.append(item)
    if buffer:
        blocks.append((text_kind, buffer))
    return blocks


def _split_head_like_nesting(
    children: list[str | CleanNode | SentenceBoundary],
) -> tuple[list[str | CleanNode | SentenceBoundary], list[tuple[str, list[str | CleanNode | SentenceBoundary]]]]:
    """Within a <head>'s own children, pull out any further nested <head>/<table> as
    separate sibling blocks (recursively), returning this node's own remaining content
    plus the extracted blocks in document order."""
    own: list[str | CleanNode | SentenceBoundary] = []
    nested_blocks: list[tuple[str, list[str | CleanNode | SentenceBoundary]]] = []
    for item in lift_sentence_bearing(children):
        if isinstance(item, CleanNode) and item.tag in HEAD_LIKE_TAGS:
            if item.tag == "head":
                inner_own, inner_nested = _split_head_like_nesting(item.children)
            else:
                inner_own, inner_nested = item.children, []
            nested_blocks.append((item.tag, inner_own))
            nested_blocks.extend(inner_nested)
            continue
        own.append(item)
    return own, nested_blocks


def write_paragraph_blocks(
    parent_el: etree._Element,
    blocks: list[tuple[str, list[str | CleanNode | SentenceBoundary]]],
    text_id: str,
    sentence_counter: SentenceCounter | None,
    paragraph_counter: ParagraphCounter,
) -> None:
    for kind, children in blocks:
        if kind == "p":
            paragraph_el = etree.SubElement(parent_el, "p")
            write_sentence_container(paragraph_el, children, text_id, sentence_counter)
            if not has_material(paragraph_el):
                parent_el.remove(paragraph_el)
                continue
            # Numbered only once kept, so dropped empty paragraphs leave no id gaps.
            paragraph_el.set(XML_ID, paragraph_counter.next_id(text_id))
        elif kind == "s":
            # No <p> in the source (spoken text units, GB/EA rows, written text outside
            # any <p>): the sentences go straight into <body>/<div>, which our schema
            # allows by making <s> a member of model.divPart.
            write_sentence_container(parent_el, children, text_id, sentence_counter)
        elif kind == "table":
            write_table_block(parent_el, children, text_id, sentence_counter)


def write_table_block(
    parent_el: etree._Element,
    children: list[str | CleanNode | SentenceBoundary],
    text_id: str,
    sentence_counter: SentenceCounter | None,
) -> None:
    table_el = etree.SubElement(parent_el, "table")
    for child in children:
        if isinstance(child, CleanNode) and child.tag == "head":
            head_el = etree.SubElement(table_el, "head")
            write_sentence_container(head_el, child.children, text_id, sentence_counter)
            if not has_material(head_el):
                table_el.remove(head_el)
    if not has_material(table_el):
        parent_el.remove(table_el)


def write_xml(tree: etree._ElementTree, output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    xml_text = etree.tostring(tree, encoding="unicode", pretty_print=True)
    xml_text = force_paired_tags(xml_text)
    # Declared here (post-serialization) rather than on the in-memory tree so every
    # other module can keep comparing bare tag names ("p", "s", "TEI", ...); readers
    # that need namespace-aware tags re-parse with shared.xml_io.parse_xml, which
    # strips this declaration straight back off.
    xml_text = xml_text.replace("<TEI>", f'<TEI xmlns="{TEI_NAMESPACE}">', 1)
    output_path.write_text(xml_text.rstrip() + "\n", encoding="utf-8", newline="\n")


def write_sentence_container(
    container_el: etree._Element,
    children: list[str | CleanNode | SentenceBoundary],
    text_id: str,
    counter: SentenceCounter | None,
) -> None:
    lifted = lift_sentence_bearing(children)
    current_segments: list[str | CleanNode] = []
    for child in lifted:
        if isinstance(child, SentenceBoundary):
            flush_sentence_segments(container_el, current_segments, text_id, counter)
            current_segments = []
            if child.family == SPEAKER_FAMILY and counter is not None:
                counter.speaker = child.speaker
            continue
        if isinstance(child, CleanNode) and child.tag in SENTENCE_BEARING_TAGS:
            flush_sentence_segments(container_el, current_segments, text_id, counter)
            current_segments = []
            nested_el = etree.SubElement(container_el, child.tag, **child.attrs)
            write_sentence_container(nested_el, child.children, text_id, counter)
            if not has_material(nested_el):
                container_el.remove(nested_el)
            continue
        if not segment_has_material(child):
            continue
        current_segments.append(child)
    flush_sentence_segments(container_el, current_segments, text_id, counter)
    for element in list(container_el):
        if element.tag == "s" and not has_material(element):
            container_el.remove(element)


def lift_sentence_bearing(children: list[str | CleanNode | SentenceBoundary]) -> list[str | CleanNode | SentenceBoundary]:
    output: list[str | CleanNode | SentenceBoundary] = []
    for child in children:
        if isinstance(child, (str, SentenceBoundary)):
            output.append(child)
            continue
        lifted_children = lift_sentence_bearing(child.children)
        node = CleanNode(tag=child.tag, attrs=dict(child.attrs), children=lifted_children)
        if node.tag in SENTENCE_BEARING_TAGS:
            output.append(node)
            continue
        output.extend(split_inline_node(node))
    return merge_adjacent_text(output)


def split_inline_node(node: CleanNode) -> list[str | CleanNode | SentenceBoundary]:
    if not node.children:
        return [node]
    absorb_boundary = node.tag in ATOMIC_READING_TAGS
    pieces: list[str | CleanNode | SentenceBoundary] = []
    buffer: list[str | CleanNode | SentenceBoundary] = []
    for child in node.children:
        if isinstance(child, SentenceBoundary):
            if absorb_boundary:
                # A single atomic reading/correction (not a genuine multi-sentence span):
                # an embedded boundary here is markup noise (e.g. tangled <}>...<->...<#>
                # ...</->...</}> source), not a real sentence break -- drop it rather than
                # fragmenting the node and scattering its content across sentences.
                continue
            if buffer:
                pieces.append(CleanNode(tag=node.tag, attrs=dict(node.attrs), children=buffer))
                buffer = []
            pieces.append(child)
            continue
        if isinstance(child, CleanNode) and child.tag in SENTENCE_BEARING_TAGS:
            if buffer:
                pieces.append(CleanNode(tag=node.tag, attrs=dict(node.attrs), children=buffer))
                buffer = []
            pieces.append(child)
            continue
        buffer.append(child)
    if buffer or not pieces:
        pieces.append(CleanNode(tag=node.tag, attrs=dict(node.attrs), children=buffer))
    return pieces


def merge_adjacent_text(children: list[str | CleanNode | SentenceBoundary]) -> list[str | CleanNode | SentenceBoundary]:
    merged: list[str | CleanNode | SentenceBoundary] = []
    for child in children:
        if isinstance(child, str):
            if not child:
                continue
            if merged and isinstance(merged[-1], str):
                merged[-1] += child
            else:
                merged.append(child)
            continue
        merged.append(child)
    return merged


def flush_sentence_segments(
    container_el: etree._Element,
    segments: list[str | CleanNode],
    text_id: str,
    counter: SentenceCounter | None,
) -> None:
    normalized_segments = normalize_sentence_segments(segments)
    if not any(segment_has_material(segment) for segment in normalized_segments):
        return
    if counter is None:
        last_child = container_el[-1] if len(container_el) else None
        for segment in normalized_segments:
            last_child = append_inline_segment(container_el, last_child, segment)
        return
    sentence_el = etree.SubElement(container_el, "s", **{XML_ID: counter.next_id(text_id)})
    last_child: etree._Element | None = None
    for segment in normalized_segments:
        last_child = append_inline_segment(sentence_el, last_child, segment)
    if not has_material(sentence_el):
        container_el.remove(sentence_el)


def append_inline_segment(
    parent_el: etree._Element,
    last_child: etree._Element | None,
    segment: str | CleanNode,
) -> etree._Element | None:
    if isinstance(segment, str):
        if not segment:
            return last_child
        if last_child is None:
            parent_el.text = (parent_el.text or "") + segment
        else:
            last_child.tail = (last_child.tail or "") + segment
        return last_child
    element = etree.SubElement(parent_el, segment.tag, **segment.attrs)
    local_last: etree._Element | None = None
    for child in segment.children:
        local_last = append_inline_segment(element, local_last, child)
    return element


def normalize_sentence_segments(segments: list[str | CleanNode]) -> list[str | CleanNode]:
    return normalize_segments(segments)


def normalize_segments(segments: list[str | CleanNode | SentenceBoundary]) -> list[str | CleanNode | SentenceBoundary]:
    if not segments:
        return []
    placeholders: list[CleanNode] = []
    text_parts: list[str] = []
    for segment in segments:
        if isinstance(segment, str):
            text_parts.append(segment)
            continue
        if isinstance(segment, SentenceBoundary):
            continue
        placeholders.append(clone_clean_node(segment))
        text_parts.append(f"\uFFF0{len(placeholders) - 1}\uFFF1")
    combined = "".join(text_parts)
    combined = replace_start_clitic(combined, placeholders)
    combined = replace_mid_sentence_clitics(combined, placeholders)
    return materialize_segments(combined, placeholders)


def replace_start_clitic(text: str, placeholders: list[CleanNode]) -> str:
    match = START_CLITIC_RE.match(text)
    if not match:
        return text
    replacement = match.group("leading") + placeholder_for_node(placeholders, missing_token_node())
    return replacement + text[match.end():]


def replace_mid_sentence_clitics(text: str, placeholders: list[CleanNode]) -> str:
    def repl(match: re.Match[str]) -> str:
        return match.group("prefix") + match.group("space") + placeholder_for_node(placeholders, missing_token_node())

    return MID_SENTENCE_CLITIC_RE.sub(repl, text)


def materialize_segments(text: str, placeholders: list[CleanNode]) -> list[str | CleanNode]:
    materialized: list[str | CleanNode] = []
    last = 0
    for match in PLACEHOLDER_RE.finditer(text):
        if match.start() > last:
            literal = text[last:match.start()]
            if literal:
                materialized.append(literal)
        materialized.append(placeholders[int(match.group(1))])
        last = match.end()
    if last < len(text):
        literal = text[last:]
        if literal:
            materialized.append(literal)
    return merge_adjacent_text(materialized)


def placeholder_for_node(placeholders: list[CleanNode], node: CleanNode) -> str:
    placeholders.append(node)
    return f"\uFFF0{len(placeholders) - 1}\uFFF1"


def missing_token_node() -> CleanNode:
    return CleanNode(tag="unclear", attrs={"reason": "missing", "cert": "0.0"}, children=["missing token"])


def clone_clean_node(node: CleanNode) -> CleanNode:
    if node.tag == "desc":
        # <desc> content is already finalized flat text (TEI's <desc> doesn't allow
        # element children like <unclear>); don't let clitic-repair inject one here.
        return CleanNode(tag=node.tag, attrs=dict(node.attrs), children=list(node.children))
    return CleanNode(
        tag=node.tag,
        attrs=dict(node.attrs),
        children=[item for item in normalize_segments(node.children) if not isinstance(item, SentenceBoundary)],
    )


def segment_has_material(segment: str | CleanNode | SentenceBoundary) -> bool:
    if isinstance(segment, str):
        return bool(segment.strip())
    if isinstance(segment, SentenceBoundary):
        return False
    if segment.attrs and segment.tag not in ATTR_ONLY_WRAPPER_TAGS:
        return True
    return any(segment_has_material(child) for child in segment.children)


def has_material(element: etree._Element) -> bool:
    if element.text and element.text.strip():
        return True
    if element.attrib and element.tag not in ATTR_ONLY_WRAPPER_TAGS:
        return True
    for child in element:
        if has_material(child):
            return True
        if child.tail and child.tail.strip():
            return True
    return False


def force_paired_tags(xml_text: str) -> str:
    for tag in sorted(FORCED_PAIR_TAGS):
        xml_text = re.sub(rf"<{tag}(\b[^>]*)/>", rf"<{tag}\1></{tag}>", xml_text)
    return xml_text
