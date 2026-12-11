from __future__ import annotations

import re

from extractors.common import normalize_speaker, split_subtext_blocks, split_turn_into_units, wrap_unmarked_extra_corpus_units
from shared.models import ExtractedTextSource, SourceFileRecord


JAMAICA_SPOKEN_RE = re.compile(r"<\$(?P<speaker>[^>\s]+)\s*>", re.IGNORECASE)


def extract_jamaica_spoken_record(record: SourceFileRecord) -> list[ExtractedTextSource]:
    text_sources: list[ExtractedTextSource] = []
    for subtext_id, block_text in split_subtext_blocks(record.raw_text):
        paragraphs, speakers = jamaica_spoken_paragraphs(wrap_unmarked_extra_corpus_units(block_text))
        if paragraphs:
            text_sources.append(
                ExtractedTextSource(
                    source_path=record.source_path,
                    canonical_file_id=record.canonical_file_id,
                    part_key=subtext_id,
                    raw_paragraphs=paragraphs,
                    speakers=speakers,
                )
            )
    return text_sources


def jamaica_spoken_paragraphs(text: str) -> tuple[list[str], list[str]]:
    """The text units of a block, and the speaker of each ("" before the first turn)."""
    matches = list(JAMAICA_SPOKEN_RE.finditer(text))
    if not matches:
        units = split_turn_into_units(text) if text.strip() else []
        return units, [""] * len(units)
    paragraphs: list[str] = []
    speakers: list[str] = []
    for index, match in enumerate(matches):
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        units = split_turn_into_units(text[start:end])
        paragraphs.extend(units)
        speakers.extend([normalize_speaker(match.group("speaker"))] * len(units))
    return paragraphs, speakers
