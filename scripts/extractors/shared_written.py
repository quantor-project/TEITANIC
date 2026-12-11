from __future__ import annotations

from extractors.common import extract_written_blocks, extract_written_part_segments
from shared.models import ExtractedTextSource, SourceFileRecord


def extract_shared_written_record(record: SourceFileRecord) -> list[ExtractedTextSource]:
    text_sources: list[ExtractedTextSource] = []
    for part, part_text in extract_written_part_segments(record.raw_text):
        blocks = extract_written_blocks(part_text)
        if blocks:
            text_sources.append(
                ExtractedTextSource(
                    source_path=record.source_path,
                    canonical_file_id=record.canonical_file_id,
                    part_key=part,
                    raw_paragraphs=blocks,
                )
            )
    return text_sources

