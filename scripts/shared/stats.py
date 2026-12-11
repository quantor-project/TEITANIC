from __future__ import annotations

import html
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Iterable

from lxml import etree

from shared.models import ExtractionResult, SourceFileRecord
from shared.source_boundaries import ICE_UNIT_ANCHOR_RE, source_boundary_count_by_policy
from shared.xml_io import parse_xml


SENTENCE_ORIGINAL_COLUMNS = [
    "Corpus",
    "Channel",
    "FileId",
    "SentenceCount",
    "Method",
    "SourceAnchorCount",
    "ExtractedRawUnitCount",
    "TextUnitCount",
    "SourceFileCount",
]
SENTENCE_CLEANED_COLUMNS = ["Corpus", "Channel", "FileId", "SentenceCount", "Method", "TextCount"]
SENTENCE_COMPARISON_COLUMNS = [
    "Corpus",
    "Channel",
    "FileId",
    "OriginalSentenceCount",
    "CleanedSentenceCount",
    "Difference",
    "PercentDifference",
]
WORD_ORIGINAL_COLUMNS = [
    "Corpus",
    "Channel",
    "FileId",
    "WordCount",
    "AuxUntranscribedWordCount",
    "Method",
    "TextUnitCount",
]
WORD_CLEANED_COLUMNS = [
    "Corpus",
    "Channel",
    "FileId",
    "WordCount",
    "AuxUntranscribedWordCount",
    "Method",
    "TextCount",
]
WORD_COMPARISON_COLUMNS = [
    "Corpus",
    "Channel",
    "FileId",
    "OriginalWordCount",
    "CleanedWordCount",
    "Difference",
    "PercentDifference",
]
RESIDUAL_SOURCE_MARKUP_COLUMNS = [
    "Corpus",
    "FileId",
    "TextId",
    "ParagraphId",
    "SentenceId",
    "LocationKind",
    "Element",
    "Attribute",
    "Issue",
    "ValueSnippet",
]

ICE_ANCHOR_RE = ICE_UNIT_ANCHOR_RE
SOURCE_TAG_RE = re.compile(r"<[^<>\n]+>")
SOURCE_ENTITY_RE = re.compile(r"&(#[0-9]+|#x[0-9A-Fa-f]+|[A-Za-z][A-Za-z0-9_.:-]*);?")
WORD_TOKEN_RE = re.compile(
    r"(?i)(?:n't|'s|'m|'re|'ve|'ll|'d)\b|[^\W_]+(?:[-'][^\W_]+)*",
    re.UNICODE,
)
TEXT_FILE_RE = re.compile(r"^ice_[a-z]+_([sw]\d[a-z]\d{3})_t\d+$")
TAG_SHAPED_RESIDUE_RE = re.compile(r"</?[A-Za-z][A-Za-z0-9_.:-]*(?:\s+[^<>]*)?>")
CLOSING_MARKER_FRAGMENT_RE = re.compile(r"/(?:[+\-=?>}]|[A-Za-z]+)>")
TEXT_GT_LT_RE = re.compile(r">\s*<")
SOURCE_BOUNDARY_RESIDUE_RE = re.compile(r"<#|<ICE-", re.IGNORECASE)
SPEAKER_MARKER_FRAGMENT_RE = re.compile(r"<\$\s*[A-Za-z][A-Za-z0-9?]*")

MAIN_LEXICAL_ATTRS = {}
AUX_UNTRANSCRIBED_ATTRS = {"vocal": ("type",)}

TOKENIZATION_RULE = (
    "Words are counted with one shared regex tokenizer for original and cleaned text: "
    "Unicode letter/number tokens may contain internal hyphens or apostrophes, and separate ICE clitic "
    "tokens are counted when they appear as 's, 'm, 're, 've, 'll, 'd, or n't."
)
CLEANED_WORD_ATTRIBUTE_RULE = (
    "Main cleaned word counts include XML text nodes, including the guessed/transcribed text now held "
    "as ordinary element content inside certainty>unclear, del (incomplete words), add, and orig "
    "(what was actually said/written in a normative correction; ICE <=> content is ordinary text). desc content (inside gap/figure/table, "
    "describing omitted material), reg content (the compilers' added form inside choice, ICE <+>), editorial note content "
    "(note type=editorial, compilers' comments from ICE <&>) and "
    "vocal@type are excluded from the main count and reported only as AuxUntranscribedWordCount. "
    "id/lang/code/raw/nr metadata is excluded entirely (fnr is dropped from output; footnote content "
    "is now a plain inline <note> and stays in the main count, as do marginalia notes)."
)


def original_sentence_count_rows(spec: object, records: list[SourceFileRecord], extraction: ExtractionResult) -> list[dict[str, str]]:
    extracted_counts = extracted_raw_unit_counts(extraction)
    text_unit_counts = Counter(source.canonical_file_id for source in extraction.text_sources)
    if getattr(spec, "kind", "") == "gb":
        source_file_counts = Counter({file_id: 1 for file_id in extracted_counts})
    else:
        source_file_counts = Counter(record.canonical_file_id for record in records)
    anchor_counts = source_anchor_counts(spec, records)
    if getattr(spec, "kind", "") == "gb":
        file_ids = sorted(extracted_counts)
    else:
        file_ids = sorted(set(extracted_counts) | set(anchor_counts) | set(source_file_counts))
    rows: list[dict[str, str]] = []
    for file_id in file_ids:
        method = original_sentence_method(spec, anchor_counts.get(file_id, 0), extracted_counts.get(file_id, 0))
        count = anchor_counts[file_id] if method == "ice_anchor" else extracted_counts.get(file_id, 0)
        rows.append(
            {
                "Corpus": spec.target_name,
                "Channel": spec.channel,
                "FileId": file_id,
                "SentenceCount": str(count),
                "Method": method,
                "SourceAnchorCount": str(anchor_counts.get(file_id, 0)),
                "ExtractedRawUnitCount": str(extracted_counts.get(file_id, 0)),
                "TextUnitCount": str(text_unit_counts.get(file_id, 0)),
                "SourceFileCount": str(source_file_counts.get(file_id, 0)),
            }
        )
    return rows


def original_word_count_rows(spec: object, extraction: ExtractionResult) -> list[dict[str, str]]:
    grouped: dict[str, list[str]] = defaultdict(list)
    text_unit_counts = Counter()
    for source in extraction.text_sources:
        grouped[source.canonical_file_id].extend(source.raw_paragraphs)
        text_unit_counts[source.canonical_file_id] += 1
    rows: list[dict[str, str]] = []
    for file_id in sorted(grouped):
        text = source_markup_to_lexical_text("\n".join(grouped[file_id]))
        rows.append(
            {
                "Corpus": spec.target_name,
                "Channel": spec.channel,
                "FileId": file_id,
                "WordCount": str(count_words(text)),
                "AuxUntranscribedWordCount": "0",
                "Method": "shared_lexical_tokenizer_source_units",
                "TextUnitCount": str(text_unit_counts[file_id]),
            }
        )
    return rows


def cleaned_sentence_count_rows(spec: object, xml_paths: Path | list[Path]) -> list[dict[str, str]]:
    grouped: Counter[str] = Counter()
    text_counts: Counter[str] = Counter()
    for xml_path in _as_path_list(xml_paths):
        tree = parse_xml(xml_path)
        for text_el in tree.findall("./text"):
            text_id = text_el.attrib.get("id", "")
            file_id = file_id_from_text_id_pattern(text_id)
            if not file_id:
                continue
            text_counts[file_id] += 1
            grouped[file_id] += len(text_el.findall(".//s"))
    return [
        {
            "Corpus": spec.target_name,
            "Channel": spec.channel,
            "FileId": file_id,
            "SentenceCount": str(grouped[file_id]),
            "Method": "cleaned_xml_s_element",
            "TextCount": str(text_counts[file_id]),
        }
        for file_id in sorted(grouped)
    ]


def cleaned_word_count_rows(spec: object, xml_paths: Path | list[Path]) -> list[dict[str, str]]:
    main_counts: Counter[str] = Counter()
    aux_counts: Counter[str] = Counter()
    text_counts: Counter[str] = Counter()
    for xml_path in _as_path_list(xml_paths):
        tree = parse_xml(xml_path)
        for text_el in tree.findall("./text"):
            file_id = file_id_from_text_id_pattern(text_el.attrib.get("id", ""))
            if not file_id:
                continue
            main_text, aux_text = cleaned_lexical_texts(text_el)
            main_counts[file_id] += count_words(main_text)
            aux_counts[file_id] += count_words(aux_text)
            text_counts[file_id] += 1
    return [
        {
            "Corpus": spec.target_name,
            "Channel": spec.channel,
            "FileId": file_id,
            "WordCount": str(main_counts[file_id]),
            "AuxUntranscribedWordCount": str(aux_counts[file_id]),
            "Method": "shared_lexical_tokenizer_cleaned_xml",
            "TextCount": str(text_counts[file_id]),
        }
        for file_id in sorted(main_counts)
    ]


def _as_path_list(xml_paths: Path | list[Path]) -> list[Path]:
    return [xml_paths] if isinstance(xml_paths, Path) else list(xml_paths)


TEXT_COUNT_COLUMNS = ["Country", "Channel", "TextCount"]


def text_count_rows_by_country(result_paths_by_target: dict[str, list[Path]]) -> list[dict[str, str]]:
    """Count the <text> elements in the cleaned output XML, aggregated per country
    and split spoken/written. Each <text> element is what a raw-source ICE unit
    anchor becomes -- the original source marks every text-unit boundary with a
    token like <ICE-GB:s1a-001#1:1> (see source_boundaries.ICE_UNIT_ANCHOR_RE), and
    build_text_tree() turns each one into one <text xml:id="..."> element in the
    cleaned XML -- so this is "how many texts", not "how many sentences" or "how
    many output files" (usually, but not necessarily always, the same number).
    result_paths_by_target is the {target_name: [xml_path, ...]} mapping run_pipeline.py
    already builds while writing each corpus's output."""
    counts: Counter[tuple[str, str]] = Counter()
    for target_name, xml_paths in result_paths_by_target.items():
        country = region_from_corpus_name(target_name)
        if target_name.endswith("_spoken"):
            channel = "spoken"
        elif target_name.endswith("_written"):
            channel = "written"
        else:
            channel = "unknown"
        for xml_path in xml_paths:
            tree = parse_xml(xml_path)
            counts[(country, channel)] += len(tree.getroot().findall("./text"))
    return [
        {"Country": country, "Channel": channel, "TextCount": str(count)}
        for (country, channel), count in sorted(counts.items())
    ]


def sentence_comparison_rows(
    original_rows: list[dict[str, str]],
    cleaned_rows: list[dict[str, str]],
) -> list[dict[str, str]]:
    return comparison_rows(
        original_rows,
        cleaned_rows,
        original_column="OriginalSentenceCount",
        cleaned_column="CleanedSentenceCount",
        source_count_column="SentenceCount",
    )


def word_comparison_rows(
    original_rows: list[dict[str, str]],
    cleaned_rows: list[dict[str, str]],
) -> list[dict[str, str]]:
    return comparison_rows(
        original_rows,
        cleaned_rows,
        original_column="OriginalWordCount",
        cleaned_column="CleanedWordCount",
        source_count_column="WordCount",
    )


def comparison_rows(
    original_rows: list[dict[str, str]],
    cleaned_rows: list[dict[str, str]],
    *,
    original_column: str,
    cleaned_column: str,
    source_count_column: str,
) -> list[dict[str, str]]:
    original = {row_key(row): int(row.get(source_count_column, "0") or "0") for row in original_rows}
    cleaned = {row_key(row): int(row.get(source_count_column, "0") or "0") for row in cleaned_rows}
    rows: list[dict[str, str]] = []
    for key in sorted(set(original) | set(cleaned)):
        original_count = original.get(key, 0)
        cleaned_count = cleaned.get(key, 0)
        difference = cleaned_count - original_count
        percent = "" if original_count == 0 else f"{(difference / original_count) * 100:.2f}"
        rows.append(
            {
                "Corpus": key[0],
                "Channel": key[1],
                "FileId": key[2],
                original_column: str(original_count),
                cleaned_column: str(cleaned_count),
                "Difference": str(difference),
                "PercentDifference": percent,
            }
        )
    return rows


def row_key(row: dict[str, str]) -> tuple[str, str, str]:
    return (row["Corpus"], row["Channel"], row["FileId"])


def residual_source_markup_rows(xml_entries: Iterable[tuple[str, Path]]) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for corpus, xml_path in xml_entries:
        tree = parse_xml(xml_path)
        for element in tree.getroot().iter():
            if element.tag == "pending":
                rows.append(residual_row(corpus, element, "element", "", "pending_marker", "".join(element.itertext())))
            for kind, value in element_text_slots(element):
                rows.extend(residual_issues(corpus, element, kind, "", value))
            for attr_name, value in element.attrib.items():
                if attr_name == "id":
                    continue
                rows.extend(residual_issues(corpus, element, "attribute", attr_name, value))
        for sentence in tree.findall(".//s"):
            sentence_text = re.sub(r"\s+", " ", "".join(sentence.itertext())).strip()
            if re.search(r"&\s*$", sentence_text):
                rows.append(residual_row(corpus, sentence, "sentence_text", "", sentence_final_ampersand_issue(sentence), sentence_text))
    rows.sort(key=lambda row: (row["Corpus"], row["FileId"], row["TextId"], row["SentenceId"], row["Issue"]))
    return rows


AMPERSAND_BEFORE_CONTENT_ANNOTATION_RE = re.compile(
    r"&amp;\s*<(?:(?:untranscribed)\b[^>]*\btext=|(?:normative)\b[^>]*\bins=)(?:\"[^\"]+\"|'[^']+')",
    re.IGNORECASE,
)


def sentence_final_ampersand_issue(sentence: etree._Element) -> str:
    serialized = etree.tostring(sentence, encoding="unicode")
    if AMPERSAND_BEFORE_CONTENT_ANNOTATION_RE.search(serialized):
        return "ampersand_before_annotation_node_review"
    return "sentence_final_bare_ampersand"


def residual_issues(
    corpus: str,
    element: etree._Element,
    location_kind: str,
    attr_name: str,
    value: str,
) -> list[dict[str, str]]:
    issues: list[dict[str, str]] = []
    if not value:
        return issues
    if TEXT_GT_LT_RE.search(value):
        issues.append(residual_row(corpus, element, location_kind, attr_name, "text_contains_gt_lt_sequence", value))
    if SOURCE_BOUNDARY_RESIDUE_RE.search(value):
        issues.append(residual_row(corpus, element, location_kind, attr_name, "source_boundary_marker_residue", value))
    if SPEAKER_MARKER_FRAGMENT_RE.search(value):
        issues.append(residual_row(corpus, element, location_kind, attr_name, "speaker_marker_fragment_residue", value))
    if TAG_SHAPED_RESIDUE_RE.search(value):
        issues.append(residual_row(corpus, element, location_kind, attr_name, "tag_shaped_residue", value))
    if location_kind == "attribute" and CLOSING_MARKER_FRAGMENT_RE.search(value):
        issues.append(residual_row(corpus, element, location_kind, attr_name, "closing_marker_fragment_in_attribute", value))
    return issues


def residual_row(
    corpus: str,
    element: etree._Element,
    location_kind: str,
    attr_name: str,
    issue: str,
    value: str,
) -> dict[str, str]:
    location = element_location(element)
    return {
        "Corpus": corpus,
        "FileId": location["file_id"],
        "TextId": location["text_id"],
        "ParagraphId": location["paragraph_id"],
        "SentenceId": location["sentence_id"],
        "LocationKind": location_kind,
        "Element": element.tag,
        "Attribute": attr_name,
        "Issue": issue,
        "ValueSnippet": snippet(value),
    }


def element_text_slots(element: etree._Element) -> list[tuple[str, str]]:
    slots: list[tuple[str, str]] = []
    if element.text:
        slots.append(("text", element.text))
    if element.tail:
        slots.append(("tail", element.tail))
    return slots


def element_location(element: etree._Element) -> dict[str, str]:
    text_id = ""
    paragraph_id = ""
    sentence_id = ""
    current: etree._Element | None = element
    while current is not None:
        if current.tag == "s" and not sentence_id:
            sentence_id = current.attrib.get("id", "")
        if current.tag == "p" and not paragraph_id:
            paragraph_id = current.attrib.get("id", "")
        if current.tag == "text" and not text_id:
            text_id = current.attrib.get("id", "")
        current = current.getparent()
    return {
        "text_id": text_id,
        "paragraph_id": paragraph_id,
        "sentence_id": sentence_id,
        "file_id": file_id_from_text_id_pattern(text_id),
    }


def write_regression_report(path: Path, report: dict[str, object]) -> None:
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")


def plot_count_distributions(
    stats_dir: Path,
    sentence_original_rows: list[dict[str, str]],
    sentence_cleaned_rows: list[dict[str, str]],
    word_original_rows: list[dict[str, str]],
    word_cleaned_rows: list[dict[str, str]],
    color_scheme_path: Path | None = None,
) -> None:
    stats_dir.mkdir(parents=True, exist_ok=True)
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plot_histogram(
        plt,
        [int(row["SentenceCount"]) for row in sentence_original_rows],
        stats_dir / "sentence_counts_original.png",
        "Original Sentence Counts Per Canonical File",
        "Sentences",
    )
    plot_histogram(
        plt,
        [int(row["SentenceCount"]) for row in sentence_cleaned_rows],
        stats_dir / "sentence_counts_cleaned.png",
        "Cleaned Sentence Counts Per Canonical File",
        "Sentences",
    )
    plot_histogram(
        plt,
        [int(row["WordCount"]) for row in word_original_rows],
        stats_dir / "word_counts_original.png",
        "Original Word Counts Per Canonical File",
        "Words",
        reference=2000,
    )
    plot_histogram(
        plt,
        [int(row["WordCount"]) for row in word_cleaned_rows],
        stats_dir / "word_counts_cleaned.png",
        "Cleaned Word Counts Per Canonical File",
        "Words",
        reference=2000,
    )
    plot_scatter(
        plt,
        sentence_comparison_rows(sentence_original_rows, sentence_cleaned_rows),
        stats_dir / "sentence_counts_original_vs_cleaned.png",
        "Original vs Cleaned Sentence Counts",
        "OriginalSentenceCount",
        "CleanedSentenceCount",
        "Sentences",
    )
    plot_scatter(
        plt,
        word_comparison_rows(word_original_rows, word_cleaned_rows),
        stats_dir / "word_counts_original_vs_cleaned.png",
        "Original vs Cleaned Word Counts",
        "OriginalWordCount",
        "CleanedWordCount",
        "Words",
        reference=2000,
    )
    if color_scheme_path is not None and color_scheme_path.exists():
        sentence_comparison = sentence_comparison_rows(sentence_original_rows, sentence_cleaned_rows)
        plot_scatter_by_component(
            plt,
            sentence_comparison,
            stats_dir / "sentence_counts_original_vs_cleaned_by_component.png",
            "Original vs Cleaned Sentence Counts, by Component",
            "OriginalSentenceCount",
            "CleanedSentenceCount",
            "Sentences",
            color_scheme_path,
        )
        plot_scatter_by_component(
            plt,
            sentence_comparison,
            stats_dir / "sentence_counts_original_vs_cleaned_by_component_log.png",
            "Original vs Cleaned Sentence Counts, by Component (log scale)",
            "OriginalSentenceCount",
            "CleanedSentenceCount",
            "Sentences",
            color_scheme_path,
            log_scale=True,
        )
        plot_difference_by_component(
            plt,
            sentence_comparison,
            stats_dir / "sentence_counts_difference_by_component.png",
            "Cleaned − Original Sentence Count Difference, by Component",
            "OriginalSentenceCount",
            "Difference",
            "Sentences",
            color_scheme_path,
        )


def plot_histogram(plt: object, values: list[int], path: Path, title: str, xlabel: str, reference: int | None = None) -> None:
    fig, ax = plt.subplots(figsize=(9, 5))
    ax.hist(values, bins=40, color="#4C78A8", edgecolor="white")
    if reference is not None:
        ax.axvline(reference, color="#D62728", linewidth=1.5, linestyle="--", label=f"{reference} words")
        ax.legend()
    ax.set_title(title)
    ax.set_xlabel(xlabel)
    ax.set_ylabel("File count")
    ax.grid(axis="y", alpha=0.25)
    fig.tight_layout()
    fig.savefig(path, dpi=160)
    plt.close(fig)


def plot_scatter(
    plt: object,
    rows: list[dict[str, str]],
    path: Path,
    title: str,
    x_column: str,
    y_column: str,
    axis_label: str,
    reference: int | None = None,
) -> None:
    x_values = [int(row[x_column]) for row in rows]
    y_values = [int(row[y_column]) for row in rows]
    upper = max(x_values + y_values + ([reference] if reference is not None else [0]) + [1])
    fig, ax = plt.subplots(figsize=(6.5, 6.5))
    ax.scatter(x_values, y_values, s=12, alpha=0.55, color="#4C78A8")
    ax.plot([0, upper], [0, upper], color="#555555", linewidth=1, linestyle="--", label="y = x")
    if reference is not None:
        ax.axvline(reference, color="#D62728", linewidth=1.2, linestyle=":", label=f"{reference} words")
        ax.axhline(reference, color="#D62728", linewidth=1.2, linestyle=":")
    ax.set_title(title)
    ax.set_xlabel(f"Original {axis_label.lower()}")
    ax.set_ylabel(f"Cleaned {axis_label.lower()}")
    ax.set_xlim(left=0)
    ax.set_ylim(bottom=0)
    ax.grid(alpha=0.25)
    ax.legend()
    fig.tight_layout()
    fig.savefig(path, dpi=160)
    plt.close(fig)


CORPUS_REGION_PREFIX = "ice_"
CORPUS_REGION_SUFFIXES = ("_spoken", "_written")


def region_from_corpus_name(corpus_name: str) -> str:
    """Derive the component/region key (e.g. 'ireland') from a CorpusSpec.target_name
    (e.g. 'ice_ireland_spoken'), for grouping/coloring plots by component. This is the
    same key used in corpus_colors.json's `colors` map."""
    name = corpus_name
    if name.startswith(CORPUS_REGION_PREFIX):
        name = name[len(CORPUS_REGION_PREFIX) :]
    for suffix in CORPUS_REGION_SUFFIXES:
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name


def load_color_scheme(color_scheme_path: Path) -> tuple[dict[str, str], list[str], str]:
    """Load a shared color-scheme JSON (see config/corpus_colors.json) and return
    (colors, order, fallback_color). `order` is the fixed legend/plotting order; any key
    present in `colors` but missing from `order` is appended (sorted) so nothing is
    silently dropped."""
    data = json.loads(color_scheme_path.read_text(encoding="utf-8"))
    colors: dict[str, str] = dict(data.get("colors", {}))
    order = [key for key in data.get("order", []) if key in colors]
    order.extend(sorted(set(colors) - set(order)))
    fallback_color = data.get("fallback_color", "#999999")
    return colors, order, fallback_color


def reference_identity_line(upper: float, *, log_scale: bool) -> tuple[list[float], list[float]]:
    """Points to draw for the y=x reference line. Under a linear scale, two endpoints
    are enough -- matplotlib draws a straight segment between them and that segment
    *is* the line. Under a nonlinear (symlog) scale it is not: ax.plot() always
    connects vertices with straight segments in screen space, so a 2-point line only
    lands correctly at its two endpoints and visibly bows away from the true y=x
    curve everywhere in between. Returning many closely-spaced points instead makes
    each short segment's bow negligible, so the rendered line tracks the real
    diagonal."""
    if not log_scale:
        return [0, upper], [0, upper]
    linthresh = 1
    steps = 300
    values = [linthresh * (i / steps) for i in range(steps + 1)]
    ratio = (upper / linthresh) ** (1 / steps) if upper > linthresh else 1
    value = linthresh
    for _ in range(steps):
        value *= ratio
        values.append(value)
    return values, values


def plot_scatter_by_component(
    plt: object,
    rows: list[dict[str, str]],
    path: Path,
    title: str,
    x_column: str,
    y_column: str,
    axis_label: str,
    color_scheme_path: Path,
    reference: int | None = None,
    log_scale: bool = False,
) -> None:
    """Same chart as plot_scatter() (original vs cleaned counts, y=x reference line),
    but each point is colored by its ICE component/region (Ireland, India, etc.),
    using the shared, reusable color scheme in color_scheme_path so the same region
    always gets the same color across plots.

    log_scale=True draws both axes on a symlog scale (linear below 1, log above --
    matplotlib's "symlog" rather than plain "log" because many files have a count of
    exactly 0, which plain log can't place at all). This spreads out the low-count
    files that bunch up near the origin on the linear version, so outliers among
    short files are easier to pick out individually; the y=x reference line is drawn
    with the same identity data on both axes, so it stays a straight diagonal under
    the transform."""
    colors, order, fallback_color = load_color_scheme(color_scheme_path)

    grouped: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in rows:
        grouped[region_from_corpus_name(row["Corpus"])].append(row)

    all_x = [int(row[x_column]) for row in rows]
    all_y = [int(row[y_column]) for row in rows]
    upper = max(all_x + all_y + ([reference] if reference is not None else [0]) + [1])

    fig, ax = plt.subplots(figsize=(7.5, 7))
    plotted_regions = order + sorted(set(grouped) - set(order))
    for region in plotted_regions:
        region_rows = grouped.get(region)
        if not region_rows:
            continue
        xs = [int(row[x_column]) for row in region_rows]
        ys = [int(row[y_column]) for row in region_rows]
        ax.scatter(
            xs,
            ys,
            s=16,
            alpha=0.65,
            color=colors.get(region, fallback_color),
            edgecolor="none",
            label=region,
        )
    ax.plot(*reference_identity_line(upper, log_scale=log_scale), color="#555555", linewidth=1, linestyle="--", label="y = x")
    if reference is not None:
        ax.axvline(reference, color="#D62728", linewidth=1.2, linestyle=":", label=f"{reference} words")
        ax.axhline(reference, color="#D62728", linewidth=1.2, linestyle=":")
    ax.set_title(title)
    axis_suffix = " (symlog scale)" if log_scale else ""
    ax.set_xlabel(f"Original {axis_label.lower()}{axis_suffix}")
    ax.set_ylabel(f"Cleaned {axis_label.lower()}{axis_suffix}")
    if log_scale:
        ax.set_xscale("symlog", linthresh=1)
        ax.set_yscale("symlog", linthresh=1)
        ax.set_xlim(left=0, right=upper * 1.1)
        ax.set_ylim(bottom=0, top=upper * 1.1)
        ax.grid(alpha=0.25, which="both")
    else:
        ax.set_xlim(left=0)
        ax.set_ylim(bottom=0)
        ax.grid(alpha=0.25)
    ax.legend(loc="upper left", bbox_to_anchor=(1.02, 1.0), fontsize=8, title="Component", frameon=False)
    fig.tight_layout()
    fig.savefig(path, dpi=160, bbox_inches="tight")
    plt.close(fig)


def plot_difference_by_component(
    plt: object,
    rows: list[dict[str, str]],
    path: Path,
    title: str,
    x_column: str,
    diff_column: str,
    axis_label: str,
    color_scheme_path: Path,
) -> None:
    """Difference/Bland-Altman-style companion to plot_scatter_by_component(): x-axis
    is the original count, y-axis is the absolute difference (cleaned - original), so
    "stable" reads as points hugging a flat y=0 line rather than a 45-degree diagonal
    -- easier to judge by eye -- and each point is still colored by ICE component so
    outliers are traceable the same way as the original vs cleaned scatter."""
    colors, order, fallback_color = load_color_scheme(color_scheme_path)

    grouped: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in rows:
        grouped[region_from_corpus_name(row["Corpus"])].append(row)

    all_x = [int(row[x_column]) for row in rows]
    all_diff = [int(row[diff_column]) for row in rows]
    x_upper = max(all_x + [1])
    diff_bound = max(abs(min(all_diff, default=0)), abs(max(all_diff, default=0)), 1)

    fig, ax = plt.subplots(figsize=(9, 6))
    plotted_regions = order + sorted(set(grouped) - set(order))
    for region in plotted_regions:
        region_rows = grouped.get(region)
        if not region_rows:
            continue
        xs = [int(row[x_column]) for row in region_rows]
        diffs = [int(row[diff_column]) for row in region_rows]
        ax.scatter(
            xs,
            diffs,
            s=16,
            alpha=0.65,
            color=colors.get(region, fallback_color),
            edgecolor="none",
            label=region,
        )
    ax.axhline(0, color="#555555", linewidth=1, linestyle="--", label="no change")
    ax.set_title(title)
    ax.set_xlabel(f"Original {axis_label.lower()}")
    ax.set_ylabel(f"Difference (cleaned − original {axis_label.lower()})")
    ax.set_xlim(left=0, right=x_upper * 1.02)
    ax.set_ylim(-diff_bound * 1.1, diff_bound * 1.1)
    ax.grid(alpha=0.25)
    ax.legend(loc="upper left", bbox_to_anchor=(1.02, 1.0), fontsize=8, title="Component", frameon=False)
    fig.tight_layout()
    fig.savefig(path, dpi=160, bbox_inches="tight")
    plt.close(fig)


def extracted_raw_unit_counts(extraction: ExtractionResult) -> Counter[str]:
    counts: Counter[str] = Counter()
    for source in extraction.text_sources:
        counts[source.canonical_file_id] += len(source.raw_paragraphs)
    return counts


def source_anchor_counts(spec: object, records: list[SourceFileRecord]) -> Counter[str]:
    counts: Counter[str] = Counter()
    for record in records:
        counts[record.canonical_file_id] += source_boundary_count_by_policy(record.raw_text)
    return counts


def original_sentence_method(spec: object, source_anchor_count: int, extracted_raw_unit_count: int) -> str:
    if getattr(spec, "kind", "") == "gb":
        return "gb_tsv_row"
    if source_anchor_count > 0:
        return "source_boundary_policy"
    return "extractor_segment_fallback"


def source_markup_to_lexical_text(text: str) -> str:
    text = ICE_ANCHOR_RE.sub(" ", text)
    text = SOURCE_TAG_RE.sub(" ", text)
    text = SOURCE_ENTITY_RE.sub(entity_to_text, text)
    return re.sub(r"\s+", " ", text).strip()


def entity_to_text(match: re.Match[str]) -> str:
    token = match.group(0)
    candidate = token if token.endswith(";") else f"{token};"
    decoded = html.unescape(candidate)
    if decoded != candidate:
        return decoded
    return " "


def count_words(text: str) -> int:
    return len(WORD_TOKEN_RE.findall(text))


def cleaned_lexical_texts(text_el: etree._Element) -> tuple[str, str]:
    main_parts: list[str] = []
    aux_parts: list[str] = []
    append_cleaned_lexical_texts(text_el, main_parts, aux_parts)
    return (" ".join(main_parts), " ".join(aux_parts))


# Elements whose text is not corpus text: desc describes omitted material (inside
# gap/figure/table); reg is the normalised alternative in <choice><orig/><reg/></choice>
# (ICE <+>, the compilers' added words, and discontinuous words; ICE <=> is ordinary text), the running text being <orig>;
# <note type="editorial"> is a compilers' comment (ICE <&>). Footnotes (<note>) and
# marginalia (<note place="margin">) are the author's own text and stay in the count.
AUX_TEXT_TAGS = {"desc", "reg"}
AUX_NOTE_TYPES = {"editorial"}


def is_aux_text_element(element: etree._Element) -> bool:
    if element.tag in AUX_TEXT_TAGS:
        return True
    return element.tag == "note" and element.attrib.get("type") in AUX_NOTE_TYPES


def append_cleaned_lexical_texts(element: etree._Element, main_parts: list[str], aux_parts: list[str], in_aux: bool = False) -> None:
    in_aux = in_aux or is_aux_text_element(element)
    target_parts = aux_parts if in_aux else main_parts
    if element.text:
        target_parts.append(element.text)
    for attr_name in MAIN_LEXICAL_ATTRS.get(element.tag, ()):
        value = element.attrib.get(attr_name, "")
        if value:
            main_parts.append(value)
    for attr_name in AUX_UNTRANSCRIBED_ATTRS.get(element.tag, ()):
        value = element.attrib.get(attr_name, "")
        if value:
            aux_parts.append(value)
    for child in element:
        append_cleaned_lexical_texts(child, main_parts, aux_parts, in_aux)
        if child.tail:
            target_parts.append(child.tail)


def file_id_from_text_id_pattern(text_id: str) -> str:
    match = TEXT_FILE_RE.match(text_id)
    return match.group(1) if match else ""


def snippet(value: str, width: int = 160) -> str:
    return re.sub(r"\s+", " ", value).strip()[:width]


def canonical_without_ids(path: Path) -> bytes:
    parser = etree.XMLParser(remove_blank_text=True)
    tree = etree.parse(str(path), parser)
    for element in tree.getroot().iter():
        element.attrib.pop("id", None)
    return etree.tostring(tree.getroot(), method="c14n")


def structure_counts(path: Path) -> tuple[int, int, int]:
    tree = etree.parse(str(path))
    root = tree.getroot()
    return (len(root.findall("./text")), len(root.findall(".//p")), len(root.findall(".//s")))


def tag_inventory(path: Path) -> Counter[str]:
    tree = etree.parse(str(path))
    return Counter(element.tag for element in tree.getroot().iter())
