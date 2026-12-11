from __future__ import annotations

import re
from collections import Counter


ICE_UNIT_ANCHOR_RE = re.compile(
    r"<ICE-(?P<ice_code>[A-Za-z]+):(?P<file_code>[swSW]\d[a-zA-Z]-?\d{3})#"
    r"(?P<unit_id>X?\d+):(?P<part_key>\d+)(?::(?P<speaker>[^>:\s]+))?>",
    re.IGNORECASE,
)
HASH_BOUNDARY_RE = re.compile(r"<#\s*>")
HASH_NUMBERED_ANCHOR_RE = re.compile(
    r"<#(?P<unit_id>X?\d+):(?P<part_key>\d+)(?::(?P<speaker>[^>:\s]+))?>",
    re.IGNORECASE,
)

ICE_UNIT_ANCHOR_TOKEN_RE = re.compile(rf"^{ICE_UNIT_ANCHOR_RE.pattern}$", re.IGNORECASE)
HASH_BOUNDARY_TOKEN_RE = re.compile(r"^<#\s*>$")
HASH_NUMBERED_ANCHOR_TOKEN_RE = re.compile(rf"^{HASH_NUMBERED_ANCHOR_RE.pattern}$", re.IGNORECASE)
SOURCE_BOUNDARY_TOKEN_RE = re.compile(
    r"<ICE-[A-Za-z]+:[swSW]\d[a-zA-Z]-?\d{3}#X?\d+:\d+(?::[^>:\s]+)?>"
    r"|<#X?\d+:\d+(?::[^>:\s]+)?>"
    r"|<#\s*>",
    re.IGNORECASE,
)


def boundary_family(token: str) -> str:
    if ICE_UNIT_ANCHOR_TOKEN_RE.match(token):
        return "ICE_UNIT_ANCHOR"
    if HASH_BOUNDARY_TOKEN_RE.match(token):
        return "HASH_BOUNDARY"
    if HASH_NUMBERED_ANCHOR_TOKEN_RE.match(token):
        return "HASH_NUMBERED_ANCHOR"
    return ""


def is_source_boundary_token(token: str) -> bool:
    return bool(boundary_family(token))


def source_boundary_count_by_policy(text: str, *, include_gb_rows: int = 0) -> int:
    return (
        len(ICE_UNIT_ANCHOR_RE.findall(text))
        + len(HASH_BOUNDARY_RE.findall(text))
        + len(HASH_NUMBERED_ANCHOR_RE.findall(text))
        + include_gb_rows
    )


def source_boundary_family_counts(text: str, *, include_gb_rows: int = 0) -> Counter[str]:
    return Counter(
        {
            "ICE_UNIT_ANCHOR": len(ICE_UNIT_ANCHOR_RE.findall(text)),
            "HASH_BOUNDARY": len(HASH_BOUNDARY_RE.findall(text)),
            "HASH_NUMBERED_ANCHOR": len(HASH_NUMBERED_ANCHOR_RE.findall(text)),
            "GB_TSV_ROW": include_gb_rows,
        }
    )


def source_boundary_tokens(text: str) -> list[str]:
    return [match.group(0) for match in SOURCE_BOUNDARY_TOKEN_RE.finditer(text)]
