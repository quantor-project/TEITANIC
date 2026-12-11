from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class SourceFileRecord:
    corpus_name: str
    region: str
    channel: str
    source_path: str
    filename_pattern_type: str
    canonical_file_id: str
    detected_encoding: str
    decode_strategy: str
    raw_text: str


class SourceParagraph(str):
    """A raw paragraph that was a <p>...</p> in the source. Only these become <p> in the
    output; every other raw paragraph (spoken text units, GB/EA rows, written text outside
    any <p>) writes its <s> elements directly into <body>/<div>."""


@dataclass(frozen=True)
class ExtractedTextSource:
    source_path: str
    canonical_file_id: str
    part_key: str
    raw_paragraphs: list[str]
    # False where the source marks no text units at all (ICE_NIG written): the text is
    # then written straight into <p>/<head> without inventing <s> elements.
    has_sentence_markup: bool = True
    # Speaker of each raw paragraph (spoken only), parallel to raw_paragraphs: lower-case
    # letters ("a", "zd") or "" where the source gives none. Empty list: no speakers.
    speakers: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ExtractionResult:
    text_sources: list[ExtractedTextSource]
    notes_by_source_path: dict[str, str]


@dataclass(frozen=True)
class CleanNode:
    tag: str
    attrs: dict[str, str] = field(default_factory=dict)
    children: list[str | "CleanNode" | "SentenceBoundary"] = field(default_factory=list)


@dataclass(frozen=True)
class SentenceBoundary:
    family: str
    raw_marker: str = ""
    # Set only on the SPEAKER_FAMILY boundary put at the start of each spoken unit; the
    # writer appends it to the ids of the <s> that follow ("..._s12_a").
    speaker: str = ""


SPEAKER_FAMILY = "SPEAKER"


@dataclass(frozen=True)
class PreparedParagraph:
    children: list[str | CleanNode | SentenceBoundary]
    in_source_paragraph: bool = False


@dataclass(frozen=True)
class PreparedText:
    text_id: str
    source_path: str
    canonical_file_id: str
    source_part: str
    paragraphs: list[PreparedParagraph]
    has_sentence_markup: bool = True


@dataclass(frozen=True)
class CorpusBuildResult:
    texts: list[PreparedText]
    source_files_processed: int
    texts_generated: int
    paragraphs_kept: int
    paragraphs_pruned: int


@dataclass(frozen=True)
class LabelHit:
    label: str
    normalized_key: str
    context: str
    corpus_name: str | None = None


@dataclass(frozen=True)
class Action:
    kind: str
    tag: str | None = None
    attrs: dict[str, str] = field(default_factory=dict)
    text: str | None = None
    mode: str | None = None
    attr_name: str | None = None
    default_payload: str | None = None


@dataclass
class PendingSpan:
    tag: str
    mode: str
    attrs: dict[str, str] = field(default_factory=dict)
    attr_name: str | None = None
    default_payload: str | None = None
    chunks: list[str | CleanNode | SentenceBoundary] = field(default_factory=list)
