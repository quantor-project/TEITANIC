from __future__ import annotations

import csv
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Iterable

from lxml import etree

from extractors import extract_ea_master, extract_gb_master, extract_nig_spoken_record, extract_nig_written_record, extract_records
from extractors.gb_splitter import GB_ANCHOR_RE
from extractors.nig import TURN_RE as NIG_TURN_RE
from shared.decoding import read_text_with_fallback
from shared.file_discovery import CHANNEL_FILENAME_PREFIX, discover_source_files, resolve_data_submodule_source_dir
from shared.id_policy import canonical_file_id_from_name
from shared.models import ExtractionResult, SourceFileRecord
from shared.source_boundaries import (
    HASH_BOUNDARY_RE,
    HASH_NUMBERED_ANCHOR_RE,
    ICE_UNIT_ANCHOR_RE,
    source_boundary_count_by_policy,
)
from shared.stats import (
    RESIDUAL_SOURCE_MARKUP_COLUMNS,
    cleaned_lexical_texts,
    count_words,
    region_from_corpus_name,
    residual_source_markup_rows,
    source_markup_to_lexical_text,
)
from shared.xml_io import parse_xml


SOURCE_BOUNDARY_CONSERVATION_COLUMNS = [
    "Corpus",
    "Region",
    "Channel",
    "ExtractorName",
    "CanonicalFileId",
    "SourcePath",
    "RawIceUnitAnchorCount",
    "RawIceUnitAnchorWithSpeakerCount",
    "RawIceUnitAnchorWithoutSpeakerCount",
    "RawHashBoundaryCount",
    "RawHashNumberedAnchorCount",
    "RawGbTsvPayloadRowCount",
    "SourceBoundaryCountByPolicy",
    "CleanedSentenceCount",
    "Difference",
    "DifferencePct",
    "BoundaryConservationStatus",
    "ExceptionStatus",
    "BlockingReason",
    "FixCategory",
    "NeedsManualReview",
    "Notes",
]

SOURCE_BOUNDARY_SUMMARY_COLUMNS = [
    "Corpus",
    "Channel",
    "CanonicalFileCount",
    "SourceBoundaryTotal",
    "CleanedSentenceTotal",
    "DifferenceTotal",
    "AbsoluteDifferenceTotal",
    "PassCount",
    "WarnCount",
    "FailCount",
    "ManualReviewRequiredCount",
    "DocumentedExceptionCount",
    "TopFixCategories",
]

SOURCE_EMENDATION_COLUMNS = [
    "SourcePath",
    "CanonicalFileId",
    "RuleName",
    "RuleCategory",
    "SourceTextCorrectionApplied",
    "StructuralBoundaryProtectionApplied",
    "OutputTransformationApplied",
    "ManualReviewRequired",
    "ReviewerStatus",
    "Confidence",
    "RawSnippet",
    "InterpretedCorrection",
    "OutputImpact",
    "Notes",
]

SENTENCE_ORIGINAL_COLUMNS = [
    "Corpus",
    "Channel",
    "FileId",
    "SentenceCount",
    "Method",
    "SourceBoundaryCountByPolicy",
    "SourceAnchorCount",
    "ExtractedRawUnitCount",
    "TextUnitCount",
    "SourceFileCount",
    "ReleaseStatus",
    "BlockingReason",
]
SENTENCE_CLEANED_COLUMNS = ["Corpus", "Channel", "FileId", "SentenceCount", "Method", "TextCount", "ReleaseStatus", "BlockingReason"]
SENTENCE_COMPARISON_COLUMNS = [
    "Corpus",
    "Channel",
    "FileId",
    "OriginalSentenceCount",
    "CleanedSentenceCount",
    "Difference",
    "PercentDifference",
    "ReleaseStatus",
    "BlockingReason",
]
WORD_ORIGINAL_COLUMNS = ["Corpus", "Channel", "FileId", "WordCount", "AuxUntranscribedWordCount", "Method", "TextUnitCount", "ReleaseStatus", "BlockingReason"]
WORD_CLEANED_COLUMNS = ["Corpus", "Channel", "FileId", "WordCount", "AuxUntranscribedWordCount", "Method", "TextCount", "ReleaseStatus", "BlockingReason"]
WORD_COMPARISON_COLUMNS = [
    "Corpus",
    "Channel",
    "FileId",
    "OriginalWordCount",
    "CleanedWordCount",
    "Difference",
    "PercentDifference",
    "ReleaseStatus",
    "BlockingReason",
]

RELEASE_FILE_STATUS_COLUMNS = [
    "Corpus",
    "Channel",
    "CanonicalFileId",
    "SourceBoundaryCountByPolicy",
    "CleanedSentenceCount",
    "CleanedWordCount",
    "BoundaryConservationStatus",
    "FixCategory",
    "ReleaseStatus",
    "BlockingReason",
]

RELEASE_EXCEPTION_COLUMNS = [
    "Corpus",
    "CanonicalFileId",
    "IssueType",
    "Location",
    "Snippet",
    "Decision",
    "ReviewerStatus",
    "ReleaseAllowed",
    "Notes",
]

SPEAKER_FRAGMENT_RAW_RE = re.compile(r"&lt;\$\s*[A-Za-z][A-Za-z0-9?]*|<\$\s*[A-Za-z][A-Za-z0-9?]*")
SOURCE_BOUNDARY_RAW_RE = re.compile(r"&lt;#|<#|&lt;ICE-|<ICE-", re.IGNORECASE)


def write_boundary_reports(
    project_root: Path,
    output_root: Path,
    specs: Iterable[object],
    source_emendation_rows: list[dict[str, str]],
    result_paths_by_target: dict[str, list[Path]],
) -> dict[str, object]:
    specs = list(specs)
    source_items = build_source_items(project_root, specs)
    cleaned_counts = {spec.target_name: cleaned_counts_by_canonical(result_paths_by_target.get(spec.target_name, [])) for spec in specs}

    normalized_emendations = normalize_emendation_rows(project_root, source_emendation_rows)
    emendation_by_key = source_emendation_categories_by_key(source_items, normalized_emendations)

    conservation_rows = [
        conservation_row(item, cleaned_counts.get(str(item["Corpus"]), {}), emendation_by_key.get((str(item["Corpus"]), str(item["CanonicalFileId"])), set()))
        for item in source_items
    ]
    release_status_by_key = release_status_index(conservation_rows, cleaned_counts)

    write_csv(output_root / "stats" / "source_boundary_conservation_by_file.csv", conservation_rows, SOURCE_BOUNDARY_CONSERVATION_COLUMNS)
    summary_rows = source_boundary_summary_rows(conservation_rows)
    write_csv(output_root / "stats" / "source_boundary_conservation_summary.csv", summary_rows, SOURCE_BOUNDARY_SUMMARY_COLUMNS)

    write_corrected_count_tables(output_root, source_items, cleaned_counts, release_status_by_key)

    release_file_rows = release_file_status_rows(conservation_rows, cleaned_counts)
    write_csv(output_root / "stats" / "release_file_status.csv", release_file_rows, RELEASE_FILE_STATUS_COLUMNS)

    write_csv(output_root / "stats" / "source_emendation_log.csv", normalized_emendations, SOURCE_EMENDATION_COLUMNS)

    all_result_entries = sorted(
        (target, path) for target, paths in result_paths_by_target.items() for path in paths
    )
    residual_rows = residual_source_markup_rows(all_result_entries)
    residue_counts = release_residue_counts([path for _, path in all_result_entries], residual_rows)
    exception_rows = release_exception_rows(conservation_rows, residual_rows, normalized_emendations, residue_counts)
    write_csv(output_root / "stats" / "release_exception_register.csv", exception_rows, RELEASE_EXCEPTION_COLUMNS)

    release_checks = release_check_values(project_root, source_items, conservation_rows, release_file_rows, normalized_emendations, residual_rows, residue_counts, exception_rows)

    return {
        "source_boundary_total": sum(int(row["SourceBoundaryCountByPolicy"]) for row in conservation_rows),
        "cleaned_sentence_total": sum(int(row["CleanedSentenceCount"]) for row in conservation_rows),
        "absolute_difference_total": sum(abs(int(row["Difference"])) for row in conservation_rows),
        "manual_review_file_count": len({(row["Corpus"], row["CanonicalFileId"]) for row in conservation_rows if row["NeedsManualReview"] == "true"}),
        "fix_category_counts": dict(Counter(category for row in conservation_rows for category in row["FixCategory"].split("|") if category and category != "no_change_expected")),
        "source_emendation_log_rows": len(normalized_emendations),
        "release_exception_count": len(exception_rows),
        "release_checks": release_checks,
    }


def build_source_items(project_root: Path, specs: list[object]) -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
    for spec in specs:
        if getattr(spec, "kind", "") == "directory":
            source_dir = resolve_data_submodule_source_dir(project_root, spec.source_country_dir or "")
            records = discover_source_files(
                source_dir, spec.target_name, spec.region, spec.channel, filename_prefix=CHANNEL_FILENAME_PREFIX.get(spec.channel)
            )
            extraction = extract_records(records, spec.extractor_name or "")
            raw_by_file: dict[str, list[str]] = defaultdict(list)
            paths_by_file: dict[str, list[str]] = defaultdict(list)
            source_file_counts = Counter()
            for record in records:
                raw_by_file[record.canonical_file_id].append(record.raw_text)
                paths_by_file[record.canonical_file_id].append(rel_path(project_root, record.source_path))
                source_file_counts[record.canonical_file_id] += 1
            gb_rows_by_file: dict[str, list[str]] = defaultdict(list)
        elif getattr(spec, "kind", "") == "ea":
            source_path = project_root / (spec.source_file or "")
            raw_text, encoding = read_text_with_fallback(source_path)
            source_record = SourceFileRecord(
                corpus_name=spec.target_name,
                region=spec.region,
                channel=spec.channel,
                source_path=str(source_path),
                filename_pattern_type="ea_master_tsv",
                canonical_file_id=canonical_file_id_from_name(source_path.name),
                detected_encoding=encoding,
                decode_strategy=f"fallback_chain->{encoding}",
                raw_text=raw_text,
            )
            extraction = extract_ea_master(source_record, spec.channel)
            raw_by_file = defaultdict(list)
            for source in extraction.text_sources:
                raw_by_file[source.canonical_file_id].append("\n".join(source.raw_paragraphs))
            paths_by_file = defaultdict(list, {file_id: [rel_path(project_root, source_path)] for file_id in raw_by_file})
            source_file_counts = Counter({file_id: 1 for file_id in raw_by_file})
            gb_rows_by_file = defaultdict(list)
        elif getattr(spec, "kind", "") in {"nig_spoken", "nig_written"}:
            channel_dir = "spoken" if spec.kind == "nig_spoken" else "written"
            extension = ".txt" if spec.kind == "nig_spoken" else ".xml"
            extractor_fn = extract_nig_spoken_record if spec.kind == "nig_spoken" else extract_nig_written_record
            source_root = project_root / "DATA" / "ICE-corpus" / "ICE_NIG_Originals" / channel_dir
            records = []
            for path in sorted(source_root.rglob(f"*{extension}")):
                if path.name.startswith("."):
                    continue
                raw_text, encoding = read_text_with_fallback(path)
                records.append(
                    SourceFileRecord(
                        corpus_name=spec.target_name,
                        region=spec.region,
                        channel=spec.channel,
                        source_path=str(path),
                        filename_pattern_type=f"nig_{channel_dir}",
                        canonical_file_id=canonical_file_id_from_name(path.name),
                        detected_encoding=encoding,
                        decode_strategy=f"fallback_chain->{encoding}",
                        raw_text=raw_text,
                    )
                )
            extraction = ExtractionResult(
                text_sources=[unit for record in records for unit in extractor_fn(record)],
                notes_by_source_path={},
            )
            raw_by_file = defaultdict(list)
            paths_by_file = defaultdict(list)
            source_file_counts = Counter()
            for record in records:
                raw_by_file[record.canonical_file_id].append(record.raw_text)
                paths_by_file[record.canonical_file_id].append(rel_path(project_root, record.source_path))
                source_file_counts[record.canonical_file_id] += 1
            gb_rows_by_file = defaultdict(list)
        else:
            source_path = project_root / (spec.source_file or "")
            raw_text, encoding = read_text_with_fallback(source_path)
            source_record = SourceFileRecord(
                corpus_name=spec.target_name,
                region=spec.region,
                channel=spec.channel,
                source_path=str(source_path),
                filename_pattern_type="gb_master_tsv",
                canonical_file_id=canonical_file_id_from_name(source_path.name),
                detected_encoding=encoding,
                decode_strategy=f"fallback_chain->{encoding}",
                raw_text=raw_text,
            )
            extraction = extract_gb_master(source_record, spec.channel)
            gb_rows_by_file = gb_payload_rows_by_canonical(raw_text, spec.channel)
            raw_by_file = defaultdict(list, {file_id: ["\n".join(rows)] for file_id, rows in gb_rows_by_file.items()})
            paths_by_file = defaultdict(list, {file_id: [rel_path(project_root, source_path)] for file_id in gb_rows_by_file})
            source_file_counts = Counter({file_id: 1 for file_id in gb_rows_by_file})

        extracted_counts = Counter()
        text_unit_counts = Counter()
        fallback_files: set[str] = set()
        for source in extraction.text_sources:
            extracted_counts[source.canonical_file_id] += len(source.raw_paragraphs)
            text_unit_counts[source.canonical_file_id] += 1
            if source.part_key == "fallback":
                fallback_files.add(source.canonical_file_id)

        for file_id in sorted(raw_by_file):
            raw_text = "\n".join(raw_by_file[file_id])
            gb_rows = len(gb_rows_by_file.get(file_id, []))
            source_boundary_count = source_boundary_count_by_policy(raw_text, include_gb_rows=gb_rows)
            source_anchor_count = len(ICE_UNIT_ANCHOR_RE.findall(raw_text)) + len(HASH_BOUNDARY_RE.findall(raw_text)) + len(HASH_NUMBERED_ANCHOR_RE.findall(raw_text))
            items.append(
                {
                    "Corpus": spec.target_name,
                    "Region": spec.region,
                    "Channel": spec.channel,
                    "ExtractorName": spec.extractor_name or spec.kind,
                    "CanonicalFileId": file_id,
                    "SourcePath": "|".join(sorted(set(paths_by_file.get(file_id, [])))),
                    "RawText": raw_text,
                    "GbPayloadRowCount": gb_rows,
                    "ExtractedRawUnitCount": extracted_counts[file_id],
                    "TextUnitCount": text_unit_counts[file_id],
                    "SourceFileCount": source_file_counts[file_id],
                    "SourceBoundaryCountByPolicy": source_boundary_count,
                    "SourceAnchorCount": source_anchor_count,
                    "OriginalWordCount": count_words(source_markup_to_lexical_text(original_word_text(raw_text, spec))),
                    "IrelandWrittenFallbackUsed": file_id in fallback_files,
                }
            )
    return items


RAW_SOURCE_COUNT_COLUMNS = ["Country", "Channel", "SourceFileCount", "SubtextCount"]


def raw_source_count_rows_by_country(project_root: Path, specs: list[object]) -> list[dict[str, str]]:
    """Count raw source files and raw text units ("subtexts": one per <ICE-...>
    unit-boundary anchor in the raw source, e.g. <ICE-GB:S1A-001 #1:1:A>, before
    any cleaning) per country/channel, straight from the DATA submodule -- the
    raw-side counterpart to stats.text_count_rows_by_country()'s cleaned
    <text>-element counts. Built on build_source_items(), which extracts every
    corpus kind (including GB, since gb_payload_rows_by_canonical() was fixed to
    parse the current anchor+payload-line GB format) directly from the DATA
    submodule."""
    file_count: Counter[tuple[str, str]] = Counter()
    subtext_count: Counter[tuple[str, str]] = Counter()
    seen_files: set[tuple[str, str, str]] = set()

    for item in build_source_items(project_root, specs):
        corpus, channel = str(item["Corpus"]), str(item["Channel"])
        file_key = (corpus, channel, str(item["CanonicalFileId"]))
        if file_key not in seen_files:
            seen_files.add(file_key)
            file_count[(corpus, channel)] += int(item["SourceFileCount"])
        subtext_count[(corpus, channel)] += int(item["TextUnitCount"])

    rows: list[dict[str, str]] = []
    for key in sorted(set(file_count) | set(subtext_count)):
        corpus, channel = key
        rows.append(
            {
                "Country": region_from_corpus_name(corpus),
                "Channel": channel,
                "SourceFileCount": str(file_count.get(key, 0)),
                "SubtextCount": str(subtext_count.get(key, 0)),
            }
        )
    return rows


def conservation_row(item: dict[str, object], cleaned_counts: dict[str, dict[str, int]], emendation_categories: set[str]) -> dict[str, str]:
    raw_text = str(item["RawText"])
    anchors = list(ICE_UNIT_ANCHOR_RE.finditer(raw_text))
    hash_count = len(HASH_BOUNDARY_RE.findall(raw_text))
    numbered_hash_count = len(HASH_NUMBERED_ANCHOR_RE.findall(raw_text))
    gb_rows = int(item["GbPayloadRowCount"])
    source_count = int(item["SourceBoundaryCountByPolicy"])
    cleaned = cleaned_counts.get(str(item["CanonicalFileId"]), {})
    cleaned_sentences = int(cleaned.get("sentence_count", 0))
    difference = cleaned_sentences - source_count
    fix_category = fix_category_for_item(item, anchors, hash_count, numbered_hash_count, emendation_categories)
    status = boundary_status(source_count, cleaned_sentences, fix_category)
    exception_status = exception_status_for(status, source_count, cleaned_sentences)
    blocking_reason = blocking_reason_for(status, source_count, cleaned_sentences)
    needs_manual_review = "true" if status in {"FAIL", "MANUAL_REVIEW_REQUIRED"} or "manual_review_required" in fix_category else "false"
    return {
        "Corpus": str(item["Corpus"]),
        "Region": str(item["Region"]),
        "Channel": str(item["Channel"]),
        "ExtractorName": str(item["ExtractorName"]),
        "CanonicalFileId": str(item["CanonicalFileId"]),
        "SourcePath": str(item["SourcePath"]),
        "RawIceUnitAnchorCount": str(len(anchors)),
        "RawIceUnitAnchorWithSpeakerCount": str(sum(1 for match in anchors if match.group("speaker"))),
        "RawIceUnitAnchorWithoutSpeakerCount": str(sum(1 for match in anchors if not match.group("speaker"))),
        "RawHashBoundaryCount": str(hash_count),
        "RawHashNumberedAnchorCount": str(numbered_hash_count),
        "RawGbTsvPayloadRowCount": str(gb_rows),
        "SourceBoundaryCountByPolicy": str(source_count),
        "CleanedSentenceCount": str(cleaned_sentences),
        "Difference": str(difference),
        "DifferencePct": pct(difference, source_count),
        "BoundaryConservationStatus": status,
        "ExceptionStatus": exception_status,
        "BlockingReason": blocking_reason,
        "FixCategory": fix_category,
        "NeedsManualReview": needs_manual_review,
        "Notes": conservation_notes(source_count, cleaned_sentences, fix_category, status),
    }


def fix_category_for_item(
    item: dict[str, object],
    anchors: list[re.Match[str]],
    hash_count: int,
    numbered_hash_count: int,
    emendation_categories: set[str],
) -> str:
    categories: list[str] = []
    if hash_count:
        categories.append("hash_boundary_to_sentence")
    if numbered_hash_count:
        categories.append("numbered_hash_anchor_recovered")
    if anchors:
        if str(item["Channel"]) == "written":
            categories.append("written_anchor_to_sentence")
        if str(item["Channel"]) == "spoken" and any(not match.group("speaker") for match in anchors):
            categories.append("optional_speaker_anchor_recovered")
    if item.get("IrelandWrittenFallbackUsed"):
        categories.append("ireland_written_fallback_recovered")
    categories.extend(sorted(emendation_categories))
    if int(item["GbPayloadRowCount"]):
        categories.append("gb_row_audit_preserved")
    if not categories:
        categories.append("no_change_expected")
    return "|".join(dict.fromkeys(categories))


def boundary_status(source_count: int, cleaned_sentences: int, fix_category: str) -> str:
    if source_count > 0 and cleaned_sentences == 0:
        return "FAIL"
    if source_count == cleaned_sentences:
        return "PASS"
    if source_count == 0:
        return "DOCUMENTED_EXCEPTION"
    diff = abs(cleaned_sentences - source_count)
    if "gb_row_audit_preserved" in fix_category and diff <= 2:
        return "DOCUMENTED_EXCEPTION"
    if diff <= max(2, int(source_count * 0.03)):
        return "WARN"
    return "MANUAL_REVIEW_REQUIRED"


def exception_status_for(status: str, source_count: int, cleaned_sentences: int) -> str:
    if status == "PASS":
        return "none"
    if status in {"FAIL", "MANUAL_REVIEW_REQUIRED"}:
        return "release_blocker"
    if status == "WARN":
        return "review_needed"
    if status == "DOCUMENTED_EXCEPTION":
        return "documented_exception"
    return "unknown"


def blocking_reason_for(status: str, source_count: int, cleaned_sentences: int) -> str:
    if source_count > 0 and cleaned_sentences == 0:
        return "source boundaries present but cleaned output has zero sentences"
    if status == "MANUAL_REVIEW_REQUIRED":
        return "boundary count differs from cleaned sentence count beyond release tolerance"
    return ""


def conservation_notes(source_count: int, cleaned_sentences: int, fix_category: str, status: str) -> str:
    if status == "PASS":
        return "Cleaned <s> count aligns with source boundary policy count."
    if status == "DOCUMENTED_EXCEPTION" and source_count == 0:
        return "No policy source-boundary count; retained for complete release accounting."
    if "gb_row_audit_preserved" in fix_category:
        return "GB row/unit differences remain calibration cases unless content loss is shown."
    return "Boundary count differs from cleaned <s>; inspect release exception register and source emendation log."


def source_boundary_summary_rows(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    grouped: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
    for row in rows:
        grouped[(row["Corpus"], row["Channel"])].append(row)
    output: list[dict[str, str]] = []
    for (corpus, channel), group in sorted(grouped.items()):
        statuses = Counter(row["BoundaryConservationStatus"] for row in group)
        fix_categories = Counter(category for row in group for category in row["FixCategory"].split("|") if category)
        source_total = sum(int(row["SourceBoundaryCountByPolicy"]) for row in group)
        cleaned_total = sum(int(row["CleanedSentenceCount"]) for row in group)
        output.append(
            {
                "Corpus": corpus,
                "Channel": channel,
                "CanonicalFileCount": str(len(group)),
                "SourceBoundaryTotal": str(source_total),
                "CleanedSentenceTotal": str(cleaned_total),
                "DifferenceTotal": str(cleaned_total - source_total),
                "AbsoluteDifferenceTotal": str(sum(abs(int(row["Difference"])) for row in group)),
                "PassCount": str(statuses["PASS"]),
                "WarnCount": str(statuses["WARN"]),
                "FailCount": str(statuses["FAIL"]),
                "ManualReviewRequiredCount": str(statuses["MANUAL_REVIEW_REQUIRED"]),
                "DocumentedExceptionCount": str(statuses["DOCUMENTED_EXCEPTION"]),
                "TopFixCategories": "|".join(f"{name}:{count}" for name, count in fix_categories.most_common(10)),
            }
        )
    return output


def write_corrected_count_tables(
    output_root: Path,
    source_items: list[dict[str, object]],
    cleaned_counts: dict[str, dict[str, dict[str, int]]],
    release_status_by_key: dict[tuple[str, str], dict[str, str]],
) -> None:
    sentence_original_rows: list[dict[str, str]] = []
    sentence_cleaned_rows: list[dict[str, str]] = []
    sentence_comparison_rows: list[dict[str, str]] = []
    word_original_rows: list[dict[str, str]] = []
    word_cleaned_rows: list[dict[str, str]] = []
    word_comparison_rows: list[dict[str, str]] = []
    for item in source_items:
        corpus = str(item["Corpus"])
        file_id = str(item["CanonicalFileId"])
        key = (corpus, file_id)
        release = release_status_by_key.get(key, {"ReleaseStatus": "unknown", "BlockingReason": ""})
        cleaned = cleaned_counts.get(corpus, {}).get(file_id, {})
        original_sentence_count = int(item["SourceBoundaryCountByPolicy"])
        cleaned_sentence_count = int(cleaned.get("sentence_count", 0))
        original_word_count = int(item["OriginalWordCount"])
        cleaned_word_count = int(cleaned.get("word_count", 0))
        sentence_original_rows.append(
            {
                "Corpus": corpus,
                "Channel": str(item["Channel"]),
                "FileId": file_id,
                "SentenceCount": str(original_sentence_count),
                "Method": "source_boundary_policy",
                "SourceBoundaryCountByPolicy": str(original_sentence_count),
                "SourceAnchorCount": str(item["SourceAnchorCount"]),
                "ExtractedRawUnitCount": str(item["ExtractedRawUnitCount"]),
                "TextUnitCount": str(item["TextUnitCount"]),
                "SourceFileCount": str(item["SourceFileCount"]),
                **release,
            }
        )
        sentence_cleaned_rows.append(
            {
                "Corpus": corpus,
                "Channel": str(item["Channel"]),
                "FileId": file_id,
                "SentenceCount": str(cleaned_sentence_count),
                "Method": "generated_xml_s_elements",
                "TextCount": str(cleaned.get("text_count", 0)),
                **release,
            }
        )
        sentence_comparison_rows.append(
            {
                "Corpus": corpus,
                "Channel": str(item["Channel"]),
                "FileId": file_id,
                "OriginalSentenceCount": str(original_sentence_count),
                "CleanedSentenceCount": str(cleaned_sentence_count),
                "Difference": str(cleaned_sentence_count - original_sentence_count),
                "PercentDifference": pct(cleaned_sentence_count - original_sentence_count, original_sentence_count),
                **release,
            }
        )
        word_original_rows.append(
            {
                "Corpus": corpus,
                "Channel": str(item["Channel"]),
                "FileId": file_id,
                "WordCount": str(original_word_count),
                "AuxUntranscribedWordCount": "0",
                "Method": "shared_lexical_tokenizer_raw_source",
                "TextUnitCount": str(item["TextUnitCount"]),
                **release,
            }
        )
        word_cleaned_rows.append(
            {
                "Corpus": corpus,
                "Channel": str(item["Channel"]),
                "FileId": file_id,
                "WordCount": str(cleaned_word_count),
                "AuxUntranscribedWordCount": "0",
                "Method": "shared_lexical_tokenizer_cleaned_xml",
                "TextCount": str(cleaned.get("text_count", 0)),
                **release,
            }
        )
        word_comparison_rows.append(
            {
                "Corpus": corpus,
                "Channel": str(item["Channel"]),
                "FileId": file_id,
                "OriginalWordCount": str(original_word_count),
                "CleanedWordCount": str(cleaned_word_count),
                "Difference": str(cleaned_word_count - original_word_count),
                "PercentDifference": pct(cleaned_word_count - original_word_count, original_word_count),
                **release,
            }
        )
    write_csv(output_root / "stats" / "sentence_counts_original.csv", sentence_original_rows, SENTENCE_ORIGINAL_COLUMNS)
    write_csv(output_root / "stats" / "sentence_counts_cleaned.csv", sentence_cleaned_rows, SENTENCE_CLEANED_COLUMNS)
    write_csv(output_root / "stats" / "sentence_counts_comparison.csv", sentence_comparison_rows, SENTENCE_COMPARISON_COLUMNS)
    write_csv(output_root / "stats" / "word_counts_original.csv", word_original_rows, WORD_ORIGINAL_COLUMNS)
    write_csv(output_root / "stats" / "word_counts_cleaned.csv", word_cleaned_rows, WORD_CLEANED_COLUMNS)
    write_csv(output_root / "stats" / "word_counts_comparison.csv", word_comparison_rows, WORD_COMPARISON_COLUMNS)


def release_status_index(
    conservation_rows: list[dict[str, str]],
    cleaned_counts: dict[str, dict[str, dict[str, int]]],
) -> dict[tuple[str, str], dict[str, str]]:
    output: dict[tuple[str, str], dict[str, str]] = {}
    for row in conservation_rows:
        key = (row["Corpus"], row["CanonicalFileId"])
        status = "release_blocker" if row["ExceptionStatus"] == "release_blocker" else "ok"
        reason = row["BlockingReason"]
        output[key] = {"ReleaseStatus": status, "BlockingReason": reason}
    return output


def release_file_status_rows(conservation_rows: list[dict[str, str]], cleaned_counts: dict[str, dict[str, dict[str, int]]]) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for row in conservation_rows:
        cleaned = cleaned_counts.get(row["Corpus"], {}).get(row["CanonicalFileId"], {})
        release_status = "release_blocker" if row["ExceptionStatus"] == "release_blocker" else "ok"
        rows.append(
            {
                "Corpus": row["Corpus"],
                "Channel": row["Channel"],
                "CanonicalFileId": row["CanonicalFileId"],
                "SourceBoundaryCountByPolicy": row["SourceBoundaryCountByPolicy"],
                "CleanedSentenceCount": row["CleanedSentenceCount"],
                "CleanedWordCount": str(cleaned.get("word_count", 0)),
                "BoundaryConservationStatus": row["BoundaryConservationStatus"],
                "FixCategory": row["FixCategory"],
                "ReleaseStatus": release_status,
                "BlockingReason": row["BlockingReason"],
            }
        )
    return rows


def cleaned_counts_by_canonical(xml_paths: Path | list[Path]) -> dict[str, dict[str, int]]:
    grouped: dict[str, dict[str, int]] = defaultdict(lambda: {"text_count": 0, "paragraph_count": 0, "sentence_count": 0, "word_count": 0})
    for xml_path in _as_path_list(xml_paths):
        if not xml_path.exists():
            continue
        tree = parse_xml(xml_path)
        for text_el in tree.findall("./text"):
            file_id = file_id_from_text_id(text_el.attrib.get("id", ""))
            if not file_id:
                continue
            main_text, _aux_text = cleaned_lexical_texts(text_el)
            grouped[file_id]["text_count"] += 1
            grouped[file_id]["paragraph_count"] += len(text_el.findall(".//p"))
            grouped[file_id]["sentence_count"] += len(text_el.findall(".//s"))
            grouped[file_id]["word_count"] += count_words(main_text)
    return dict(grouped)


def _as_path_list(xml_paths: Path | list[Path]) -> list[Path]:
    return [xml_paths] if isinstance(xml_paths, Path) else list(xml_paths)


def original_word_text(raw_text: str, spec: object) -> str:
    """Text used for OriginalWordCount.

    ICE-Nigeria spoken files prefix every turn line with a speaker label
    ("Transcription 1   ..."), which is metadata, not transcribed speech; the
    extractor (extractors/nig.py) drops it, so the original count must too.
    """
    if getattr(spec, "kind", "") != "nig_spoken":
        return raw_text
    lines = []
    for line in raw_text.splitlines():
        match = NIG_TURN_RE.match(line.strip())
        lines.append(match.group(1) if match else line)
    return "\n".join(lines)


def gb_payload_rows_by_canonical(raw_text: str, channel: str) -> dict[str, list[str]]:
    """Raw payload lines per canonical GB file id. Mirrors extractors/gb_splitter.py's
    extract_gb_master() parsing of the current DATA/ICE-corpus/ICE_GB_Originals master
    files: an anchor line like "<ICE-GB:S1A-001 #1:1:A>" immediately followed by its
    payload line (GB_ANCHOR_RE), grouped here purely by canonical file id (ignoring
    the part/subtext key, unlike extract_gb_master, since callers reconstruct one
    combined raw text per canonical file for boundary counting).

    This used to split each line on tabs, expecting an older tab-separated GB source
    format the DATA submodule no longer has -- every line failed that parse, so this
    silently returned {} for every GB file, and GB was missing from every report
    build_source_items() feeds (sentence_counts_original.csv,
    source_boundary_conservation_by_file.csv, release_file_status.csv, ...)."""
    grouped: dict[str, list[str]] = defaultdict(list)
    lines = raw_text.splitlines()
    index = 0
    while index < len(lines):
        match = GB_ANCHOR_RE.match(lines[index])
        if match is None:
            index += 1
            continue
        canonical_file_id = match.group(1).lower().replace("-", "")
        payload = lines[index + 1] if index + 1 < len(lines) else ""
        index += 2
        if canonical_file_id[:1] != channel[:1].lower():
            continue
        if payload.strip():
            grouped[canonical_file_id].append(payload)
    return grouped


def normalize_emendation_rows(project_root: Path, rows: list[dict[str, str]]) -> list[dict[str, str]]:
    output = []
    for row in rows:
        normalized = {column: row.get(column, "") for column in SOURCE_EMENDATION_COLUMNS}
        normalized["SourcePath"] = rel_path(project_root, normalized["SourcePath"])
        normalized["RuleCategory"] = normalized["RuleCategory"] or category_from_rule(normalized["RuleName"])
        normalized["SourceTextCorrectionApplied"] = normalized["SourceTextCorrectionApplied"] or boolstr(row.get("CorrectionApplied", "") == "true")
        normalized["StructuralBoundaryProtectionApplied"] = normalized["StructuralBoundaryProtectionApplied"] or boolstr(normalized["RuleName"].startswith("boundary_interaction:forced_"))
        normalized["OutputTransformationApplied"] = normalized["OutputTransformationApplied"] or boolstr(normalized["SourceTextCorrectionApplied"] == "true" or normalized["StructuralBoundaryProtectionApplied"] == "true")
        normalized["ManualReviewRequired"] = normalized["ManualReviewRequired"] or boolstr(normalized["ReviewerStatus"] == "manual_review_required")
        output.append(normalized)
    return sorted(output, key=lambda row: (row["SourcePath"], row["CanonicalFileId"], row["RuleName"], row["RawSnippet"]))


def category_from_rule(rule_name: str) -> str:
    if rule_name.startswith("boundary_interaction:"):
        return "boundary_annotation_interaction"
    if "editorialcomment" in rule_name:
        return "malformed_editorial_comment"
    if rule_name.startswith("residual_cleanup:"):
        return "residual_marker_cleanup"
    if rule_name.startswith("manual_review:"):
        return "manual_review_required"
    return "inherited_source_correction"


def source_emendation_categories_by_key(source_items: list[dict[str, object]], rows: list[dict[str, str]]) -> dict[tuple[str, str], set[str]]:
    path_index: dict[tuple[str, str], set[tuple[str, str]]] = defaultdict(set)
    for item in source_items:
        key = (str(item["Corpus"]), str(item["CanonicalFileId"]))
        for source_path in str(item["SourcePath"]).split("|"):
            if source_path:
                path_index[(source_path, str(item["CanonicalFileId"]))].add(key)
    categories: dict[tuple[str, str], set[str]] = defaultdict(set)
    for row in rows:
        for key in path_index.get((row.get("SourcePath", ""), row.get("CanonicalFileId", "")), set()):
            rule_category = row.get("RuleCategory", "")
            if row.get("ManualReviewRequired") == "true":
                categories[key].add("manual_review_required")
            if rule_category == "boundary_annotation_interaction":
                categories[key].add("boundary_annotation_interaction")
            elif rule_category == "malformed_editorial_comment":
                categories[key].add("malformed_editorial_comment")
            elif rule_category == "residual_marker_cleanup":
                categories[key].add("residual_marker_cleanup")
            elif rule_category == "inherited_source_correction":
                categories[key].add("inherited_source_correction")
            elif rule_category:
                categories[key].add(rule_category)
    return categories


def release_residue_counts(xml_paths: list[Path], residual_rows: list[dict[str, str]]) -> dict[str, int]:
    counts = Counter()
    for xml_path in xml_paths:
        raw_xml = xml_path.read_text(encoding="utf-8")
        counts["speaker_marker_fragment_residue_count"] += len(SPEAKER_FRAGMENT_RAW_RE.findall(raw_xml))
        counts["source_boundary_marker_residue_count"] += len(SOURCE_BOUNDARY_RAW_RE.findall(raw_xml))
        tree = parse_xml(xml_path)
        counts["pending_marker_count"] += len(tree.findall(".//pending"))
        for element in tree.getroot().iter():
            for value in [element.text or "", element.tail or "", *element.attrib.values()]:
                counts["speaker_marker_fragment_residue_count"] += len(re.findall(r"<\$\s*[A-Za-z][A-Za-z0-9?]*", value))
                counts["source_boundary_marker_residue_count"] += len(re.findall(r"<#|<ICE-", value, flags=re.IGNORECASE))
    counts["unresolved_residual_markup_count"] = len(residual_rows)
    return dict(counts)


def release_exception_rows(
    conservation_rows: list[dict[str, str]],
    residual_rows: list[dict[str, str]],
    emendation_rows: list[dict[str, str]],
    residue_counts: dict[str, int],
) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for row in conservation_rows:
        if row["ExceptionStatus"] == "release_blocker":
            rows.append(
                {
                    "Corpus": row["Corpus"],
                    "CanonicalFileId": row["CanonicalFileId"],
                    "IssueType": row["BoundaryConservationStatus"],
                    "Location": row["SourcePath"],
                    "Snippet": "",
                    "Decision": "release_blocker",
                    "ReviewerStatus": "unapproved",
                    "ReleaseAllowed": "false",
                    "Notes": row["BlockingReason"],
                }
            )
    for row in residual_rows:
        rows.append(
            {
                "Corpus": row.get("Corpus", ""),
                "CanonicalFileId": row.get("FileId", ""),
                "IssueType": row.get("Issue", ""),
                "Location": "|".join(value for value in [row.get("TextId", ""), row.get("ParagraphId", ""), row.get("SentenceId", "")] if value),
                "Snippet": row.get("ValueSnippet", ""),
                "Decision": "release_blocker",
                "ReviewerStatus": "unapproved",
                "ReleaseAllowed": "false",
                "Notes": "Residual markup requires reviewer approval or correction before final release.",
            }
        )
    for row in emendation_rows:
        if row.get("ManualReviewRequired") == "true":
            rows.append(
                {
                    "Corpus": corpus_from_source_path(row.get("SourcePath", "")),
                    "CanonicalFileId": row.get("CanonicalFileId", ""),
                    "IssueType": row.get("RuleName", ""),
                    "Location": row.get("SourcePath", ""),
                    "Snippet": row.get("RawSnippet", ""),
                    "Decision": "release_blocker",
                    "ReviewerStatus": row.get("ReviewerStatus", "manual_review_required"),
                    "ReleaseAllowed": "false",
                    "Notes": row.get("Notes", ""),
                }
            )
    for issue_type, count in residue_counts.items():
        if issue_type == "unresolved_residual_markup_count" or count == 0:
            continue
        rows.append(
            {
                "Corpus": "",
                "CanonicalFileId": "",
                "IssueType": issue_type,
                "Location": "output/result",
                "Snippet": str(count),
                "Decision": "release_blocker",
                "ReviewerStatus": "unapproved",
                "ReleaseAllowed": "false",
                "Notes": "Release residue count must be zero.",
            }
        )
    return rows


def release_check_values(
    project_root: Path,
    source_items: list[dict[str, object]],
    conservation_rows: list[dict[str, str]],
    release_file_rows: list[dict[str, str]],
    emendation_rows: list[dict[str, str]],
    residual_rows: list[dict[str, str]],
    residue_counts: dict[str, int],
    exception_rows: list[dict[str, str]],
) -> dict[str, object]:
    status_counts = Counter(row["BoundaryConservationStatus"] for row in conservation_rows)
    original_total = sum(int(item["SourceBoundaryCountByPolicy"]) for item in source_items)
    boundary_total = sum(int(row["SourceBoundaryCountByPolicy"]) for row in conservation_rows)
    all_4500 = len(source_items) == 4500 and len(conservation_rows) == 4500 and len(release_file_rows) == 4500
    unresolved_manual_review_count = len({(row["SourcePath"], row["CanonicalFileId"], row["RuleName"]) for row in emendation_rows if row.get("ManualReviewRequired") == "true"})
    zero_output_count = sum(1 for row in conservation_rows if int(row["SourceBoundaryCountByPolicy"]) > 0 and int(row["CleanedSentenceCount"]) == 0)
    blocker_count = len([row for row in exception_rows if row["ReleaseAllowed"] != "true"])
    path_portability_passed = not any(str(project_root) in "|".join(row.values()) for row in conservation_rows + emendation_rows + release_file_rows)
    release_ready = (
        blocker_count == 0
        and residue_counts.get("speaker_marker_fragment_residue_count", 0) == 0
        and residue_counts.get("pending_marker_count", 0) == 0
        and residue_counts.get("unresolved_residual_markup_count", 0) == 0
        and zero_output_count == 0
        and all_4500
        and original_total == boundary_total
    )
    return {
        "release_ready": release_ready,
        "release_blocker_count": blocker_count,
        "unresolved_manual_review_count": unresolved_manual_review_count,
        "unresolved_residual_markup_count": residue_counts.get("unresolved_residual_markup_count", len(residual_rows)),
        "pending_marker_count": residue_counts.get("pending_marker_count", 0),
        "speaker_marker_fragment_residue_count": residue_counts.get("speaker_marker_fragment_residue_count", 0),
        "source_boundary_marker_residue_count": residue_counts.get("source_boundary_marker_residue_count", 0),
        "zero_output_with_source_boundary_count": zero_output_count,
        "canonical_files_represented_in_stats": len(source_items),
        "sentence_counts_original_matches_boundary_policy": original_total == boundary_total,
        "sentence_counts_original_total": original_total,
        "source_boundary_policy_total": boundary_total,
        "all_stats_have_4500_rows": all_4500,
        "path_portability_passed": path_portability_passed,
        "source_boundary_conservation_pass_count": status_counts["PASS"],
        "source_boundary_conservation_warn_count": status_counts["WARN"],
        "source_boundary_conservation_fail_count": status_counts["FAIL"],
        "source_boundary_conservation_manual_review_count": status_counts["MANUAL_REVIEW_REQUIRED"],
        "source_boundary_conservation_documented_exception_count": status_counts["DOCUMENTED_EXCEPTION"],
        "source_emendation_log_schema_version": "release_provenance_1",
        "source_emendation_log_rows": len(emendation_rows),
        "release_exception_count": len(exception_rows),
    }


def file_id_from_text_id(text_id: str) -> str:
    # Optional trailing k/t: ICE_EA keeps the Kenya/Tanzania letter in its file ids.
    # Second branch: ICE_NIG ids are category + number (+ suffix), e.g. bdis01, adm29png.
    match = re.match(r"^ice_[a-z]+_([sw]\d[a-z]\d{3}[kt]?|[a-z]+\d+[a-z]*)_t\d+$", text_id)
    return match.group(1) if match else ""


def pct(numerator: int, denominator: int) -> str:
    if denominator == 0:
        return ""
    return f"{(numerator / denominator) * 100:.2f}"


def rel_path(project_root: Path, path_value: str | Path) -> str:
    if not path_value:
        return ""
    path = Path(path_value)
    try:
        return path.resolve().relative_to(project_root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def corpus_from_source_path(path: str) -> str:
    lower = path.lower()
    if "ice_ireland" in lower:
        return "ice_ireland"
    if "ice_jamaica" in lower:
        return "ice_jamaica"
    if "ice_canada" in lower:
        return "ice_canada"
    if "ice_singapore" in lower:
        return "ice_singapore"
    return ""


def boolstr(value: bool) -> str:
    return "true" if value else "false"


def load_csv_rows(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, rows: list[dict[str, str]], fieldnames: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
