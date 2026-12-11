from __future__ import annotations

import re
from collections import defaultdict

from extractors.common import normalize_speaker
from shared.models import ExtractedTextSource, ExtractionResult, SourceFileRecord

# DATA/ICE-corpus/ICE_GB_Originals/icegb_{spoken,written}.txt anchor lines, e.g.
# "<ICE-GB:S1A-001 #1:1:A>" (spoken, includes speaker) or "<ICE-GB:W1A-001 #1:1>"
# (written, no speaker). The unit number after "#" occasionally carries a letter
# prefix ("#X2:1") marking an inserted/extraordinary unit -- irrelevant here since
# only the second colon-separated field (the part/subtext key) is used.
GB_ANCHOR_RE = re.compile(r"^<ICE-GB:([A-Za-z0-9]+-[0-9]+)\s+#([^>]+)>$")


def extract_gb_master(record: SourceFileRecord, channel: str) -> ExtractionResult:
    lines = record.raw_text.splitlines()
    grouped: dict[tuple[str, str], list[str]] = defaultdict(list)
    speakers: dict[tuple[str, str], list[str]] = defaultdict(list)
    index = 0
    while index < len(lines):
        match = GB_ANCHOR_RE.match(lines[index])
        if match is None:
            index += 1
            continue
        file_code, unit_ref = match.group(1), match.group(2)
        payload = lines[index + 1] if index + 1 < len(lines) else ""
        unit_parts = unit_ref.split(":")
        part_key = unit_parts[1] if len(unit_parts) > 1 else "1"
        canonical_file_id = file_code.lower().replace("-", "")
        grouped[(canonical_file_id, part_key)].append(payload)
        # Spoken anchors end in the speaker ("#1:1:A"); written ones have no third field.
        speakers[(canonical_file_id, part_key)].append(normalize_speaker(unit_parts[2]) if len(unit_parts) > 2 else "")
        index += 2

    text_sources = [
        ExtractedTextSource(
            source_path=record.source_path,
            canonical_file_id=canonical_file_id,
            part_key=part_key,
            raw_paragraphs=paragraphs,
            speakers=speakers[(canonical_file_id, part_key)] if channel == "spoken" else [],
        )
        # Numeric subtext order: a plain sort would put subtext "10" before "2".
        for (canonical_file_id, part_key), paragraphs in sorted(
            grouped.items(), key=lambda item: (item[0][0], int(item[0][1]) if item[0][1].isdigit() else 0, item[0][1])
        )
    ]
    notes = {
        record.source_path: (
            f"gb_master_rows={sum(len(source.raw_paragraphs) for source in text_sources)}; "
            f"derived_texts={len(text_sources)}"
        )
    }
    return ExtractionResult(text_sources=text_sources, notes_by_source_path=notes)

