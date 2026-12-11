from __future__ import annotations

import re
from pathlib import Path


FILE_ID_RE = re.compile(r"([sw]\d[a-z]-?\d{3})", re.IGNORECASE)


def canonical_file_id_from_name(filename: str) -> str:
    match = FILE_ID_RE.search(filename.lower())
    if match:
        return match.group(1).replace("-", "")
    stem = Path(filename).stem.lower()
    return re.sub(r"[^a-z0-9]", "", stem)


def filename_pattern_type(path: Path) -> str:
    stem = path.stem
    case_label = "upper" if stem == stem.upper() else "lower" if stem == stem.lower() else "mixed"
    suffix_label = path.suffix[1:].lower() if path.suffix else "noext"
    if FILE_ID_RE.search(path.name):
        return f"ice_standard_{case_label}_{suffix_label}"
    return f"nonstandard_{case_label}_{suffix_label}"


def make_text_id(corpus_prefix: str, canonical_file_id: str, subtext_index: int) -> str:
    return f"{corpus_prefix}_{canonical_file_id.lower()}_t{subtext_index}"


def make_paragraph_id(text_id: str, paragraph_index: int) -> str:
    return f"{text_id}_p{paragraph_index}"


def make_sentence_id(text_id: str, sentence_index: int, speaker: str = "") -> str:
    """"ice_canada_s1a001_t1_s6", or "ice_canada_s1a001_t1_s6_a" when spoken by <$A>."""
    return f"{text_id}_s{sentence_index}" + (f"_{speaker}" if speaker else "")


SENTENCE_ID_SPEAKER_RE = re.compile(r"_s\d+_(?P<speaker>[a-z]+)$")


def sentence_id_speaker(sentence_id: str) -> str:
    match = SENTENCE_ID_SPEAKER_RE.search(sentence_id)
    return match.group("speaker") if match else ""
