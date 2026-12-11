from __future__ import annotations

import csv
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import TYPE_CHECKING

from lxml import etree

from families.entities import decode_standard_entity_token
from shared.models import LabelHit
from shared.xml_io import parse_xml

if TYPE_CHECKING:
    from rules.load_rule_schema import RuleSchema


LABEL_COLUMNS = ["Label", "Frequency", "NormalizedKey", "VariantCount", "Variants", "FirstContext", "SampleContexts"]
CATEGORIZED_COLUMNS = ["Category", "Frequency", "VariantCount", "Variants", "FirstContext", "SampleContexts"]
SOURCE_CORRECTION_COLUMNS = ["CorrectionRule", "Count", "SampleBefore", "SampleAfter"]
REMAINING_COLUMNS = [
    "Label",
    "Frequency",
    "SourceCorpora",
    "NormalizedKey",
    "VariantCount",
    "Variants",
    "FirstContext",
    "SampleContexts",
]
TAG_RE = re.compile(r"<[^<>\n]+>")
ENTITY_RE = re.compile(r"&(#[0-9]+|#x[0-9A-Fa-f]+|[A-Za-z][A-Za-z0-9_.:-]*);?")
TAG_SHAPE_RE = re.compile(r"^<(?P<close>/)?(?P<tag>[A-Za-z_:-][A-Za-z0-9_.:-]*)(?P<attrs>[^>]*)/?\s*>$")
ATTR_NAME_RE = re.compile(r'([A-Za-z_:-][A-Za-z0-9_.:-]*)\s*=')
CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0B\x0C\x0E-\x1F\x7F-\x9F]")
ORPHAN_START_RE = re.compile(r"^\s*['’](s|m|re|ve|d|ll)\b", re.IGNORECASE)
ORPHAN_MID_RE = re.compile(
    r"\b(?:in|of|for|from|to|with|by|on|at|into|onto|upon|under|over|about|around|through|between|among|within|without)\s+['’](s|m|re|ve|d|ll)\b",
    re.IGNORECASE,
)
XML_ESCAPED_ENTITY_RE = re.compile(r"&amp;([A-Za-z][A-Za-z0-9_.:-]*);?")
HOST_ATTR_NAMES = ("text", "name", "value", "ins", "transcription", "nr")
SEMICOLONLESS_ENTITY_TAIL_RE = re.compile(r"[A-Za-z0-9/\-]$")


class AuditPattern:
    def __init__(self, name: str, pattern: str, description: str) -> None:
        self.name = name
        self.pattern = re.compile(pattern)
        self.description = description


AUDIT_PATTERNS = [
    AuditPattern("space_before_comma", r"\w\s+,", "word followed by a literal space before comma"),
    AuditPattern("space_before_period", r"\w\s+\.", "word followed by a literal space before period"),
    AuditPattern("space_before_terminal_punct", r"\w\s+[?!;:]", "word followed by a literal space before terminal punctuation"),
    AuditPattern("contraction_gap", r"\b\w+\s+'\w+\b", "token and apostrophe contraction separated by a space"),
    AuditPattern("space_after_open_paren", r"\(\s+\w", "opening parenthesis followed by a space"),
]


def inspect_raw_texts(texts: list[str], schema: "RuleSchema | None" = None) -> list[dict[str, str]]:
    hits: list[LabelHit] = []
    for text in texts:
        hits.extend(collect_label_hits_from_text(text, schema=schema))
    return summarize_label_hits(hits)


def inspect_xml_categorized(xml_path: Path) -> list[dict[str, str]]:
    tree = parse_xml(xml_path)
    grouped: dict[str, list[dict[str, str]]] = defaultdict(list)
    for element in tree.getroot().iter():
        grouped[element.tag].append({"variant": element_signature(element), "context": element_context(element)})
    rows: list[dict[str, str]] = []
    for category, items in grouped.items():
        variants = sorted({item["variant"] for item in items})
        contexts = sample_contexts(item["context"] for item in items)
        rows.append(
            {
                "Category": category,
                "Frequency": str(len(items)),
                "VariantCount": str(len(variants)),
                "Variants": " | ".join(variants),
                "FirstContext": items[0]["context"],
                "SampleContexts": " | ".join(contexts),
            }
        )
    rows.sort(key=lambda row: (-int(row["Frequency"]), row["Category"]))
    return rows


def collect_label_hits_from_xml(xml_path: Path, corpus_name: str, schema: "RuleSchema | None" = None) -> list[LabelHit]:
    text = xml_path.read_text(encoding="utf-8")
    text = re.sub(r"^\s*<\?xml[^>]*\?>\s*", "", text, count=1, flags=re.IGNORECASE)
    return collect_label_hits_from_text(text, corpus_name=corpus_name, schema=schema)


def collect_label_hits_from_text(
    text: str,
    corpus_name: str | None = None,
    schema: "RuleSchema | None" = None,
) -> list[LabelHit]:
    hits: list[LabelHit] = []
    for match in TAG_RE.finditer(text):
        label = match.group(0)
        if label.startswith("<?") and label.endswith("?>"):
            continue
        hits.append(
            LabelHit(
                label=label,
                normalized_key=normalize_label_key(label),
                context=context_snippet(text, match.start(), match.end()),
                corpus_name=corpus_name,
            )
        )
    for match in ENTITY_RE.finditer(text):
        label = match.group(0)
        if not is_trackable_entity_token(label, schema):
            continue
        hits.append(
            LabelHit(
                label=label,
                normalized_key=normalize_label_key(label),
                context=context_snippet(text, match.start(), match.end()),
                corpus_name=corpus_name,
            )
        )
    return hits


def summarize_label_hits(hits: list[LabelHit], include_source_corpora: bool = False) -> list[dict[str, str]]:
    grouped: dict[str, list[LabelHit]] = defaultdict(list)
    for hit in hits:
        grouped[hit.normalized_key].append(hit)
    rows: list[dict[str, str]] = []
    for normalized_key, items in grouped.items():
        labels = Counter(item.label for item in items)
        dominant_label = sorted(labels.items(), key=lambda item: (-item[1], item[0]))[0][0]
        variants = sorted(labels)
        row = {
            "Label": dominant_label,
            "Frequency": str(len(items)),
            "NormalizedKey": normalized_key,
            "VariantCount": str(len(variants)),
            "Variants": " | ".join(variants),
            "FirstContext": items[0].context,
            "SampleContexts": " | ".join(sample_contexts(item.context for item in items)),
        }
        if include_source_corpora:
            row["SourceCorpora"] = "|".join(sorted({item.corpus_name for item in items if item.corpus_name}))
        rows.append(row)
    rows.sort(key=lambda row: (-int(row["Frequency"]), row["Label"]))
    return rows


def summarize_remaining_labels(hits: list[LabelHit]) -> list[dict[str, str]]:
    rows = summarize_label_hits(hits, include_source_corpora=True)
    return [
        {
            "Label": row["Label"],
            "Frequency": row["Frequency"],
            "SourceCorpora": row["SourceCorpora"],
            "NormalizedKey": row["NormalizedKey"],
            "VariantCount": row["VariantCount"],
            "Variants": row["Variants"],
            "FirstContext": row["FirstContext"],
            "SampleContexts": row["SampleContexts"],
        }
        for row in rows
    ]


def normalize_label_key(label: str) -> str:
    label = re.sub(r"\s+", " ", label.strip())
    tag_match = TAG_SHAPE_RE.match(label)
    if tag_match:
        attrs = sorted(set(attr.lower() for attr in ATTR_NAME_RE.findall(tag_match.group("attrs"))))
        attr_suffix = "/" + "/".join(attrs) if attrs else ""
        kind = "tag_close" if tag_match.group("close") else "tag"
        return f"{kind}:{tag_match.group('tag').lower()}{attr_suffix}"
    if label.startswith("&"):
        return f"entity:{label[1:].rstrip(';').lower()}"
    return label.lower()


def write_rows(path: Path, rows: list[dict[str, str]], fieldnames: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def write_label_csv(path: Path, rows: list[dict[str, str]]) -> None:
    write_rows(path, rows, LABEL_COLUMNS)


def write_categorized_csv(path: Path, rows: list[dict[str, str]]) -> None:
    write_rows(path, rows, CATEGORIZED_COLUMNS)


def write_remaining_labels_csv(path: Path, rows: list[dict[str, str]]) -> None:
    write_rows(path, rows, REMAINING_COLUMNS)


def write_source_correction_csv(path: Path, rows: list[dict[str, str]]) -> None:
    write_rows(path, rows, SOURCE_CORRECTION_COLUMNS)


def audit_text_map(text_map: dict[str, str], corpus: str, stage: str) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for audit in AUDIT_PATTERNS:
        count = 0
        examples: list[str] = []
        for source_name, text in text_map.items():
            for match in audit.pattern.finditer(text):
                count += 1
                if len(examples) < 8:
                    examples.append(f"{source_name}: {context_snippet(text, match.start(), match.end(), width=50)}")
        rows.append(
            {
                "Corpus": corpus,
                "Stage": stage,
                "PatternName": audit.name,
                "Description": audit.description,
                "Count": str(count),
                "Examples": " || ".join(examples),
            }
        )
    return rows


def write_audit_csv(path: Path, rows: list[dict[str, str]]) -> None:
    write_rows(path, rows, ["Corpus", "Stage", "PatternName", "Description", "Count", "Examples"])


def control_char_rows(text_map: dict[str, str], corpus: str) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for source_name, text in text_map.items():
        counts = Counter(ord(match.group(0)) for match in CONTROL_CHAR_RE.finditer(text))
        for codepoint, count in sorted(counts.items()):
            rows.append({"Corpus": corpus, "Source": source_name, "Codepoint": f"U+{codepoint:04X}", "Count": str(count)})
    return rows


def write_control_char_csv(path: Path, rows: list[dict[str, str]]) -> None:
    write_rows(path, rows, ["Corpus", "Source", "Codepoint", "Count"])


def xml_text_map(xml_path: Path) -> dict[str, str]:
    tree = parse_xml(xml_path)
    text_map: dict[str, str] = {}
    for text_el in tree.findall("./text"):
        text_map[text_el.attrib["id"]] = " ".join(chunk.strip() for chunk in text_el.itertext() if chunk.strip())
    return text_map


def suspicious_sentence_rows(xml_path: Path, corpus_name: str) -> list[dict[str, str]]:
    tree = parse_xml(xml_path)
    rows: list[dict[str, str]] = []
    for sentence in tree.findall(".//s"):
        sentence_text = collapsed_sentence_text(sentence)
        issue_names: list[str] = []
        if ORPHAN_START_RE.search(sentence_text):
            issue_names.append("sentence_initial_orphan_clitic")
        if ORPHAN_MID_RE.search(sentence_text):
            issue_names.append("mid_sentence_orphan_clitic")
        if not issue_names:
            continue
        rows.append(
            {
                "Corpus": corpus_name,
                "SentenceId": sentence.attrib.get("id", ""),
                "Issue": "|".join(issue_names),
                "SentenceText": sentence_text,
            }
        )
    return rows


def write_sentence_audit_csv(path: Path, rows: list[dict[str, str]]) -> None:
    write_rows(path, rows, ["Corpus", "SentenceId", "Issue", "SentenceText"])


def unresolved_entity_rows(xml_path: Path, corpus_name: str, schema: "RuleSchema | None" = None) -> list[dict[str, str]]:
    raw_xml = xml_path.read_text(encoding="utf-8")
    counts: dict[str, dict[str, str]] = {}
    for match in XML_ESCAPED_ENTITY_RE.finditer(raw_xml):
        token = html_entity_literal(match.group(0))
        name = token.strip("&;")
        if not looks_like_entity_literal(name, match.group(0)):
            continue
        status = classify_ampersand_token(token, schema)
        if status is None:
            continue
        row = counts.setdefault(
            f"{status}|{token}",
            {
                "Corpus": corpus_name,
                "Token": token,
                "Status": status,
                "Frequency": "0",
                "SampleContext": context_snippet(raw_xml, match.start(), match.end()),
            },
        )
        row["Frequency"] = str(int(row["Frequency"]) + 1)
    return sorted(counts.values(), key=lambda row: (-int(row["Frequency"]), row["Token"]))


def write_unresolved_entity_csv(path: Path, rows: list[dict[str, str]]) -> None:
    write_rows(path, rows, ["Corpus", "Token", "Status", "Frequency", "SampleContext"])


def context_snippet(text: str, start: int, end: int, width: int = 80) -> str:
    left = max(0, start - width)
    right = min(len(text), end + width)
    return re.sub(r"\s+", " ", text[left:right]).strip()


def collapsed_sentence_text(sentence: etree._Element) -> str:
    parts: list[str] = []
    if sentence.text and sentence.text.strip():
        parts.append(sentence.text.strip())
    for child in sentence:
        child_text = collapsed_node_text(child)
        if child_text:
            parts.append(child_text)
        if child.tail and child.tail.strip():
            parts.append(child.tail.strip())
    return re.sub(r"\s+", " ", " ".join(parts)).strip()


def collapsed_node_text(node: etree._Element) -> str:
    parts: list[str] = []
    host_text = lexical_host_text(node)
    if host_text:
        parts.append(host_text)
    if node.text and node.text.strip():
        parts.append(node.text.strip())
    for child in node:
        child_text = collapsed_node_text(child)
        if child_text:
            parts.append(child_text)
        if child.tail and child.tail.strip():
            parts.append(child.tail.strip())
    return re.sub(r"\s+", " ", " ".join(parts)).strip()


def lexical_host_text(node: etree._Element) -> str:
    for attr_name in HOST_ATTR_NAMES:
        value = node.attrib.get(attr_name, "").strip()
        if value:
            return "HOST"
    return ""


def html_entity_literal(xml_escape: str) -> str:
    return xml_escape.replace("&amp;", "&", 1)


def classify_ampersand_token(token: str, schema: "RuleSchema | None" = None) -> str | None:
    if is_trackable_entity_token(token, schema):
        if token.endswith(";") and decode_standard_entity_token(token) != token:
            return "decodable_leftover"
        return "unresolved_entity_like_literal"
    if looks_like_entity_literal(token.strip("&;"), token):
        return "literal_ampersand_text"
    return None


def is_trackable_entity_token(token: str, schema: "RuleSchema | None" = None) -> bool:
    if token.startswith("&#"):
        return token.endswith(";")
    if token.endswith(";"):
        return True
    if schema is None:
        return False
    rule = schema.find_rule(token)
    return bool(rule and rule.family == "entity" and SEMICOLONLESS_ENTITY_TAIL_RE.search(token))


def looks_like_entity_literal(name: str, matched_xml_escape: str) -> bool:
    if not name or len(name) <= 1:
        return False
    if name.startswith("#"):
        return True
    if matched_xml_escape.endswith(";"):
        return True
    if name.isupper() and len(name) <= 3:
        return False
    if name.endswith(".") and name[:-1].isupper() and len(name[:-1]) <= 3:
        return False
    if any(ch.islower() for ch in name):
        return True
    if any(ch in "-._0123456789" for ch in name):
        return True
    return len(name) >= 4


def sample_contexts(contexts) -> list[str]:
    seen: list[str] = []
    for context in contexts:
        if context and context not in seen:
            seen.append(context)
        if len(seen) >= 5:
            break
    return seen


def element_signature(element: etree._Element) -> str:
    attrs = " ".join(f'{key}="{value}"' for key, value in sorted(element.attrib.items()))
    return f"<{element.tag}{(' ' + attrs) if attrs else ''}>"


def element_context(element: etree._Element) -> str:
    text = " ".join(chunk.strip() for chunk in element.itertext() if chunk.strip())
    return re.sub(r"\s+", " ", text)[:160]
