from __future__ import annotations

from extractors.common import SHARED_SPOKEN_ANCHOR_RE, SPEAKER_MARKER_RE, group_dicts_in_order, normalize_speaker, retained_prefix
from shared.models import ExtractedTextSource, SourceFileRecord
from shared.source_boundaries import HASH_NUMBERED_ANCHOR_RE


def extract_shared_spoken_record(record: SourceFileRecord) -> list[ExtractedTextSource]:
    matches = list(SHARED_SPOKEN_ANCHOR_RE.finditer(record.raw_text))
    if not matches and HASH_NUMBERED_ANCHOR_RE.search(record.raw_text):
        return [
            ExtractedTextSource(
                source_path=record.source_path,
                canonical_file_id=record.canonical_file_id,
                part_key="1",
                raw_paragraphs=[record.raw_text],
            )
        ]
    utterances: list[dict[str, str]] = []
    markers = [(marker.start(), marker.group("speaker")) for marker in SPEAKER_MARKER_RE.finditer(record.raw_text)]
    for index, match in enumerate(matches):
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(record.raw_text)
        utterances.append(
            {
                "part": match.group("part"),
                # The anchor's own speaker field; where it has none, the last <$X> before it.
                "speaker": normalize_speaker(
                    match.group("speaker")
                    or next((speaker for position, speaker in reversed(markers) if position < match.start()), "")
                ),
                "content": f"{retained_prefix(match.group('prefix'))}{record.raw_text[start:end]}",
            }
        )
    return [
        ExtractedTextSource(
            source_path=record.source_path,
            canonical_file_id=record.canonical_file_id,
            part_key=part,
            raw_paragraphs=[item["content"] for item in grouped],
            speakers=[item["speaker"] for item in grouped],
        )
        for part, grouped in group_dicts_in_order(utterances, "part")
    ]
