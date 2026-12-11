from __future__ import annotations

import html
import re
import unicodedata

from lxml import etree


ENTITY_TOKEN_RE = re.compile(r"&(#[0-9]+|#x[0-9A-Fa-f]+|[A-Za-z][A-Za-z0-9_.:-]*);?")
COMPLETE_ENTITY_RE = re.compile(r"&(#[0-9]+|#x[0-9A-Fa-f]+|[A-Za-z][A-Za-z0-9_.:-]*);")
XML_ESCAPED_ENTITY_RE = re.compile(r"&amp;(#[0-9]+|#x[0-9A-Fa-f]+|[A-Za-z][A-Za-z0-9_.:-]*);?")
AMP_PREFIX_RE = re.compile(r"&amp;")
TAG_RE = re.compile(r"<[^<>]+>")
PAYLOAD_ATTR_NAMES = {"ins", "lang", "name", "nr", "text", "transcription", "value"}

COMBINING_MARKS = {
    "acute": "\u0301",
    "grave": "\u0300",
    "circumflex": "\u0302",
    "umlaut": "\u0308",
    "cedilla": "\u0327",
    "cedille": "\u0327",
    "macron": "\u0304",
}

# This map is intentionally limited to nonstandard corpus pseudo-entities that
# Python's html.unescape() cannot decode on its own.
EXACT_NONSTANDARD_ENTITY_MAP = {
    "ampersand": "&",
    "arrow": "→",
    "arrowhead": "➤",
    "asterisk": "*",
    "atsign": "@",
    "aeligature": "æ",
    "AEligature": "Æ",
    "Angstrom": "Å",
    "approximate-sign": "≈",
    "because-symbol": "∵",
    "bidirectional-arrow": "↔",
    "black-square": "■",
    "cbrack": "]",
    "centavo": "¢",
    "circle": "○",
    "club": "♣",
    "copyright": "©",
    "crback": "]",
    "curved-dash": "~",
    "dash": "-",
    "degee": "°",
    "degree": "°",
    "dgree": "°",
    "dotted-line": "...",
    "dolalr": "$",
    "down-arrow": "↓",
    "double-arrow": "↔",
    "double-cross": "‡",
    "EACUTE": "É",
    "equal-or-less-than": "≤",
    "equal-or-less-": "≤",
    "esszett": "ß",
    "gamma": "γ",
    "ggt": "≫",
    "greater-than": ">",
    "gteq": "≥",
    "hash": "#",
    "heart": "♥",
    "infinity": "∞",
    "left-arrow": "←",
    "left-cbrack": "[",
    "less-than": "<",
    "larger-than": ">",
    "ldquuo": "“",
    "line": "―",
    "long-dash": "-",
    "longS": "ſ",
    "longdash": "-",
    "lteq": "≤",
    "ntidle": "ñ",
    "numl": "ñ",
    "obrack": "[",
    "oeligature": "œ",
    "one": "1",
    "per-thousand": "‰",
    "peso": "₱",
    "plus-minus": "±",
    "plus-or-minus": "±",
    "pound-sign": "£",
    "percent": "%",
    "right-cbrack": "]",
    "right-arrow": "→",
    "rqduo": "”",
    "rsdquo": "”",
    "scol": ";",
    "semi": ";",
    "smileyface": ":)",
    "smaller-than": "<",
    "square-root": "√",
    "squared": "²",
    "spade": "♠",
    "swung-dash": "~",
    "swungdash": "~",
    "theta": "θ",
    "up-arrow": "↑",
    "very-long-dash": "—",
}

DIACRITIC_NAME_RE = re.compile(r"^(?P<base>[A-Za-z])(?P<mark>acute|grave|circumflex|umlaut|cedilla|cedille|macron)$")
# "n": footnote numbers (<ref n="...">) taken from the source text.
AUDIT_ATTR_NAMES = {"text", "tail", "ins", "lang", "n", "name", "nr", "text", "transcription", "value"}
SPACED_NONSTANDARD_ENTITY_REPLACEMENTS = [
    (re.compile(r"&approximate-\s+sign;", re.IGNORECASE), "&approximate-sign;"),
    (re.compile(r"&equal-\s+or-less-than;", re.IGNORECASE), "&equal-or-less-than;"),
    (re.compile(r"&equal-or-less-\s+than;", re.IGNORECASE), "&equal-or-less-than;"),
    (re.compile(r"&per-\s+thousand;", re.IGNORECASE), "&per-thousand;"),
    (re.compile(r"&plus-\s+minus;", re.IGNORECASE), "&plus-minus;"),
]
CONTEXTUAL_NONSTANDARD_REPLACEMENTS = [
    (re.compile(r"S&circumflex;reté"), "Sûreté"),
    (re.compile(r"C&circumflex;té"), "Côté"),
    (re.compile(r"c&circumflex;te"), "côte"),
    (re.compile(r"h&circumflex;telier"), "hôtelier"),
    (re.compile(r"&Icircumflex:le"), "Île"),
    (re.compile(r"&orders\."), "disorders."),
]
PARTIAL_RESIDUE_REPLACEMENTS = [
    (re.compile(r"&ersand(?=\b|[A-Za-z0-9])"), "&"),
    (re.compile(r"£-sign;"), "£"),
]


def html_unescape_stable(text: str, max_passes: int = 3) -> str:
    current = text
    for _ in range(max_passes):
        updated = html.unescape(current)
        if updated == current:
            return current
        current = updated
    return current


def normalize_text_payload(text: str, entity_map: dict[str, str] | None = None) -> str:
    return text


def normalize_node_attrs(attrs: dict[str, str], entity_map: dict[str, str] | None = None) -> dict[str, str]:
    normalized: dict[str, str] = {}
    for name, value in attrs.items():
        if name.lower() in PAYLOAD_ATTR_NAMES:
            normalized[name] = sanitize_attribute_payload(value, entity_map)
        else:
            normalized[name] = value
    return normalized


def sanitize_attribute_payload(text: str, entity_map: dict[str, str] | None = None) -> str:
    working = TAG_RE.sub(" ", text)
    working = re.sub(r"\s+", " ", working).strip()
    return working


def prepare_entity_text(label: str, replacement: str | None = None, surface_action: str | None = None) -> str:
    token = (replacement or "").strip()
    if surface_action == "remove_label":
        return ""
    if token and not token.startswith("<"):
        # Nonstandard entity rewrites such as "&dotted-" -> "&dotted-line;"
        # are preserved as text here and decoded only in the final entity pass.
        if surface_action == "replace_label":
            return token
    return label


def apply_entity_mode_b(tree: etree._ElementTree, max_passes: int = 3) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    root = tree.getroot()
    for element in root.iter():
        location = xml_location(element)
        if element.text:
            new_text, new_rows = transform_value_with_audit(
                element.text,
                location_type="text",
                element_name=element.tag,
                attribute_name="",
                location=location,
                max_passes=max_passes,
            )
            element.text = new_text
            rows.extend(new_rows)
        for attr_name, attr_value in list(element.attrib.items()):
            if attr_name.lower() not in AUDIT_ATTR_NAMES:
                continue
            new_value, new_rows = transform_value_with_audit(
                attr_value,
                location_type="attribute",
                element_name=element.tag,
                attribute_name=attr_name,
                location=location,
                max_passes=max_passes,
            )
            element.attrib[attr_name] = new_value
            rows.extend(new_rows)
        for child in element:
            if child.tail:
                child_location = xml_location(child)
                new_tail, new_rows = transform_value_with_audit(
                    child.tail,
                    location_type="tail",
                    element_name=child.tag,
                    attribute_name="",
                    location=child_location,
                    max_passes=max_passes,
                )
                child.tail = new_tail
                rows.extend(new_rows)
    return rows


def transform_value_with_audit(
    text: str,
    *,
    location_type: str,
    element_name: str,
    attribute_name: str,
    location: dict[str, str],
    max_passes: int = 3,
) -> tuple[str, list[dict[str, str]]]:
    if "&" not in text:
        return text, []

    original = text
    transformed = transform_entity_text(text, max_passes=max_passes)
    rows: list[dict[str, str]] = []

    for match in XML_ESCAPED_ENTITY_RE.finditer(original):
        token = "&" + match.group(1)
        if is_standard_or_numeric_entity(token):
            rows.append(
                make_entity_audit_row(
                    location_type=location_type,
                    element_name=element_name,
                    attribute_name=attribute_name,
                    location=location,
                    token_or_pattern=match.group(0),
                    classification="double_escaped_standard_entity_resolved" if transformed != original else "unsafe_to_resolve_without_manual_review",
                    before_context=context_snippet(original, match.start(), match.end()),
                    after_context=context_snippet(transformed, 0, len(transformed)),
                    resolution=transformed if transformed != original else original,
                    notes="html.unescape-based final pass",
                )
            )

    for match in ENTITY_TOKEN_RE.finditer(original):
        token = match.group(0)
        if is_standard_or_numeric_entity(token):
            rows.append(
                make_entity_audit_row(
                    location_type=location_type,
                    element_name=element_name,
                    attribute_name=attribute_name,
                    location=location,
                    token_or_pattern=token,
                    classification="standard_html_entity_resolved" if transformed != original else "unsafe_to_resolve_without_manual_review",
                    before_context=context_snippet(original, match.start(), match.end()),
                    after_context=context_snippet(transformed, 0, len(transformed)),
                    resolution=transformed if transformed != original else original,
                    notes="html.unescape-based final pass",
                )
            )

    for finding in classify_entity_like_literals(transformed):
        rows.append(
            make_entity_audit_row(
                location_type=location_type,
                element_name=element_name,
                attribute_name=attribute_name,
                location=location,
                token_or_pattern=finding["token"],
                classification=finding["classification"],
                before_context=context_snippet(original, 0, len(original)),
                after_context=finding["context"],
                resolution=transformed,
                notes=finding["notes"],
            )
        )
    return transformed, rows


def transform_entity_text(text: str, max_passes: int = 3) -> str:
    current = text
    for _ in range(max_passes):
        updated = apply_contextual_nonstandard_replacements(current)
        updated = normalize_spaced_nonstandard_entities(updated)
        updated = decode_partial_residue_patterns(updated)
        updated = decode_amp_prefixes(updated)
        updated = apply_contextual_nonstandard_replacements(updated)
        updated = normalize_spaced_nonstandard_entities(updated)
        updated = decode_partial_residue_patterns(updated)
        updated = decode_standard_tokens(updated)
        updated = decode_exact_nonstandard_tokens(updated)
        if updated == current:
            break
        current = updated
    return current


def apply_contextual_nonstandard_replacements(text: str) -> str:
    updated = text
    for pattern, replacement in CONTEXTUAL_NONSTANDARD_REPLACEMENTS:
        updated = pattern.sub(replacement, updated)
    return updated


def normalize_spaced_nonstandard_entities(text: str) -> str:
    updated = text
    for pattern, replacement in SPACED_NONSTANDARD_ENTITY_REPLACEMENTS:
        updated = pattern.sub(replacement, updated)
    return updated


def decode_partial_residue_patterns(text: str) -> str:
    updated = text
    for pattern, replacement in PARTIAL_RESIDUE_REPLACEMENTS:
        updated = pattern.sub(replacement, updated)
    return updated


def decode_amp_prefixes(text: str) -> str:
    return AMP_PREFIX_RE.sub(lambda match: html.unescape(match.group(0)), text)


def decode_standard_tokens(text: str) -> str:
    def repl(match: re.Match[str]) -> str:
        token = match.group(0)
        if not is_standard_or_numeric_entity(token):
            return token
        decoded = decode_standard_entity_token(token)
        return decoded if decoded != token else token

    return ENTITY_TOKEN_RE.sub(repl, text)


def decode_exact_nonstandard_tokens(text: str) -> str:
    def repl(match: re.Match[str]) -> str:
        token = match.group(0)
        resolved = resolve_exact_nonstandard_token(token)
        return resolved if resolved is not None else token

    return ENTITY_TOKEN_RE.sub(repl, text)


def is_standard_or_numeric_entity(token: str) -> bool:
    if not token.startswith("&"):
        return False
    if token.startswith("&#"):
        return True
    name = token[1:].rstrip(";")
    return name in html.entities.html5 or f"{name};" in html.entities.html5


def decode_standard_entity_token(token: str) -> str:
    if not is_standard_or_numeric_entity(token):
        return token
    decoded = html.unescape(token)
    if decoded == token and not token.startswith("&#") and not token.endswith(";"):
        decoded = html.unescape(token + ";")
    return decoded if decoded != token else token


def resolve_exact_nonstandard_token(token: str) -> str | None:
    if token.startswith("&#"):
        return None
    name = token[1:].rstrip(";")
    if is_standard_or_numeric_entity(token):
        return None
    if name in EXACT_NONSTANDARD_ENTITY_MAP:
        return EXACT_NONSTANDARD_ENTITY_MAP[name]
    if name.upper() in {"THETA", "DELTA", "GAMMA"}:
        return {"THETA": "Θ", "DELTA": "Δ", "GAMMA": "Γ"}[name.upper()]
    diacritic_match = DIACRITIC_NAME_RE.match(name)
    if diacritic_match:
        return compose_diacritic(diacritic_match.group("base"), diacritic_match.group("mark"))
    return None


def compose_diacritic(base: str, mark: str) -> str:
    return unicodedata.normalize("NFC", base + COMBINING_MARKS[mark.lower()])


def decodable_xml_escaped_entities(raw_xml: str, entity_map: dict[str, str] | None = None) -> list[str]:
    leftovers: list[str] = []
    for match in XML_ESCAPED_ENTITY_RE.finditer(raw_xml):
        inner = "&" + match.group(1)
        if is_standard_or_numeric_entity(inner):
            leftovers.append(match.group(0))
    return leftovers


def classify_entity_like_literals(text: str) -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []
    for match in ENTITY_TOKEN_RE.finditer(text):
        token = match.group(0)
        if is_standard_or_numeric_entity(token):
            if token.endswith(";"):
                findings.append(
                    {
                        "token": token,
                        "classification": "true_unresolved_semicolon_entity",
                        "context": context_snippet(text, match.start(), match.end()),
                        "notes": "standard or numeric entity literal survived parsed text",
                    }
                )
            continue

        exact = resolve_exact_nonstandard_token(token)
        if exact is not None:
            findings.append(
                {
                    "token": token,
                    "classification": "nonstandard_corpus_entity_candidate",
                    "context": context_snippet(text, match.start(), match.end()),
                    "notes": "exact nonstandard entity candidate remained literal",
                }
            )
            continue

        if is_partial_residue(token):
            findings.append(
                {
                    "token": token,
                    "classification": "suspected_partial_unescape_residue",
                    "context": context_snippet(text, match.start(), match.end()),
                    "notes": "looks like a partially decoded pseudo-entity residue",
                }
            )
            continue

        if is_likely_literal_ampersand_context(text, match.start(), match.end(), token):
            findings.append(
                {
                    "token": token,
                    "classification": "literal_ampersand_context",
                    "context": context_snippet(text, match.start(), match.end()),
                    "notes": "literal ampersand inside lexical content",
                }
            )
            continue

        if token.endswith(";"):
            findings.append(
                {
                    "token": token,
                    "classification": "nonstandard_corpus_entity_candidate",
                    "context": context_snippet(text, match.start(), match.end()),
                    "notes": "nonstandard semicolon-terminated entity candidate",
                }
            )
        else:
            findings.append(
                {
                    "token": token,
                    "classification": "unsafe_to_resolve_without_manual_review",
                    "context": context_snippet(text, match.start(), match.end()),
                    "notes": "semicolonless entity-like literal is ambiguous",
                }
            )
    return findings


def is_partial_residue(token: str) -> bool:
    lowered = token.lower()
    return (
        lowered.startswith("&ersand")
        or "circumflex" in lowered
        or lowered.endswith("-sign;")
        or lowered.endswith("-sign")
        or lowered.startswith("&dolalr")
        or lowered.startswith("&dgree")
        or lowered.startswith("&degee")
    )


def is_likely_literal_ampersand_context(text: str, start: int, end: int, token: str) -> bool:
    name = token[1:]
    prev_char = text[start - 1] if start > 0 else ""
    next_char = text[end] if end < len(text) else ""
    stripped = name.rstrip(";")
    if stripped.lower() == "c" and (not next_char or next_char.isspace() or next_char in {"'", "’", ".", ",", ";", ":"}):
        return True
    if prev_char.isalnum() and stripped and (stripped[0].isalnum() or stripped[0] in {"-", "_"}):
        return True
    if stripped.isupper() and len(stripped) <= 8:
        return True
    if re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]*$", stripped) and next_char.isalnum():
        return True
    if stripped in {"ANNA", "T", "T-based", "T-friendly", "P", "R", "REIL02"}:
        return True
    return False


def make_entity_audit_row(
    *,
    location_type: str,
    element_name: str,
    attribute_name: str,
    location: dict[str, str],
    token_or_pattern: str,
    classification: str,
    before_context: str,
    after_context: str,
    resolution: str,
    notes: str,
) -> dict[str, str]:
    return {
        "LocationType": location_type,
        "Element": element_name,
        "AttributeName": attribute_name,
        "TextId": location["text_id"],
        "ParagraphId": location["paragraph_id"],
        "SentenceId": location["sentence_id"],
        "TokenOrPattern": token_or_pattern,
        "Classification": classification,
        "BeforeContext": before_context,
        "AfterContext": after_context,
        "Resolution": resolution,
        "Notes": notes,
    }


def xml_location(element: etree._Element) -> dict[str, str]:
    text_id = ""
    paragraph_id = ""
    sentence_id = ""
    current: etree._Element | None = element
    while current is not None:
        if current.tag == "s" and not sentence_id:
            sentence_id = current.attrib.get("id", "")
        if current.tag == "p" and not paragraph_id:
            paragraph_id = current.attrib.get("id", "")
        if current.tag == "text" and not text_id:
            text_id = current.attrib.get("id", "")
        current = current.getparent()
    return {"text_id": text_id, "paragraph_id": paragraph_id, "sentence_id": sentence_id}


def context_snippet(text: str, start: int, end: int, width: int = 80) -> str:
    left = max(0, start - width)
    right = min(len(text), end + width)
    return re.sub(r"\s+", " ", text[left:right]).strip()
