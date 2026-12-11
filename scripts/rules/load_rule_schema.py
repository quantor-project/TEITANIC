from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from pathlib import Path


ATTR_RE = re.compile(r'([A-Za-z_:-][A-Za-z0-9_.:-]*)="([^"]*)"')
TAG_RE = re.compile(r"^<(?P<close>/)?(?P<tag>[A-Za-z_:-][A-Za-z0-9_.:-]*)(?P<attrs>[^>]*)>$")
XML_NAMESPACE = "http://www.w3.org/XML/1998/namespace"


def normalize_attr_key(key: str) -> str:
    # lxml needs xml:* attributes in Clark notation; a literal "xml:foo" string is rejected.
    if key.startswith("xml:"):
        return f"{{{XML_NAMESPACE}}}{key[4:]}"
    return key


@dataclass(frozen=True)
class SchemaRule:
    raw_label: str
    family: str
    surface_action: str
    annotation_action: str
    replacement: str
    confidence: str
    review_status: str


@dataclass(frozen=True)
class FallbackTagDecision:
    decision: str
    label: str


class RuleSchema:
    def __init__(self, rule_path: Path, tags_path: Path | None = None) -> None:
        self.path = rule_path
        self.rules = self._load_rows(rule_path)
        self._exact_lookup = {rule.raw_label: rule for rule in self.rules}
        self._folded_lookup = {self._fold(rule.raw_label): rule for rule in self.rules}
        self.fallback_tags = self._load_fallback_tags(tags_path) if tags_path else {}
        self.entity_map = self._build_entity_map()

    def find_rule(self, label: str) -> SchemaRule | None:
        return self._exact_lookup.get(label) or self._folded_lookup.get(self._fold(label))

    def fallback_decision(self, label: str) -> FallbackTagDecision | None:
        return self.fallback_tags.get(label) or self.fallback_tags.get(self._fold(label))

    def parse_replacement(self, replacement: str) -> tuple[str, str | None, dict[str, str], str | None]:
        replacement = replacement.strip()
        if not replacement:
            return ("empty", None, {}, None)
        if replacement.startswith("</") and replacement.endswith(">"):
            match = TAG_RE.match(replacement)
            if not match:
                return ("text", None, {}, replacement)
            return ("close", match.group("tag").lower(), {}, None)
        if replacement.startswith("<") and replacement.endswith(">"):
            match = TAG_RE.match(replacement)
            if not match:
                return ("text", None, {}, replacement)
            attrs = {normalize_attr_key(key.lower()): value for key, value in ATTR_RE.findall(match.group("attrs"))}
            return ("open", match.group("tag").lower(), attrs, None)
        return ("text", None, {}, replacement)

    @staticmethod
    def _load_rows(path: Path) -> list[SchemaRule]:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            return [
                SchemaRule(
                    raw_label=row["raw_label"],
                    family=row["family"],
                    surface_action=row["surface_action"],
                    annotation_action=row["annotation_action"],
                    replacement=row["replacement"],
                    confidence=row["confidence"],
                    review_status=row["review_status"],
                )
                for row in reader
            ]

    @staticmethod
    def _load_fallback_tags(path: Path | None) -> dict[str, FallbackTagDecision]:
        if path is None or not path.exists():
            return {}
        with path.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            rows = [
                FallbackTagDecision(decision=(row.get("Decision") or "").strip(), label=row["Label"])
                for row in reader
                if row.get("Label")
            ]
        lookup: dict[str, FallbackTagDecision] = {}
        for row in rows:
            lookup[row.label] = row
            lookup[RuleSchema._fold(row.label)] = row
        return lookup

    def _build_entity_map(self) -> dict[str, str]:
        entity_map: dict[str, str] = {}
        for rule in self.rules:
            if rule.family != "entity":
                continue
            if rule.surface_action not in {"decode_entity", "replace_label"}:
                continue
            replacement = (rule.replacement or "").strip()
            if not replacement or replacement.startswith("<"):
                continue
            for key in {rule.raw_label, rule.raw_label.rstrip(";"), rule.raw_label.lstrip("&"), rule.raw_label.strip("&;")}:
                entity_map[key.lower()] = replacement
        return entity_map

    @staticmethod
    def _fold(value: str) -> str:
        value = re.sub(r"\s+", " ", value.strip())
        return value.lower()

