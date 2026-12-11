from __future__ import annotations

import re

from extractors.common import extract_written_blocks, split_subtext_blocks
from shared.models import ExtractedTextSource, SourceFileRecord
from shared.source_boundaries import HASH_BOUNDARY_RE, HASH_NUMBERED_ANCHOR_RE, ICE_UNIT_ANCHOR_RE


IRELAND_WRITTEN_RE = re.compile(r"<(?P<file_code>w\d[a-z]-?\d{3})\$(?P<part>[^>]+)>", re.IGNORECASE)
FALLBACK_FILE_HEADER_RE = re.compile(
    r"(?is)^\s*"
    r"(?:<W\d[A-Z]-?\d{3}[^>\n]*>\s*)?"
    r"(?:<I>\s*)?"
    r"(?:(?:W\d[A-Z]-?\d{3}\$[A-Z]>|<W\d[A-Z]>-?\d{3}\$[A-Z]>)\s*)+"
)
# Start of an <I> block whose $-marker IRELAND_WRITTEN_RE can't read: optional file
# title (first block only), the <I>, then an optional malformed marker such as
# W2C-014's "<W2C-0141$A>" or W2C-012's "<W2C-12$A>". Some blocks have no marker at
# all (W2D-009's second subtext).
MARKERLESS_BLOCK_HEADER_RE = re.compile(
    r"(?is)^\s*(?:<W\d[A-Z]-?\d{3}[^>\n]*>\s*)?<I>\s*(?:<?W\d[A-Z]>?-?\d{2,4}\$[A-Z]+>\s*)?"
)


def extract_ireland_written_record(record: SourceFileRecord) -> list[ExtractedTextSource]:
    matches = list(IRELAND_WRITTEN_RE.finditer(record.raw_text))
    if not matches:
        blocks = strip_fallback_source_headers(extract_written_blocks(record.raw_text))
        has_source_boundaries = bool(
            HASH_BOUNDARY_RE.search(record.raw_text)
            or HASH_NUMBERED_ANCHOR_RE.search(record.raw_text)
            or ICE_UNIT_ANCHOR_RE.search(record.raw_text)
        )
        if blocks and (has_source_boundaries or record.raw_text.strip()):
            return [
                ExtractedTextSource(
                    source_path=record.source_path,
                    canonical_file_id=record.canonical_file_id,
                    part_key="fallback",
                    raw_paragraphs=blocks,
                )
            ]
        return []
    # Subtexts are the <I>...</I> blocks; the <W1A-001$A> markers inside them are not
    # subtext ids (e.g. W1B-001's seven letters are all "$A"), only paragraph anchors.
    text_sources: list[ExtractedTextSource] = []
    for subtext_id, block_text in split_subtext_blocks(record.raw_text):
        block_matches = list(IRELAND_WRITTEN_RE.finditer(block_text))
        paragraphs: list[str] = []
        if not block_matches:
            paragraphs = extract_written_blocks(MARKERLESS_BLOCK_HEADER_RE.sub(" ", block_text, count=1))
        for index, match in enumerate(block_matches):
            start = match.end()
            end = block_matches[index + 1].start() if index + 1 < len(block_matches) else len(block_text)
            paragraphs.extend(extract_written_blocks(block_text[start:end]))
        if paragraphs:
            text_sources.append(
                ExtractedTextSource(
                    source_path=record.source_path,
                    canonical_file_id=record.canonical_file_id,
                    part_key=subtext_id,
                    raw_paragraphs=paragraphs,
                )
            )
    return text_sources


def strip_fallback_source_headers(blocks: list[str]) -> list[str]:
    cleaned_blocks: list[str] = []
    for index, block in enumerate(blocks):
        # type(block) keeps a SourceParagraph a SourceParagraph.
        cleaned = type(block)(FALLBACK_FILE_HEADER_RE.sub(" ", block, count=1)) if index == 0 else block
        if cleaned.strip():
            cleaned_blocks.append(cleaned)
    return cleaned_blocks
