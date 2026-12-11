from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from lxml import etree

from shared.audit import (
    double_escaped_leftover_rows,
    literal_ampersand_rows,
    partial_residue_detailed_rows,
    suspicious_apostrophe_detailed_rows,
    true_unresolved_semicolon_detailed_rows,
)
from shared.xml_io import parse_xml


SENTENCE_BEARING_TAGS = {"p", "surplus", "head"}
FORCED_PAIR_TAGS = {"hi", "note", "s", "unclear"}
KNOWN_OUTPUT_TAGS = {
    "TEI",
    "ref",
    "add",
    "anomaly",
    "body",
    "choice",
    "del",
    "desc",
    "div",
    "fileDesc",
    "figure",
    "foreign",
    "gap",
    "head",
    "hi",
    "metadata",
    "note",
    "orig",
    "p",
    "pause",
    "pending",
    "publicationStmt",
    "q",
    "quote",
    "reg",
    "repair",
    "s",
    "sourceDesc",
    "speaker_marker",
    "structural",
    "supplied",
    "surplus",
    "table",
    "teiHeader",
    "text",
    "title",
    "titleStmt",
    "unclear",
    "vocal",
}
BAD_RAW_PATTERNS = ["<ICE-", "<$", "<I>", "</I>", "\uFFF0", "\uFFF1", "<entity"]
SOURCE_BOUNDARY_LEAK_RE = re.compile(r"<ICE-[^>]+>|<#(?:X?\d+:\d+(?::[^>:\s]+)?|\s*)>", re.IGNORECASE)
SOURCE_BOUNDARY_RAW_LEAK_RE = re.compile(r"&lt;ICE-|&lt;#|<ICE-|<#", re.IGNORECASE)
SPEAKER_MARKER_FRAGMENT_RE = re.compile(r"&lt;\$\s*[A-Za-z][A-Za-z0-9?]*|<\$\s*[A-Za-z][A-Za-z0-9?]*")


def validate_xml_file(xml_path: Path, corpus_name: str = "") -> dict[str, object]:
    raw_xml = xml_path.read_text(encoding="utf-8")
    errors: list[str] = []
    tree = parse_xml(xml_path)
    root = tree.getroot()

    if raw_xml.lstrip().startswith("<?xml"):
        errors.append("XML declaration must be omitted in the output.")
    if root.tag != "TEI":
        errors.append("Root element is not <TEI>.")

    corpus_match = re.match(r"^(ice_[a-z]+)_(spoken|written)$", corpus_name)
    if not corpus_match:
        errors.append(f"Unexpected corpus name format: {corpus_name!r}")
        text_id_re = re.compile(r"^$")
        paragraph_id_re = re.compile(r"^$")
        sentence_id_re = re.compile(r"^$")
    else:
        text_prefix = corpus_match.group(1)
        # File-id shape: either the classic ICE "[sw]\d[a-z]\d{3}" pattern (e.g. "s1a021"),
        # or the generic sanitized-lowercase-alphanumeric fallback shared/id_policy.py's
        # canonical_file_id_from_name() produces for corpora with non-ICE-standard
        # filenames (e.g. ICE Nigeria's "bdis01", "ahum01" -- see extractors/nig.py).
        file_id_shape = r"(?:[sw]\d[a-z]\d{3}|[a-z0-9]+)"
        text_id_re = re.compile(rf"^{text_prefix}_{file_id_shape}_t\d+$")
        paragraph_id_re = re.compile(rf"^({text_prefix}_{file_id_shape}_t\d+)_p(\d+)$")
        # Spoken sentences end in the speaker: "..._s6_a" (shared/id_policy.py).
        sentence_id_re = re.compile(rf"^({text_prefix}_{file_id_shape}_t\d+)_s(\d+)(?:_[a-z]+)?$")

    ids: list[str] = []
    text_indexes_by_file: dict[str, list[int]] = defaultdict(list)
    paragraph_indexes_by_text: dict[str, list[int]] = defaultdict(list)
    sentence_indexes_by_text: dict[str, list[int]] = defaultdict(list)

    for element in root.iter():
        if element.tag not in KNOWN_OUTPUT_TAGS:
            errors.append(f"Unexpected output tag: <{element.tag}>")
        if "id" in element.attrib:
            ids.append(element.attrib["id"])

        if element.tag == "text":
            text_id = element.attrib.get("id", "")
            if not text_id_re.match(text_id):
                errors.append(f"Unexpected text id format: {text_id}")
            if "_spoken_" in text_id or "_written_" in text_id or "_x" in text_id or text_id.lower() != text_id:
                errors.append(f"Illegal text id fragment: {text_id}")
            match = re.match(r"^(ice_[a-z]+_[sw]\d[a-z]\d{3})_t(\d+)$", text_id)
            if match:
                text_indexes_by_file[match.group(1)].append(int(match.group(2)))
            if element.getparent() is not root:
                errors.append(f"<text> is not a direct child of <TEI>: {text_id}")

        if element.tag == "p" and has_ancestor(element, "teiHeader"):
            continue

        if element.tag == "p":
            p_id = element.attrib.get("id", "")
            if "_spoken_" in p_id or "_written_" in p_id or "_x" in p_id or p_id.lower() != p_id:
                errors.append(f"Illegal paragraph id fragment: {p_id}")
            match = paragraph_id_re.match(p_id)
            if not match:
                errors.append(f"Unexpected paragraph id format: {p_id}")
            else:
                paragraph_indexes_by_text[match.group(1)].append(int(match.group(2)))
                ancestor_text = ancestor_id(element, "text")
                if ancestor_text and match.group(1) != ancestor_text:
                    errors.append(f"Paragraph id prefix does not match ancestor text id: {p_id}")
            if element.getparent() is None or element.getparent().tag not in {"body", "div"}:
                errors.append(f"<p> is not a direct child of <body> or <div>: {p_id}")

        if element.tag == "s":
            s_id = element.attrib.get("id", "")
            # The speaker suffix may be "_x" (<$X>); only the part before it is checked.
            s_id_base = re.sub(r"(_s\d+)_[a-z]+$", r"\1", s_id)
            if "_spoken_" in s_id_base or "_written_" in s_id_base or "_x" in s_id_base or s_id.lower() != s_id:
                errors.append(f"Illegal sentence id fragment: {s_id}")
            if re.search(r"_p\d+(?:_|$)", s_id):
                errors.append(f"Sentence id must not contain paragraph marker: {s_id}")
            match = sentence_id_re.match(s_id)
            if not match:
                errors.append(f"Unexpected sentence id format: {s_id}")
            else:
                sentence_indexes_by_text[match.group(1)].append(int(match.group(2)))
                ancestor_text = ancestor_id(element, "text")
                if ancestor_text and match.group(1) != ancestor_text:
                    errors.append(f"Sentence id prefix does not match ancestor text id: {s_id}")
            if element.getparent() is None or element.getparent().tag not in SENTENCE_BEARING_TAGS | {"body", "div"}:
                errors.append(f"<s> parent must be body/div/p/surplus/head: {s_id}")

    duplicate_ids = [item_id for item_id, count in Counter(ids).items() if count > 1]
    if duplicate_ids:
        errors.append(f"Duplicate ids found: {duplicate_ids[:20]}")

    # The text index is the source subtext id, and each output file holds one subtext,
    # so it needn't start at 1 or be contiguous (source subtext numbering has gaps,
    # e.g. HK W1B-029 has no subtext 2) -- only positive and unique within the file.
    for prefix, indexes in text_indexes_by_file.items():
        if min(indexes) < 1 or len(set(indexes)) != len(indexes):
            errors.append(f"Text indexes not positive and unique for {prefix}: {sorted(indexes)}")
    for prefix, indexes in paragraph_indexes_by_text.items():
        if sorted(indexes) != list(range(1, len(indexes) + 1)):
            errors.append(f"Paragraph indexes not contiguous for {prefix}: {sorted(indexes)}")
    for prefix, indexes in sentence_indexes_by_text.items():
        if sorted(indexes) != list(range(1, len(indexes) + 1)):
            errors.append(f"Sentence indexes not contiguous for {prefix}: {sorted(indexes)}")

    for tag in sorted(FORCED_PAIR_TAGS):
        if re.search(rf"<{tag}(\b[^>]*)/>", raw_xml):
            errors.append(f"Tag must not be self-closing in final XML: <{tag}>")

    if any(pattern in raw_xml for pattern in BAD_RAW_PATTERNS):
        errors.append("Unhandled pseudo-tag or placeholder leaked into final XML.")

    source_boundary_leak_count = 0
    source_boundary_leak_count += len(SOURCE_BOUNDARY_RAW_LEAK_RE.findall(raw_xml))
    speaker_marker_fragment_residue_count = len(SPEAKER_MARKER_FRAGMENT_RE.findall(raw_xml))
    for element in root.iter():
        for value in [element.text or "", element.tail or "", *element.attrib.values()]:
            source_boundary_leak_count += len(SOURCE_BOUNDARY_LEAK_RE.findall(value))
            speaker_marker_fragment_residue_count += len(re.findall(r"<\$\s*[A-Za-z][A-Za-z0-9?]*", value))
    if source_boundary_leak_count:
        errors.append(f"Source boundary markers leaked into final XML text/attributes: {source_boundary_leak_count}")
    if speaker_marker_fragment_residue_count:
        errors.append(f"Source speaker marker fragments leaked into final XML text/attributes: {speaker_marker_fragment_residue_count}")

    pending_marker_count = len(root.findall(".//pending"))
    if pending_marker_count:
        errors.append(f"Pending review markers remain in final XML: {pending_marker_count}")

    bare_amp = re.search(r"&(?!#\d+;|#x[0-9a-fA-F]+;|[A-Za-z_:][A-Za-z0-9_.:-]*;|amp;)", raw_xml)
    if bare_amp:
        errors.append(f"Bare ampersand remains at offset {bare_amp.start()}.")

    double_escaped_rows = double_escaped_leftover_rows(xml_path, corpus_name)
    if double_escaped_rows:
        errors.append(f"Double-escaped standard entity leftovers remain: {double_escaped_rows[:10]}")

    semicolon_rows = true_unresolved_semicolon_detailed_rows(xml_path, corpus_name, corpus_match.group(2) if corpus_match else "")
    standard_semicolon_rows = [row for row in semicolon_rows if row["Classification"] == "standard_html_entity_should_have_been_decoded"]
    if standard_semicolon_rows:
        errors.append(f"Standard semicolon entities survived parsed text: {standard_semicolon_rows[:10]}")

    partial_rows = partial_residue_detailed_rows(xml_path, corpus_name, corpus_match.group(2) if corpus_match else "")
    if partial_rows:
        errors.append(f"Partial-unescape residues remain: {partial_rows[:10]}")

    apostrophe_rows = suspicious_apostrophe_detailed_rows(xml_path, corpus_name, corpus_match.group(2) if corpus_match else "")
    confirmed_truncation_rows = [row for row in apostrophe_rows if row["Classification"] == "confirmed_truncation_bug"]
    unsafe_apostrophe_rows = [row for row in apostrophe_rows if row["Classification"] == "unsafe_manual_review_needed"]
    if confirmed_truncation_rows:
        errors.append(f"Confirmed apostrophe/truncation bugs remain: {confirmed_truncation_rows[:10]}")
    if unsafe_apostrophe_rows:
        errors.append(f"Unsafe apostrophe/manual-review cases remain: {unsafe_apostrophe_rows[:10]}")

    literal_ampersand_contexts = literal_ampersand_rows(xml_path, corpus_name, corpus_match.group(2) if corpus_match else "")
    reviewed_unch_rows = [
        row
        for row in semicolon_rows
        if row["RawToken"] == "&unch;" and row["Classification"] == "confirmed_nonstandard_corpus_entity_preserved_literal"
    ]

    return {
        "xml_path": str(xml_path),
        "parseable_by_lxml": True,
        "xml_declaration_present": raw_xml.lstrip().startswith("<?xml"),
        "text_count": len(root.findall("./text")),
        "paragraph_count": len(root.findall("./text//p")),
        "sentence_count": len(root.findall(".//s")),
        "unique_id_count": len(set(ids)),
        "id_count": len(ids),
        "entity_placeholder_count": raw_xml.count("<entity"),
        "source_boundary_marker_leak_count": source_boundary_leak_count,
        "speaker_marker_fragment_residue_count": speaker_marker_fragment_residue_count,
        "pending_marker_count": pending_marker_count,
        "double_escaped_standard_entity_count": len(double_escaped_rows),
        "true_unresolved_standard_semicolon_entity_count": len(standard_semicolon_rows),
        "partial_unescape_residue_count": len(partial_rows),
        "suspicious_apostrophe_count": len(apostrophe_rows),
        "confirmed_truncation_bug_count": len(confirmed_truncation_rows),
        "unsafe_manual_review_needed_count": len(unsafe_apostrophe_rows),
        "reviewed_preserved_unch_count": len(reviewed_unch_rows),
        "literal_ampersand_context_count": len(literal_ampersand_contexts),
        "validation_passed": not errors,
        "errors": errors,
    }


def write_validation_report(path: Path, report: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")


def has_ancestor(element: etree._Element, tag: str) -> bool:
    current = element.getparent()
    while current is not None:
        if current.tag == tag:
            return True
        current = current.getparent()
    return False


def ancestor_id(element: etree._Element, tag: str) -> str:
    current = element.getparent()
    while current is not None:
        if current.tag == tag:
            return current.attrib.get("id", "")
        current = current.getparent()
    return ""


def is_reviewed_false_positive_sentence(sentence_text: str) -> bool:
    if re.search(r"^\s*['’]s\s+['’]s\b", sentence_text, re.IGNORECASE):
        return True
    if re.search(r"\b[A-Z](?:\s+[A-Z])+\s+['’]s\b", sentence_text):
        return True
    if re.search(r"\bat\s+['’]s\s+house\b", sentence_text, re.IGNORECASE):
        return True
    return False
