from __future__ import annotations

import re

from extractors.common import extract_written_blocks, split_subtext_blocks, wrap_unmarked_extra_corpus_units
from shared.models import ExtractedTextSource, SourceFileRecord


JAMAICA_WRITTEN_OPEN_RE = re.compile(r"<I>")
JAMAICA_WRITTEN_CLOSE_RE = re.compile(r"</I>\s*$", re.IGNORECASE | re.DOTALL)


def extract_jamaica_written_record(record: SourceFileRecord) -> list[ExtractedTextSource]:
    if not JAMAICA_WRITTEN_OPEN_RE.search(record.raw_text):
        blocks = extract_written_blocks(wrap_unmarked_extra_corpus_units(record.raw_text))
        if not blocks:
            return []
        return [
            ExtractedTextSource(
                source_path=record.source_path,
                canonical_file_id=record.canonical_file_id,
                part_key="1",
                raw_paragraphs=blocks,
            )
        ]
    text_sources: list[ExtractedTextSource] = []
    for index, (subtext_id, block_text) in enumerate(split_subtext_blocks(record.raw_text)):
        # The first block also holds any text before the first <I>; the original
        # extractor dropped that, so keep dropping it.
        section_text = block_text[block_text.index("<I>") + len("<I>"):] if index == 0 else block_text[len("<I>"):]
        section_text = JAMAICA_WRITTEN_CLOSE_RE.sub("", section_text).strip()
        blocks = extract_written_blocks(wrap_unmarked_extra_corpus_units(section_text))
        if blocks:
            text_sources.append(
                ExtractedTextSource(
                    source_path=record.source_path,
                    canonical_file_id=record.canonical_file_id,
                    part_key=subtext_id,
                    raw_paragraphs=blocks,
                )
            )
    return text_sources

