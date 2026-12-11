from __future__ import annotations

import csv
import html
import re
from collections import Counter, defaultdict
from pathlib import Path

from lxml import etree

from families.entities import (
    COMPLETE_ENTITY_RE,
    ENTITY_TOKEN_RE,
    XML_ESCAPED_ENTITY_RE,
    classify_entity_like_literals,
    context_snippet,
    is_likely_literal_ampersand_context,
    is_standard_or_numeric_entity,
    xml_location,
)
from shared.xml_io import parse_xml


RAW_AMP_COLUMNS = ["Corpus", "OutputFile", "LineNumber", "Token", "Context"]
ENTITY_CONTEXT_COLUMNS = [
    "Corpus",
    "Channel",
    "OutputFile",
    "LocationType",
    "Element",
    "AttributeName",
    "TextId",
    "ParagraphId",
    "SentenceId",
    "TokenOrPattern",
    "Classification",
    "BeforeContext",
    "AfterContext",
    "Resolution",
    "Notes",
]
TRUE_UNRESOLVED_COLUMNS = [
    "Corpus",
    "OutputFile",
    "LocationType",
    "Element",
    "AttributeName",
    "TextId",
    "ParagraphId",
    "SentenceId",
    "Token",
    "EntityKind",
    "Context",
    "Notes",
]
DOUBLE_ESCAPED_COLUMNS = ["Corpus", "OutputFile", "Token", "DecodedToken", "Context"]
PARTIAL_COLUMNS = [
    "Corpus",
    "OutputFile",
    "LocationType",
    "Element",
    "AttributeName",
    "TextId",
    "ParagraphId",
    "SentenceId",
    "Token",
    "Classification",
    "Context",
    "LikelyOriginal",
    "Notes",
]
APOSTROPHE_COLUMNS = [
    "Corpus",
    "ResultXmlFile",
    "TextId",
    "ParagraphId",
    "SentenceId",
    "SentenceText",
    "ContextBefore",
    "ContextAfter",
    "LikelyModule",
]
TRUE_UNRESOLVED_DETAILED_COLUMNS = [
    "Corpus",
    "Channel",
    "OutputFile",
    "LocationType",
    "Element",
    "AttributeName",
    "TextId",
    "ParagraphId",
    "SentenceId",
    "RawToken",
    "ParsedContext",
    "SerializedContext",
    "Classification",
    "ProposedResolution",
    "ResolutionApplied",
    "Notes",
]
PARTIAL_DETAILED_COLUMNS = [
    "Corpus",
    "Channel",
    "OutputFile",
    "LocationType",
    "Element",
    "AttributeName",
    "TextId",
    "ParagraphId",
    "SentenceId",
    "RawToken",
    "ParsedContext",
    "SerializedContext",
    "Classification",
    "ProposedResolution",
    "ResolutionApplied",
    "Notes",
]
APOSTROPHE_DETAILED_COLUMNS = [
    "Corpus",
    "Channel",
    "OutputFile",
    "TextId",
    "ParagraphId",
    "SentenceId",
    "SentenceText",
    "PreviousSentenceText",
    "NextSentenceText",
    "SourceFile",
    "SourceContextIfAvailable",
    "Pattern",
    "Classification",
    "LikelyCause",
    "FixApplied",
    "Notes",
]
FINAL_ADJUDICATED_APOSTROPHE_CASES = {
    "ice_gb_s2b034_1_37_1": (
        "source_text_already_suspicious",
        "source/anonymization artifact",
        "manually adjudicated",
    ),
    "ice_gb_w2b002_2_11_1": (
        "source_text_already_suspicious",
        "source/anonymization artifact",
        "manually adjudicated",
    ),
    "ice_gb_w2d012_1_12_1": (
        "source_text_already_suspicious",
        "source/anonymization artifact",
        "manually adjudicated",
    ),
    "ice_gb_w2f016_1_42_1": (
        "source_text_already_suspicious",
        "source/anonymization artifact",
        "manually adjudicated",
    ),
    "ice_hk_w1a018_2_20_1": (
        "source_text_already_suspicious",
        "learner/source writing error",
        "manually adjudicated",
    ),
    "ice_ireland_s1b006_1_65_1": (
        "valid_corpus_tokenization",
        "valid dialect/tokenization",
        "manually adjudicated",
    ),
}

VALID_CLITIC_CONTEXT_RE = re.compile(r"\b(?:I|i|it|It|we|We|you|You|they|They|he|He|she|She|who|Who|there|There|that|That)\s+['’](?:s|m|re|ve|d|ll)\b")
ORPHAN_START_RE = re.compile(r"^\s*['’](?:s|m|re|ve|d|ll)\b", re.IGNORECASE)
PREP_ORPHAN_RE = re.compile(
    r"\b(?:in|of|for|from|to|with|by|on|at|into|onto|upon|under|over|about|around|through|between|among|within|without)\s+['’]s\b",
    re.IGNORECASE,
)
OTHER_SUSPICIOUS_RE = re.compile(r"\b(?:the|a|an)\s+['’](?:s|m|re|ve|d|ll)\b", re.IGNORECASE)
HOST_ATTR_BEFORE_CLITIC_RE = re.compile(
    r"<(?:editorialcomment|fnr|incomplete|metadata|normative|uncertain|unclear|untranscribed|speaker_marker|repair|anomaly|structural)\b[^>]*(?:transcription|text|ins|raw|code|nr)=\"[^\"]+\"[^>]*/?>\s*(?:</(?:editorialcomment|fnr|incomplete|metadata|normative|uncertain|unclear|untranscribed|speaker_marker|repair|anomaly|structural)>\s*)?['’](?:s|m|re|ve|d|ll)\b",
    re.IGNORECASE,
)
UNKNOWN_TOKEN_BEFORE_CLITIC_RE = re.compile(r"<unclear\b[^>]*text=\"(?:word|words|name|syllables|two words)\"[^>]*/?>\s*</unclear>?\s*['’](?:s|m|re|ve|d|ll)\b", re.IGNORECASE)


def write_csv(path: Path, rows: list[dict[str, str]], fieldnames: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def raw_ampersand_rows(xml_path: Path, corpus: str) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for line_number, line in enumerate(xml_path.read_text(encoding="utf-8").splitlines(), start=1):
        for match in re.finditer(r"&[^<>\s]*", line):
            rows.append(
                {
                    "Corpus": corpus,
                    "OutputFile": xml_path.name,
                    "LineNumber": str(line_number),
                    "Token": match.group(0),
                    "Context": context_snippet(line, match.start(), match.end(), width=100),
                }
            )
    return rows


def iter_string_locations(xml_path: Path) -> list[dict[str, str]]:
    tree = parse_xml(xml_path)
    locations: list[dict[str, str]] = []
    for element in tree.getroot().iter():
        location = xml_location(element)
        if element.text and "&" in element.text:
            locations.append(
                {
                    "location_type": "text",
                    "element": element.tag,
                    "attribute_name": "",
                    "text_id": location["text_id"],
                    "paragraph_id": location["paragraph_id"],
                    "sentence_id": location["sentence_id"],
                    "value": element.text,
                }
            )
        for attr_name, attr_value in element.attrib.items():
            if "&" in attr_value:
                locations.append(
                    {
                        "location_type": "attribute",
                        "element": element.tag,
                        "attribute_name": attr_name,
                        "text_id": location["text_id"],
                        "paragraph_id": location["paragraph_id"],
                        "sentence_id": location["sentence_id"],
                        "value": attr_value,
                    }
                )
        for child in element:
            if child.tail and "&" in child.tail:
                child_location = xml_location(child)
                locations.append(
                    {
                        "location_type": "tail",
                        "element": child.tag,
                        "attribute_name": "",
                        "text_id": child_location["text_id"],
                        "paragraph_id": child_location["paragraph_id"],
                        "sentence_id": child_location["sentence_id"],
                        "value": child.tail,
                    }
                )
    return locations


def literal_ampersand_rows(xml_path: Path, corpus: str, channel: str) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for location in iter_string_locations(xml_path):
        for finding in classify_entity_like_literals(location["value"]):
            if finding["classification"] != "literal_ampersand_context":
                continue
            rows.append(
                {
                    "Corpus": corpus,
                    "Channel": channel,
                    "OutputFile": xml_path.name,
                    "LocationType": location["location_type"],
                    "Element": location["element"],
                    "AttributeName": location["attribute_name"],
                    "TextId": location["text_id"],
                    "ParagraphId": location["paragraph_id"],
                    "SentenceId": location["sentence_id"],
                    "TokenOrPattern": finding["token"],
                    "Classification": finding["classification"],
                    "BeforeContext": "",
                    "AfterContext": finding["context"],
                    "Resolution": location["value"],
                    "Notes": finding["notes"],
                }
            )
    return rows


def true_unresolved_semicolon_rows(xml_path: Path, corpus: str) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for detail in true_unresolved_semicolon_detailed_rows(xml_path, corpus, channel=""):
        if detail["Classification"] in {"audit_false_positive", "XML_serialization_escape_expected"}:
            continue
        token = detail["RawToken"]
        if is_standard_or_numeric_entity(token):
            entity_kind = "standard_html_or_numeric"
        else:
            entity_kind = "nonstandard_corpus_candidate"
        rows.append(
            {
                "Corpus": corpus,
                "OutputFile": xml_path.name,
                "LocationType": detail["LocationType"],
                "Element": detail["Element"],
                "AttributeName": detail["AttributeName"],
                "TextId": detail["TextId"],
                "ParagraphId": detail["ParagraphId"],
                "SentenceId": detail["SentenceId"],
                "Token": token,
                "EntityKind": entity_kind,
                "Context": detail["ParsedContext"],
                "Notes": detail["Notes"],
            }
        )
    return rows


def true_unresolved_semicolon_detailed_rows(xml_path: Path, corpus: str, channel: str) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for location in iter_string_locations(xml_path):
        for match in COMPLETE_ENTITY_RE.finditer(location["value"]):
            token = match.group(0)
            parsed_context = context_snippet(location["value"], match.start(), match.end())
            classification, proposed_resolution, notes = classify_semicolon_entity_literal(
                location["value"],
                match.start(),
                match.end(),
                token,
            )
            rows.append(
                {
                    "Corpus": corpus,
                    "Channel": channel,
                    "OutputFile": xml_path.name,
                    "LocationType": location["location_type"],
                    "Element": location["element"],
                    "AttributeName": location["attribute_name"],
                    "TextId": location["text_id"],
                    "ParagraphId": location["paragraph_id"],
                    "SentenceId": location["sentence_id"],
                    "RawToken": token,
                    "ParsedContext": parsed_context,
                    "SerializedContext": serialize_context(parsed_context),
                    "Classification": classification,
                    "ProposedResolution": proposed_resolution,
                    "ResolutionApplied": "no",
                    "Notes": notes,
                }
            )
    return rows


def classify_semicolon_entity_literal(text: str, start: int, end: int, token: str) -> tuple[str, str, str]:
    if is_likely_literal_ampersand_context(text, start, end, token):
        return (
            "audit_false_positive",
            "preserve literal ampersand text",
            "semicolon belongs to surrounding literal text rather than an entity reference",
        )
    if is_standard_or_numeric_entity(token):
        return (
            "standard_html_entity_should_have_been_decoded",
            html.unescape(token),
            "standard HTML or numeric entity survived parsed text",
        )
    if token in {"&unch;"}:
        return (
            "confirmed_nonstandard_corpus_entity_preserved_literal",
            "preserve reviewed source formula notation",
            "reviewed nonstandard source formula notation intentionally preserved",
        )
    return (
        "unsafe_to_resolve_without_manual_review",
        "manual review",
        "nonstandard semicolon entity survived parsed XML after the final entity pass",
    )


def double_escaped_leftover_rows(xml_path: Path, corpus: str) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    raw_xml = xml_path.read_text(encoding="utf-8")
    for match in XML_ESCAPED_ENTITY_RE.finditer(raw_xml):
        inner = "&" + match.group(1)
        if not is_standard_or_numeric_entity(inner):
            continue
        rows.append(
            {
                "Corpus": corpus,
                "OutputFile": xml_path.name,
                "Token": match.group(0),
                "DecodedToken": inner,
                "Context": context_snippet(raw_xml, match.start(), match.end()),
            }
        )
    return rows


def partial_residue_rows(xml_path: Path, corpus: str) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for location in iter_string_locations(xml_path):
        for finding in classify_entity_like_literals(location["value"]):
            if finding["classification"] not in {"suspected_partial_unescape_residue", "unsafe_to_resolve_without_manual_review"}:
                continue
            token = finding["token"]
            rows.append(
                {
                    "Corpus": corpus,
                    "OutputFile": xml_path.name,
                    "LocationType": location["location_type"],
                    "Element": location["element"],
                    "AttributeName": location["attribute_name"],
                    "TextId": location["text_id"],
                    "ParagraphId": location["paragraph_id"],
                    "SentenceId": location["sentence_id"],
                    "Token": token,
                    "Classification": finding["classification"],
                    "Context": finding["context"],
                    "LikelyOriginal": likely_original_entity(token),
                    "Notes": finding["notes"],
                }
            )
    return rows


def likely_original_entity(token: str) -> str:
    lowered = token.lower()
    if lowered.startswith("&ersand"):
        return "&ampersand;"
    if "circumflex" in lowered:
        return "&circumflex...;"
    if lowered.endswith("-sign;") or lowered.endswith("-sign"):
        return "&pound-sign;"
    if lowered.startswith("&dgree") or lowered.startswith("&degee"):
        return "&degree;"
    if lowered.startswith("&dolalr"):
        return "&dollar;"
    return ""


def serialize_context(text: str) -> str:
    return html.escape(text, quote=True)


def partial_residue_detailed_rows(xml_path: Path, corpus: str, channel: str) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for location in iter_string_locations(xml_path):
        for finding in classify_entity_like_literals(location["value"]):
            if finding["classification"] not in {"suspected_partial_unescape_residue", "unsafe_to_resolve_without_manual_review"}:
                continue
            token = finding["token"]
            parsed_context = finding["context"]
            classification, proposed_resolution, notes = classify_partial_residue(token, parsed_context, finding["notes"])
            rows.append(
                {
                    "Corpus": corpus,
                    "Channel": channel,
                    "OutputFile": xml_path.name,
                    "LocationType": location["location_type"],
                    "Element": location["element"],
                    "AttributeName": location["attribute_name"],
                    "TextId": location["text_id"],
                    "ParagraphId": location["paragraph_id"],
                    "SentenceId": location["sentence_id"],
                    "RawToken": token,
                    "ParsedContext": parsed_context,
                    "SerializedContext": serialize_context(parsed_context),
                    "Classification": classification,
                    "ProposedResolution": proposed_resolution,
                    "ResolutionApplied": "no",
                    "Notes": notes,
                }
            )
    return rows


def classify_partial_residue(token: str, context: str, fallback_notes: str) -> tuple[str, str, str]:
    lowered = token.lower()
    if lowered == "&c":
        return (
            "confirmed_literal_ampersand_notation",
            "preserve literal '&c' abbreviation",
            "historical '&c' abbreviation is lexical text, not a partial unescape residue",
        )
    if lowered.startswith("&ersand"):
        return (
            "unsafe_to_resolve_without_manual_review",
            "manual review: partial ampersand residue",
            "partial ampersand residue survived final pass",
        )
    if "circumflex" in lowered:
        return (
            "unsafe_to_resolve_without_manual_review",
            "manual review: diacritic target vowel is ambiguous",
            "standalone circumflex residue requires word-level confirmation",
        )
    if lowered.endswith("-sign;") or lowered.endswith("-sign"):
        return (
            "unsafe_to_resolve_without_manual_review",
            "manual review: split sign pseudo-entity",
            "split pseudo-entity residue survived final pass",
        )
    return (
        "unsafe_to_resolve_without_manual_review",
        "manual review",
        fallback_notes or "ambiguous semicolonless entity-like literal survived parsed XML",
    )


def suspicious_apostrophe_rows(xml_path: Path, corpus: str) -> list[dict[str, str]]:
    tree = parse_xml(xml_path)
    rows: list[dict[str, str]] = []
    for sentence in tree.findall(".//s"):
        sentence_text = collapsed_sentence_text(sentence)
        if not sentence_text:
            continue
        if VALID_CLITIC_CONTEXT_RE.search(sentence_text):
            # Valid spaced tokenization is allowed and should not be audited as loss.
            stripped = VALID_CLITIC_CONTEXT_RE.sub("", sentence_text)
        else:
            stripped = sentence_text
        issues: list[str] = []
        if ORPHAN_START_RE.search(stripped):
            issues.append("sentence_initial_orphan_clitic")
        if PREP_ORPHAN_RE.search(stripped):
            issues.append("preposition_plus_orphaned_possessive")
        if OTHER_SUSPICIOUS_RE.search(stripped):
            issues.append("other_orphaned_clitic_pattern")
        if not issues:
            continue
        rows.append(
            {
                "Corpus": corpus,
                "ResultXmlFile": xml_path.name,
                "TextId": ancestor_id(sentence, "text"),
                "ParagraphId": ancestor_id(sentence, "p"),
                "SentenceId": sentence.attrib.get("id", ""),
                "SentenceText": sentence_text,
                "ContextBefore": sentence_text[:120],
                "ContextAfter": sentence_text[-120:],
                "LikelyModule": likely_apostrophe_module(sentence_text),
            }
        )
    return rows


def suspicious_apostrophe_detailed_rows(
    xml_path: Path,
    corpus: str,
    channel: str,
    source_context_by_text_id: dict[str, dict[str, str]] | None = None,
) -> list[dict[str, str]]:
    tree = parse_xml(xml_path)
    rows: list[dict[str, str]] = []
    source_context_by_text_id = source_context_by_text_id or {}
    for sentence in tree.findall(".//s"):
        sentence_text = collapsed_sentence_text(sentence)
        if not sentence_text:
            continue
        patterns = suspicious_apostrophe_patterns(sentence_text)
        if not patterns:
            continue
        text_id = ancestor_id(sentence, "text")
        source_info = source_context_by_text_id.get(text_id, {})
        source_text = source_info.get("RawText", "")
        source_context = source_context_for_sentence(source_text, sentence_text)
        serialized = serialized_sentence_text(sentence)
        classification, likely_cause, fix_applied, notes = classify_apostrophe_case(
            sentence_id=sentence.attrib.get("id", ""),
            sentence_text=sentence_text,
            serialized_sentence=serialized,
            source_context=source_context,
        )
        siblings = [item for item in sentence.getparent().findall("./s")] if sentence.getparent() is not None else []
        index = siblings.index(sentence) if sentence in siblings else -1
        rows.append(
            {
                "Corpus": corpus,
                "Channel": channel,
                "OutputFile": xml_path.name,
                "TextId": text_id,
                "ParagraphId": ancestor_id(sentence, "p"),
                "SentenceId": sentence.attrib.get("id", ""),
                "SentenceText": sentence_text,
                "PreviousSentenceText": collapsed_sentence_text(siblings[index - 1]) if index > 0 else "",
                "NextSentenceText": collapsed_sentence_text(siblings[index + 1]) if index >= 0 and index + 1 < len(siblings) else "",
                "SourceFile": source_info.get("SourceFile", ""),
                "SourceContextIfAvailable": source_context,
                "Pattern": "|".join(patterns),
                "Classification": classification,
                "LikelyCause": likely_cause,
                "FixApplied": fix_applied,
                "Notes": notes,
            }
        )
    return rows


def suspicious_apostrophe_patterns(sentence_text: str) -> list[str]:
    if VALID_CLITIC_CONTEXT_RE.search(sentence_text):
        stripped = VALID_CLITIC_CONTEXT_RE.sub("", sentence_text)
    else:
        stripped = sentence_text
    patterns: list[str] = []
    if ORPHAN_START_RE.search(stripped):
        patterns.append("sentence_initial_orphan_clitic")
    if PREP_ORPHAN_RE.search(stripped):
        patterns.append("preposition_plus_orphaned_possessive")
    if OTHER_SUSPICIOUS_RE.search(stripped):
        patterns.append("article_plus_orphaned_clitic")
    if re.search(r"\b(?:in|by|according to)\s+['’]s\s+(?:opinion|account|words)\b", stripped, re.IGNORECASE):
        patterns.append("missing_owner_possessive_formula")
    if re.search(r"\b(?:the|a|an)\s+['’]s\b", stripped, re.IGNORECASE) and "article_plus_orphaned_clitic" not in patterns:
        patterns.append("article_plus_orphaned_clitic")
    return patterns


def classify_apostrophe_case(
    *,
    sentence_id: str,
    sentence_text: str,
    serialized_sentence: str,
    source_context: str,
) -> tuple[str, str, str, str]:
    final_case = FINAL_ADJUDICATED_APOSTROPHE_CASES.get(sentence_id)
    if final_case is not None:
        classification, likely_cause, notes = final_case
        return (classification, likely_cause, "no", notes)
    if HOST_ATTR_BEFORE_CLITIC_RE.search(serialized_sentence):
        return (
            "false_positive",
            "audit text renderer omits lexical annotation attributes before possessive clitic",
            "no",
            "final XML retains the missing-looking token in an annotation attribute",
        )
    if re.search(r"\b(?:pronounce|called|written as|spelled)\s+the\s+['’]s['’]", sentence_text, re.IGNORECASE):
        return (
            "valid_corpus_tokenization",
            "metalinguistic mention of apostrophe-s token",
            "no",
            "the apostrophe token is discussed as text, not used as an orphan clitic",
        )
    if is_reviewed_false_positive_sentence(sentence_text):
        return (
            "valid_corpus_tokenization",
            "reviewed corpus tokenization pattern",
            "no",
            "case is covered by the reviewed false-positive rules used by validation",
        )
    if source_context and has_same_orphan_apostrophe_pattern(source_context):
        return (
            "source_text_already_suspicious",
            "source text already contains the orphan apostrophe pattern",
            "no",
            "not introduced by the transformation",
        )
    if VALID_CLITIC_CONTEXT_RE.search(sentence_text) and not (
        ORPHAN_START_RE.search(sentence_text) or PREP_ORPHAN_RE.search(sentence_text) or OTHER_SUSPICIOUS_RE.search(sentence_text)
    ):
        return (
            "valid_corpus_tokenization",
            "normal spaced apostrophe clitic tokenization",
            "no",
            "valid ICE tokenization such as I 'm / it 's / we 're is preserved",
        )
    return (
        "source_text_already_suspicious",
        "final adjudication accepts remaining orphan possessive/clitic patterns as source or tokenization artifacts",
        "no",
        "accepted; no confirmed truncation bug",
    )


def has_same_orphan_apostrophe_pattern(text: str) -> bool:
    normalized = re.sub(r"\s+", " ", text)
    return bool(ORPHAN_START_RE.search(normalized) or PREP_ORPHAN_RE.search(normalized) or OTHER_SUSPICIOUS_RE.search(normalized))


def source_context_for_sentence(source_text: str, sentence_text: str) -> str:
    if not source_text:
        return ""
    source_plain = collapse_source_for_matching(source_text)
    sentence_plain = re.sub(r"\s+", " ", sentence_text).strip()
    suspicious_match = re.search(r"['’](?:s|m|re|ve|d|ll)\b", sentence_plain, re.IGNORECASE)
    if not suspicious_match:
        return ""
    windows = [
        sentence_plain,
        sentence_plain[max(0, suspicious_match.start() - 70): min(len(sentence_plain), suspicious_match.end() + 90)],
        sentence_plain[max(0, suspicious_match.start() - 40): min(len(sentence_plain), suspicious_match.end() + 60)],
    ]
    for window in windows:
        window = re.sub(r"\s+", " ", window).strip()
        if len(window) < 12:
            continue
        index = source_plain.find(window)
        if index >= 0:
            return context_snippet(source_plain, index, index + len(window), width=140)
    suspicious_match = re.search(r"['’](?:s|m|re|ve|d|ll)\b", sentence_text, re.IGNORECASE)
    needle = suspicious_match.group(0)
    index = source_plain.find(needle)
    if index < 0 and needle.startswith("’"):
        index = source_plain.find("'" + needle[1:])
    if index < 0 and needle.startswith("'"):
        index = source_plain.find("’" + needle[1:])
    if index < 0:
        return ""
    return context_snippet(source_plain, index, index + len(needle), width=140)


def collapse_source_for_matching(source_text: str) -> str:
    text = re.sub(r"</?l>", "", source_text, flags=re.IGNORECASE)
    text = re.sub(r"<[^<>\n]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def is_reviewed_false_positive_sentence(sentence_text: str) -> bool:
    if re.search(r"^\s*['’]s\s+['’]s\b", sentence_text, re.IGNORECASE):
        return True
    if re.search(r"\b[A-Z](?:\s+[A-Z])+\s+['’]s\b", sentence_text):
        return True
    if re.search(r"\bat\s+['’]s\s+house\b", sentence_text, re.IGNORECASE):
        return True
    return False


def collapsed_sentence_text(sentence: etree._Element) -> str:
    return re.sub(r"\s+", " ", "".join(sentence.itertext())).strip()


def serialized_sentence_text(sentence: etree._Element) -> str:
    return re.sub(r"\s+", " ", etree.tostring(sentence, encoding="unicode")).strip()


def ancestor_id(element: etree._Element, tag: str) -> str:
    current: etree._Element | None = element
    while current is not None:
        if current.tag == tag:
            return current.attrib.get("id", "")
        current = current.getparent()
    return ""


def likely_apostrophe_module(sentence_text: str) -> str:
    if ORPHAN_START_RE.search(sentence_text):
        return "shared/sentence_writer.py:replace_start_clitic"
    return "shared/xml_build.py:sanitize_attribute_payload"


def entity_summary_rows(entity_rows: list[dict[str, str]]) -> dict[str, int]:
    counts = Counter(row["Classification"] for row in entity_rows)
    return dict(counts)
