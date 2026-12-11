from __future__ import annotations

import re

from shared.models import Action


FOREIGN_OPEN_RE = re.compile(r"^<(?:&|foreign\s*=\s*)(?P<language>[A-Za-z][A-Za-z0-9 _-]*)>$")
FOREIGN_CLOSE_RE = re.compile(r"^</(?:&/?|foreign\s*=\s*)(?P<language>[A-Za-z][A-Za-z0-9 _-]*)>$")
INDIG_OPEN_RE = re.compile(r"^<ind(?:ig|i)o?(?:\s*=\s*(?P<language>[^>]+))?\s*>$", re.IGNORECASE)
INDIG_CLOSE_RE = re.compile(r"^</ind(?:ig|i)o?(?:\s*=\s*(?P<language>[^>]+))?\s*>$", re.IGNORECASE)

# TEI's global @xml:lang expects a token (BCP 47-like), not free text with spaces.
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"

# The raw ICE markup names languages by full English name, not ISO code; @xml:lang needs
# a real RFC 3066/BCP 47 identifier. Names not in this map fall back to "und" (undetermined)
# with @n preserving what the source actually said ("n" is <foreign>'s free-text label
# attribute -- "gives a number or other label ... not necessarily unique" -- @type isn't
# a legal attribute on <foreign> at all).
LANGUAGE_CODES = {
    "french": "fr",
    "german": "de",
    "greek": "el",
    "hebrew": "he",
    "irish": "ga",
    "italian": "it",
    "japanese": "ja",
    "latin": "la",
    "russian": "ru",
    "samoan": "sm",
    "spanish": "es",
    "thai": "th",
}


def language_attrs(name: str) -> dict[str, str]:
    code = LANGUAGE_CODES.get(name.strip().lower())
    if code:
        return {XML_LANG: code}
    return {XML_LANG: "und", "n": re.sub(r"\s+", "-", name.strip())}


def foreign_action(label: str) -> Action | None:
    match = FOREIGN_CLOSE_RE.match(label)
    if match:
        return Action(kind="close", tag="foreign")
    match = FOREIGN_OPEN_RE.match(label)
    if not match:
        return None
    return Action(kind="open", tag="foreign", mode="node_children", attrs=language_attrs(match.group("language")))


LEGACY_REPLACEMENT_LANGUAGE_RE = re.compile(r'language\s*=\s*"([^"]*)"', re.IGNORECASE)


def action_from_legacy_replacement(replacement: str | None) -> Action | None:
    # Covers raw label spellings foreign_action()'s regexes don't recognize at all
    # (e.g. bare "<French>"/"<banjero>" with no "&" or "foreign=" prefix) -- the CSV
    # rule schema still reliably names the right language per raw label, just with
    # the wrong (non-TEI) "language=" attribute in its replacement text; reuse that
    # language name but route it through language_attrs() for a real xml:lang.
    replacement = (replacement or "").strip()
    if not replacement:
        return None
    if replacement.startswith("</"):
        return Action(kind="close", tag="foreign")
    match = LEGACY_REPLACEMENT_LANGUAGE_RE.search(replacement)
    if not match:
        return None
    return Action(kind="open", tag="foreign", mode="node_children", attrs=language_attrs(match.group(1)))


def indigenous_action(label: str) -> Action | None:
    match = INDIG_CLOSE_RE.match(label)
    if match:
        return Action(kind="close", tag="foreign")
    match = INDIG_OPEN_RE.match(label)
    if not match:
        return None
    # "und" (undetermined) is the reserved RFC 3066/BCP 47 code for "we know it's a real
    # language, just not which one"; @n keeps the original "flagged as indigenous" signal.
    return Action(kind="open", tag="foreign", mode="node_children", attrs={XML_LANG: "und", "n": "indigenous"})

