from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import shutil
import sys
from collections import Counter, OrderedDict, defaultdict
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True

from lxml import etree

if __package__ is None or __package__ == "":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from extractors import extract_ea_master, extract_gb_master, extract_nig_spoken_record, extract_nig_written_record, extract_records
from extractors.common import note_for_units
from families.entities import apply_entity_mode_b
from rules.load_rule_schema import RuleSchema
from shared.audit import (
    double_escaped_leftover_rows,
    literal_ampersand_rows,
    partial_residue_detailed_rows,
    suspicious_apostrophe_detailed_rows,
    true_unresolved_semicolon_detailed_rows,
)
from shared.decoding import read_text_with_fallback
from shared.file_discovery import CHANNEL_FILENAME_PREFIX, discover_source_files, resolve_data_submodule_source_dir
from shared.id_policy import canonical_file_id_from_name, filename_pattern_type
from shared.inspection import collect_label_hits_from_text, collect_label_hits_from_xml, normalize_label_key, xml_text_map
from shared.models import ExtractionResult, LabelHit, SourceFileRecord
from shared.sentence_writer import build_text_tree, resolve_wordless_sentences, write_xml
from shared.stats import (
    CLEANED_WORD_ATTRIBUTE_RULE,
    RESIDUAL_SOURCE_MARKUP_COLUMNS,
    SENTENCE_CLEANED_COLUMNS,
    SENTENCE_COMPARISON_COLUMNS,
    SENTENCE_ORIGINAL_COLUMNS,
    TEXT_COUNT_COLUMNS,
    TOKENIZATION_RULE,
    WORD_CLEANED_COLUMNS,
    WORD_COMPARISON_COLUMNS,
    WORD_ORIGINAL_COLUMNS,
    cleaned_sentence_count_rows,
    cleaned_word_count_rows,
    original_sentence_count_rows,
    original_word_count_rows,
    plot_count_distributions,
    residual_source_markup_rows,
    sentence_comparison_rows,
    text_count_rows_by_country,
    word_comparison_rows,
)
from shared.source_corrections import SourceCorrectionTracker, apply_exact_file_corrections, apply_file_corrections
from shared.source_boundary_stats import RAW_SOURCE_COUNT_COLUMNS, load_csv_rows, raw_source_count_rows_by_country, write_boundary_reports
from shared.validation import KNOWN_OUTPUT_TAGS, validate_xml_file, write_validation_report
from shared.xml_build import build_corpus
from shared.xml_io import parse_xml


OUTPUT_MANIFEST_COLUMNS = [
    "Corpus",
    "Channel",
    "OutputFile",
    "SourceFileCount",
    "TextCount",
    "ParagraphCount",
    "SentenceCount",
    "ValidationStatus",
]
ENTITY_CORRECTION_COLUMNS = [
    "Corpus",
    "CanonicalFileId",
    "SourcePath",
    "SentenceId",
    "RawToken",
    "RawContext",
    "CorrectedText",
    "RuleName",
    "RuleScope",
    "Confidence",
    "ReviewerStatus",
    "OutputImpact",
    "Notes",
]
FINAL_HUMAN_DECISION_COLUMNS = [
    "Corpus",
    "CanonicalFileId",
    "SourcePath",
    "SentenceId",
    "IssueType",
    "RawSnippet",
    "OutputSnippet",
    "DecisionRequired",
    "Notes",
]
BEFORE_AFTER_COLUMNS = [
    "Corpus",
    "Channel",
    "RawLabelCount",
    "CleanedFinalTagCount",
    "RawPlainTextApproxChars",
    "CleanedPlainTextChars",
    "TextCount",
    "ParagraphCount",
    "SentenceCount",
    "Notes",
]
LABEL_FREQUENCY_COLUMNS = ["Label", "RawFrequency", "CleanedFrequency", "SourceCorpora", "NormalizedKey", "Status"]
FINAL_TAG_INVENTORY_COLUMNS = ["TagName", "Frequency", "SourceCorpora", "VocabularyClass", "ExpectedToRemainInFinalOutput"]
TAGS_WITH_CLEANED_COLUMNS = [
    "Decision",
    "Label",
    "Frequency",
    "CleanedFrequency",
    "SourceCorpora",
    "NormalizedKey",
    "VariantCount",
    "Variants",
    "FirstContext",
    "SampleContexts",
]
PROTECTED_DIRS = ["DATA"]
STRUCTURAL_TAGS = {"TEI", "teiHeader", "body", "text", "div", "head", "p", "s"}
REVIEW_MARKER_TAGS = {"anomaly", "pending", "repair", "speaker_marker", "structural"}
TEXT_ATTR_TAGS = {"metadata", "pause", "vocal"}


@dataclass(frozen=True)
class CorpusSpec:
    target_name: str
    region: str
    channel: str
    source_country_dir: str | None = None
    source_subdir: str | None = None
    extractor_name: str | None = None
    source_file: str | None = None
    kind: str = "directory"


CORPUS_SPECS = [
    CorpusSpec("ice_canada_spoken", "canada", "spoken", "ICE_Canada", "Spoken", "shared_spoken"),
    CorpusSpec("ice_canada_written", "canada", "written", "ICE_Canada", "Written", "shared_written"),
    # ICE_EA_Originals/iceea_raw.txt is a single master file mixing Kenya/Tanzania and
    # spoken/written together, row-by-row (see extractors/ea.py). Split by channel only;
    # Kenya and Tanzania stay mixed, as in the source.
    CorpusSpec("ice_ea_spoken", "ea", "spoken", source_file="DATA/ICE-corpus/ICE_EA_Originals/iceea_raw.txt", kind="ea"),
    CorpusSpec("ice_ea_written", "ea", "written", source_file="DATA/ICE-corpus/ICE_EA_Originals/iceea_raw.txt", kind="ea"),
    CorpusSpec("ice_gb_spoken", "gb", "spoken", source_file="DATA/ICE-corpus/ICE_GB_Originals/icegb_spoken.txt", kind="gb"),
    CorpusSpec("ice_gb_written", "gb", "written", source_file="DATA/ICE-corpus/ICE_GB_Originals/icegb_written.txt", kind="gb"),
    # ICE_NIG_Originals/{spoken,written}/<genre>/<file>.{txt,xml}: pre-split into
    # genre subfolders under each channel, with non-ICE-standard filenames (e.g.
    # "bdis_18.txt", "Pr_44.xml") -- doesn't fit discover_source_files()'s flat,
    # S/W-prefix-filtered directory shape, so each gets its own custom directory walk
    # (see run_one_corpus()) and its own extractor (extractors/nig.py).
    CorpusSpec("ice_nigeria_spoken", "nigeria", "spoken", kind="nig_spoken"),
    CorpusSpec("ice_nigeria_written", "nigeria", "written", kind="nig_written"),
    CorpusSpec("ice_hk_spoken", "hk", "spoken", "ICE_HK", "Spoken", "shared_spoken"),
    CorpusSpec("ice_hk_written", "hk", "written", "ICE_HK", "Written", "shared_written"),
    CorpusSpec("ice_india_spoken", "india", "spoken", "ICE_India", "Spoken", "shared_spoken"),
    CorpusSpec("ice_india_written", "india", "written", "ICE_India", "Written", "shared_written"),
    CorpusSpec("ice_ireland_spoken", "ireland", "spoken", "ICE_Ireland", "Spoken", "ireland_spoken"),
    CorpusSpec("ice_ireland_written", "ireland", "written", "ICE_Ireland", "Written", "ireland_written"),
    CorpusSpec("ice_jamaica_spoken", "jamaica", "spoken", "ICE_Jamaica", "Spoken", "jamaica_spoken"),
    CorpusSpec("ice_jamaica_written", "jamaica", "written", "ICE_Jamaica", "Written", "jamaica_written"),
    CorpusSpec("ice_nz_spoken", "nz", "spoken", "ICE_NZ", "Spoken", "shared_spoken"),
    CorpusSpec("ice_nz_written", "nz", "written", "ICE_NZ", "Written", "shared_written"),
    CorpusSpec("ice_philippines_spoken", "philippines", "spoken", "ICE_Philippines", "Spoken", "shared_spoken"),
    CorpusSpec("ice_philippines_written", "philippines", "written", "ICE_Philippines", "Written", "shared_written"),
    CorpusSpec("ice_singapore_spoken", "singapore", "spoken", "ICE_Singapore", "Spoken", "shared_spoken"),
    CorpusSpec("ice_singapore_written", "singapore", "written", "ICE_Singapore", "Written", "shared_written"),
]


def main() -> None:
    # Large enough for any field, and still fits a C long on Windows (sys.maxsize does not).
    csv.field_size_limit(2**31 - 1)
    parser = argparse.ArgumentParser(description="Convert the original ICE corpus files into TEI XML.")
    parser.add_argument("--targets", nargs="*", help="Optional subset of target corpus-channel names.")
    args = parser.parse_args()

    script_path = Path(__file__).resolve()
    project_root = script_path.parents[1]
    config_dir = project_root / "config"
    output_root = project_root / "output"
    prepare_output_dirs(output_root)

    protected_before = protected_manifests(project_root)
    schema = RuleSchema(config_dir / "ice_tags_rule_schema.csv", config_dir / "tags.csv")
    allowed_vocab = read_allowed_vocabulary(config_dir / "allowed_output_vocabulary.csv")

    target_filter = set(args.targets or [])
    specs = [spec for spec in CORPUS_SPECS if not target_filter or spec.target_name in target_filter]
    if target_filter and len(specs) != len(target_filter):
        missing = sorted(target_filter - {spec.target_name for spec in specs})
        raise SystemExit(f"Unknown targets: {missing}")

    manifest_rows: list[dict[str, str]] = []
    before_after_rows: list[dict[str, str]] = []
    all_raw_hits: list[LabelHit] = []
    all_cleaned_hits: list[LabelHit] = []
    cleaned_counts_by_corpus: dict[str, Counter[str]] = {}
    sentence_original_rows: list[dict[str, str]] = []
    sentence_cleaned_rows: list[dict[str, str]] = []
    word_original_rows: list[dict[str, str]] = []
    word_cleaned_rows: list[dict[str, str]] = []
    source_emendation_rows: list[dict[str, str]] = []
    result_paths_by_target: dict[str, list[Path]] = {}

    for spec in specs:
        result = run_one_corpus(project_root=project_root, output_root=output_root, spec=spec, schema=schema)
        manifest_rows.append(result["manifest_row"])
        before_after_rows.append(result["before_after_row"])
        all_raw_hits.extend(result["raw_hits"])
        all_cleaned_hits.extend(result["cleaned_hits"])
        cleaned_counts_by_corpus[spec.target_name] = result["cleaned_counts"]
        sentence_original_rows.extend(result["sentence_original_rows"])
        sentence_cleaned_rows.extend(result["sentence_cleaned_rows"])
        word_original_rows.extend(result["word_original_rows"])
        word_cleaned_rows.extend(result["word_cleaned_rows"])
        source_emendation_rows.extend(result["source_emendation_rows"])
        result_paths_by_target[spec.target_name] = result["text_xml_paths"]

    write_csv(output_root / "stats" / "output_manifest.csv", manifest_rows, OUTPUT_MANIFEST_COLUMNS)
    write_csv(output_root / "stats" / "before_after_summary.csv", before_after_rows, BEFORE_AFTER_COLUMNS)
    write_csv(output_root / "stats" / "label_frequency_before_after.csv", label_frequency_rows(all_raw_hits, all_cleaned_hits), LABEL_FREQUENCY_COLUMNS)
    write_csv(output_root / "stats" / "final_xml_tag_inventory.csv", final_xml_tag_inventory_rows(result_paths_by_target, specs, allowed_vocab), FINAL_TAG_INVENTORY_COLUMNS)
    write_csv(output_root / "stats" / "tags_with_cleaned_frequency.csv", tags_with_cleaned_frequency_rows(config_dir, cleaned_counts_by_corpus), TAGS_WITH_CLEANED_COLUMNS)
    write_csv(output_root / "stats" / "text_counts_by_country.csv", text_count_rows_by_country(result_paths_by_target), TEXT_COUNT_COLUMNS)
    write_csv(output_root / "stats" / "raw_source_counts_by_country.csv", raw_source_count_rows_by_country(project_root, specs), RAW_SOURCE_COUNT_COLUMNS)

    boundary_report = write_boundary_reports(project_root, output_root, specs, source_emendation_rows, result_paths_by_target)
    sentence_original_rows = load_csv_rows(output_root / "stats" / "sentence_counts_original.csv")
    sentence_cleaned_rows = load_csv_rows(output_root / "stats" / "sentence_counts_cleaned.csv")
    word_original_rows = load_csv_rows(output_root / "stats" / "word_counts_original.csv")
    word_cleaned_rows = load_csv_rows(output_root / "stats" / "word_counts_cleaned.csv")
    all_result_entries = sorted(
        (target, path) for target, paths in result_paths_by_target.items() for path in paths
    )
    residual_rows = residual_source_markup_rows(all_result_entries)
    write_csv(output_root / "stats" / "residual_source_markup_audit.csv", residual_rows, RESIDUAL_SOURCE_MARKUP_COLUMNS)
    entity_correction_rows, final_human_decision_rows = known_entity_correction_rows(output_root, project_root)
    write_csv(output_root / "stats" / "entity_correction_log.csv", entity_correction_rows, ENTITY_CORRECTION_COLUMNS)
    write_csv(output_root / "stats" / "FINAL_HUMAN_DECISION_REQUIRED.csv", final_human_decision_rows, FINAL_HUMAN_DECISION_COLUMNS)
    plot_count_distributions(
        output_root / "stats" / "plots",
        sentence_original_rows,
        sentence_cleaned_rows,
        word_original_rows,
        word_cleaned_rows,
        color_scheme_path=config_dir / "corpus_colors.json",
    )

    protected_after = protected_manifests(project_root)
    release_checks = build_release_checks(output_root, project_root, protected_before, protected_after)
    release_checks.update(
        {
            "tokenization_rule": TOKENIZATION_RULE,
            "cleaned_word_attribute_rule": CLEANED_WORD_ATTRIBUTE_RULE,
            "residual_source_markup_audit_count": len(residual_rows),
            "source_boundary_report": boundary_report,
            "entity_correction_log_row_count": len(entity_correction_rows),
            "final_human_decision_required_count": len(final_human_decision_rows),
        }
    )
    release_checks.update(boundary_report.get("release_checks", {}))
    release_checks["protected_directories_unchanged"] = not any(release_checks.get(f"{dirname.lower()}_modified") for dirname in PROTECTED_DIRS)
    release_checks["source_boundary_marker_leak_count"] = int(
        release_checks.get("source_boundary_marker_residue_count", 0) or 0
    )
    release_checks["original_sentence_total"] = int(
        release_checks.get("sentence_counts_original_total", 0) or 0
    )
    release_checks["scoped_release_ready"] = bool(release_checks.get("scoped_release_ready", False))
    release_checks["unauthorized_change_count"] = int(release_checks.get("unauthorized_change_count", 0) or 0)
    release_checks["blocking_new_or_worsened_issue_count"] = int(
        release_checks.get("blocking_new_or_worsened_issue_count", 0) or 0
    )
    release_checks["release_ready"] = bool(release_ready_base(release_checks))
    (output_root / "stats" / "release_checks.json").write_text(json.dumps(release_checks, indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")


def prepare_output_dirs(output_root: Path) -> None:
    for dirname in ["result", "validation", "stats"]:
        path = output_root / dirname
        if path.exists():
            shutil.rmtree(path)
        path.mkdir(parents=True, exist_ok=True)


def corpus_result_dir(output_root: Path, spec: CorpusSpec) -> Path:
    if spec.kind == "gb":
        return output_root / "result" / "ICE_GB" / spec.channel.capitalize()
    if spec.kind == "ea":
        return output_root / "result" / "ICE_EA" / spec.channel.capitalize()
    if spec.kind in {"nig_spoken", "nig_written"}:
        return output_root / "result" / "ICE_NIG" / spec.channel.capitalize()
    return output_root / "result" / (spec.source_country_dir or "") / (spec.source_subdir or "")


def rel_path(project_root: Path, path_value: str | Path) -> str:
    if not path_value:
        return ""
    path = Path(path_value)
    try:
        return path.resolve().relative_to(project_root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def run_one_corpus(*, project_root: Path, output_root: Path, spec: CorpusSpec, schema: RuleSchema) -> dict[str, object]:
    source_correction_tracker = SourceCorrectionTracker()
    if spec.kind == "directory":
        source_dir = resolve_data_submodule_source_dir(project_root, spec.source_country_dir or "")
        source_records = discover_source_files(
            source_dir, spec.target_name, spec.region, spec.channel, filename_prefix=CHANNEL_FILENAME_PREFIX.get(spec.channel)
        )
        # File-level typo fixes (unclosed headings) go in before extraction splits the text
        # into headings and paragraphs; raw_text_map keeps the untouched source for the
        # original counts.
        corrected_records = [
            replace(record, raw_text=apply_file_corrections(record.raw_text, record.source_path, record.canonical_file_id, source_correction_tracker))
            for record in source_records
        ]
        extraction = extract_records(corrected_records, spec.extractor_name or "")
        raw_text_map = OrderedDict((Path(record.source_path).name, record.raw_text) for record in source_records)
        source_files_processed = len(source_records)
        notes = corpus_notes(spec)
    elif spec.kind == "ea":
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
        source_records = [source_record]
        extraction = extract_ea_master(source_record, spec.channel)
        raw_text_map = OrderedDict((f"{source.canonical_file_id}:{source.part_key}", "\n".join(source.raw_paragraphs)) for source in extraction.text_sources)
        source_files_processed = 1
        notes = f"split from single EA master input ({spec.channel}) by row-level file id + carry-forward"
    elif spec.kind in {"nig_spoken", "nig_written"}:
        channel_dir = "spoken" if spec.kind == "nig_spoken" else "written"
        extension = ".txt" if spec.kind == "nig_spoken" else ".xml"
        extractor_fn = extract_nig_spoken_record if spec.kind == "nig_spoken" else extract_nig_written_record
        source_root = project_root / "DATA" / "ICE-corpus" / "ICE_NIG_Originals" / channel_dir
        source_records = []
        for path in sorted(source_root.rglob(f"*{extension}")):
            if path.name.startswith("."):
                continue
            raw_text, encoding = read_text_with_fallback(path)
            source_records.append(
                SourceFileRecord(
                    corpus_name=spec.target_name,
                    region=spec.region,
                    channel=spec.channel,
                    source_path=str(path),
                    filename_pattern_type=filename_pattern_type(path),
                    canonical_file_id=canonical_file_id_from_name(path.name),
                    detected_encoding=encoding,
                    decode_strategy=f"fallback_chain->{encoding}",
                    raw_text=raw_text,
                )
            )
        text_sources = []
        notes_by_source_path: dict[str, str] = {}
        for record in source_records:
            units = extractor_fn(record)
            text_sources.extend(units)
            notes_by_source_path[record.source_path] = note_for_units(units)
        extraction = ExtractionResult(text_sources=text_sources, notes_by_source_path=notes_by_source_path)
        raw_text_map = OrderedDict((Path(record.source_path).name, record.raw_text) for record in source_records)
        source_files_processed = len(source_records)
        notes = f"custom directory walk ({channel_dir}, genre subfolders, non-ICE-standard filenames) + extractors/nig.py"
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
        source_correction_tracker.set_context(str(source_path), source_record.canonical_file_id)
        source_record = replace(source_record, raw_text=apply_exact_file_corrections(raw_text, str(source_path), source_correction_tracker))
        source_records = [source_record]
        extraction = extract_gb_master(source_record, spec.channel)
        raw_text_map = OrderedDict((f"{source.canonical_file_id}:{source.part_key}", "\n".join(source.raw_paragraphs)) for source in extraction.text_sources)
        source_files_processed = 1
        notes = "split from single GB master input by internal s/w file ids"

    raw_hits: list[LabelHit] = []
    for text in raw_text_map.values():
        raw_hits.extend(collect_label_hits_from_text(text, corpus_name=spec.target_name, schema=schema))

    build_result = build_corpus(extraction.text_sources, source_files_processed, f"ice_{spec.region}", schema, spec.channel, source_correction_tracker)

    result_dir = corpus_result_dir(output_root, spec)
    text_xml_paths: list[Path] = []
    subtexts_per_file = Counter(text_item.canonical_file_id for text_item in build_result.texts)
    for text_item in build_result.texts:
        # One file per subtext, named <file id>_<subtext id>.xml (e.g. w1b029_3.xml);
        # files with a single subtext keep the plain <file id>.xml name.
        output_id = text_item.canonical_file_id
        title = f"{spec.target_name} {text_item.canonical_file_id}"
        source_note = f"Source file: {rel_path(project_root, text_item.source_path)}"
        if subtexts_per_file[text_item.canonical_file_id] > 1:
            subtext_id = text_item.text_id.rsplit("_t", 1)[1]
            output_id = f"{text_item.canonical_file_id}_{subtext_id}"
            title = f"{title} subtext {subtext_id}"
            source_note = f"{source_note}, subtext {subtext_id}"
        tree = build_text_tree(text_item, title, source_note)
        apply_entity_mode_b(tree)
        resolve_wordless_sentences(tree)
        xml_path = result_dir / f"{output_id}.xml"
        if xml_path in text_xml_paths:
            # Two texts with the same file id and subtext number (GB S1A-081 before its
            # anchor typo was fixed): the second would overwrite the first.
            raise ValueError(f"{spec.target_name}: two texts would be written to {xml_path.name}")
        write_xml(tree, xml_path)
        text_xml_paths.append(xml_path)

    cleaned_hits: list[LabelHit] = []
    text_map: dict[str, str] = {}
    final_tag_count = 0
    validation_reports: list[dict[str, object]] = []
    for xml_path in text_xml_paths:
        cleaned_hits.extend(collect_label_hits_from_xml(xml_path, spec.target_name, schema))
        text_map.update(xml_text_map(xml_path))
        final_tag_count += count_xml_elements(xml_path)
        validation_reports.append(validate_xml_file(xml_path, spec.target_name))
    cleaned_counts = Counter(hit.label for hit in cleaned_hits)

    validation_report = aggregate_validation_reports(validation_reports, build_result)
    write_validation_report(output_root / "validation" / f"validation_{spec.target_name}.json", validation_report)

    cleaned_plain_chars = sum(len(value) for value in text_map.values())
    raw_plain_chars = len(collapse_whitespace(" ".join(strip_sourceish_markup(value) for value in raw_text_map.values())))
    sentence_original_rows = original_sentence_count_rows(spec, source_records, extraction)
    sentence_cleaned_rows = cleaned_sentence_count_rows(spec, text_xml_paths)
    word_original_rows = original_word_count_rows(spec, extraction)
    word_cleaned_rows = cleaned_word_count_rows(spec, text_xml_paths)

    return {
        "manifest_row": {
            "Corpus": spec.target_name,
            "Channel": spec.channel,
            "OutputFile": str(result_dir.relative_to(output_root)),
            "SourceFileCount": str(build_result.source_files_processed),
            "TextCount": str(validation_report["text_count"]),
            "ParagraphCount": str(validation_report["paragraph_count"]),
            "SentenceCount": str(validation_report["sentence_count"]),
            "ValidationStatus": "passed" if validation_report["validation_passed"] else "failed",
        },
        "before_after_row": {
            "Corpus": spec.target_name,
            "Channel": spec.channel,
            "RawLabelCount": str(len(raw_hits)),
            "CleanedFinalTagCount": str(final_tag_count),
            "RawPlainTextApproxChars": str(raw_plain_chars),
            "CleanedPlainTextChars": str(cleaned_plain_chars),
            "TextCount": str(validation_report["text_count"]),
            "ParagraphCount": str(validation_report["paragraph_count"]),
            "SentenceCount": str(validation_report["sentence_count"]),
            "Notes": notes,
        },
        "raw_hits": raw_hits,
        "cleaned_hits": cleaned_hits,
        "cleaned_counts": cleaned_counts,
        "sentence_original_rows": sentence_original_rows,
        "sentence_cleaned_rows": sentence_cleaned_rows,
        "word_original_rows": word_original_rows,
        "word_cleaned_rows": word_cleaned_rows,
        "source_emendation_rows": source_correction_tracker.rows(),
        "text_xml_paths": text_xml_paths,
    }


def aggregate_validation_reports(reports: list[dict[str, object]], build_result: object) -> dict[str, object]:
    summed_fields = [
        "text_count",
        "paragraph_count",
        "sentence_count",
        "unique_id_count",
        "id_count",
        "entity_placeholder_count",
        "source_boundary_marker_leak_count",
        "speaker_marker_fragment_residue_count",
        "pending_marker_count",
        "double_escaped_standard_entity_count",
        "true_unresolved_standard_semicolon_entity_count",
        "partial_unescape_residue_count",
        "suspicious_apostrophe_count",
        "confirmed_truncation_bug_count",
        "unsafe_manual_review_needed_count",
        "reviewed_preserved_unch_count",
        "literal_ampersand_context_count",
    ]
    aggregated: dict[str, object] = {field: sum(int(report.get(field, 0) or 0) for report in reports) for field in summed_fields}
    errors: list[str] = [error for report in reports for error in report.get("errors", [])]
    aggregated.update(
        {
            "file_count": len(reports),
            "parseable_by_lxml": all(report.get("parseable_by_lxml") for report in reports) if reports else True,
            "validation_passed": not errors,
            "errors": errors[:200],
            "source_files_processed": build_result.source_files_processed,
            "texts_generated": build_result.texts_generated,
            "paragraphs_kept": build_result.paragraphs_kept,
            "paragraphs_pruned": build_result.paragraphs_pruned,
        }
    )
    return aggregated


def corpus_notes(spec: CorpusSpec) -> str:
    notes: list[str] = []
    if spec.region in {"ireland", "jamaica"}:
        notes.append("custom extractor family")
    if spec.region == "jamaica" and spec.channel == "written":
        notes.append("nonrecursive discovery ignores nested duplicate-looking Written/w2d subtree")
    return "; ".join(notes)


def count_xml_elements(xml_path: Path) -> int:
    tree = etree.parse(str(xml_path))
    return sum(1 for _ in tree.getroot().iter())


def label_frequency_rows(raw_hits: list[LabelHit], cleaned_hits: list[LabelHit]) -> list[dict[str, str]]:
    grouped: dict[str, dict[str, object]] = defaultdict(lambda: {"raw": [], "cleaned": []})
    for hit in raw_hits:
        grouped[hit.normalized_key]["raw"].append(hit)
    for hit in cleaned_hits:
        grouped[hit.normalized_key]["cleaned"].append(hit)

    rows: list[dict[str, str]] = []
    for normalized_key, groups in grouped.items():
        raw_items = groups["raw"]
        cleaned_items = groups["cleaned"]
        label = dominant_label(cleaned_items or raw_items)
        corpora = sorted({item.corpus_name for item in raw_items + cleaned_items if item.corpus_name})
        rows.append(
            {
                "Label": label,
                "RawFrequency": str(len(raw_items)),
                "CleanedFrequency": str(len(cleaned_items)),
                "SourceCorpora": "|".join(corpora),
                "NormalizedKey": normalized_key,
                "Status": label_status(normalized_key, label, len(raw_items), len(cleaned_items)),
            }
        )
    rows.sort(key=lambda row: (status_order(row["Status"]), -int(row["CleanedFrequency"]), -int(row["RawFrequency"]), row["Label"]))
    return rows


def dominant_label(items: list[LabelHit]) -> str:
    if not items:
        return ""
    counts = Counter(item.label for item in items)
    return sorted(counts.items(), key=lambda item: (-item[1], item[0]))[0][0]


def label_status(normalized_key: str, label: str, raw_frequency: int, cleaned_frequency: int) -> str:
    if normalized_key.startswith("tag:") or normalized_key.startswith("tag_close:"):
        tag_name = normalized_key.split(":", 1)[1].split("/", 1)[0]
        if tag_name in KNOWN_OUTPUT_TAGS:
            return "allowed_final_xml_tag"
        return "raw_or_unknown_tag"
    if normalized_key in {"entity:amp", "entity:lt", "entity:gt", "entity:quot"} or label in {"&amp;", "&lt;", "&gt;", "&quot;"}:
        return "xml_serialization_escape_expected"
    if normalized_key == "entity:unch" or label == "&unch;":
        return "reviewed_source_formula_notation"
    if cleaned_frequency == 0 and raw_frequency > 0:
        return "removed_or_transformed"
    if cleaned_frequency > 0 and raw_frequency == 0:
        return "generated_final_output"
    return "transformed_or_preserved"


def status_order(status: str) -> int:
    order = {
        "raw_or_unknown_tag": 0,
        "reviewed_source_formula_notation": 1,
        "allowed_final_xml_tag": 2,
        "xml_serialization_escape_expected": 3,
        "generated_final_output": 4,
        "transformed_or_preserved": 5,
        "removed_or_transformed": 6,
    }
    return order.get(status, 99)


def final_xml_tag_inventory_rows(
    result_paths_by_target: dict[str, list[Path]], specs: list[CorpusSpec], allowed_vocab: dict[str, dict[str, str]]
) -> list[dict[str, str]]:
    grouped: dict[str, dict[str, object]] = {}
    for spec in specs:
        for xml_path in result_paths_by_target.get(spec.target_name, []):
            tree = parse_xml(xml_path)
            for element in tree.getroot().iter():
                row = grouped.setdefault(element.tag, {"Frequency": 0, "SourceCorpora": set()})
                row["Frequency"] = int(row["Frequency"]) + 1
                row["SourceCorpora"].add(spec.target_name)
    rows: list[dict[str, str]] = []
    for tag, data in grouped.items():
        vocab_row = allowed_vocab.get(tag, fallback_vocab_row(tag))
        rows.append(
            {
                "TagName": tag,
                "Frequency": str(data["Frequency"]),
                "SourceCorpora": "|".join(sorted(data["SourceCorpora"])),
                "VocabularyClass": vocab_row["VocabularyClass"],
                "ExpectedToRemainInFinalOutput": vocab_row["ExpectedToRemainInFinalOutput"],
            }
        )
    rows.sort(key=lambda row: (-int(row["Frequency"]), row["TagName"]))
    return rows


def fallback_vocab_row(tag: str) -> dict[str, str]:
    if tag in STRUCTURAL_TAGS:
        vocab_class = "structural"
        expected = "yes"
    elif tag in REVIEW_MARKER_TAGS:
        vocab_class = "review_marker"
        expected = "reviewed_warning"
    elif tag in TEXT_ATTR_TAGS:
        vocab_class = "annotation_attribute"
        expected = "yes"
    else:
        vocab_class = "annotation"
        expected = "yes"
    return {"VocabularyClass": vocab_class, "ExpectedToRemainInFinalOutput": expected}


def tags_with_cleaned_frequency_rows(config_dir: Path, cleaned_counts_by_corpus: dict[str, Counter[str]]) -> list[dict[str, str]]:
    tags_path = config_dir / "tags.csv"
    with tags_path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    output_rows: list[dict[str, str]] = []
    for row in rows:
        corpora = [item.strip() for item in (row.get("SourceCorpora") or "").split("|") if item.strip()]
        cleaned_frequency = sum(cleaned_counts_by_corpus.get(corpus, Counter()).get(row["Label"], 0) for corpus in corpora)
        output_rows.append(
            {
                "Decision": row.get("Decision", ""),
                "Label": row.get("Label", ""),
                "Frequency": row.get("Frequency", ""),
                "CleanedFrequency": str(cleaned_frequency),
                "SourceCorpora": row.get("SourceCorpora", ""),
                "NormalizedKey": row.get("NormalizedKey", ""),
                "VariantCount": row.get("VariantCount", ""),
                "Variants": row.get("Variants", ""),
                "FirstContext": row.get("FirstContext", ""),
                "SampleContexts": row.get("SampleContexts", ""),
            }
        )
    return output_rows


def build_release_checks(output_root: Path, project_root: Path, protected_before: dict[str, str], protected_after: dict[str, str]) -> dict[str, object]:
    validation_reports = [json.loads(path.read_text(encoding="utf-8")) for path in sorted((output_root / "validation").glob("*.json"))]
    xml_paths = sorted((output_root / "result").rglob("*.xml"))
    validation_pass_count = sum(1 for report in validation_reports if report.get("validation_passed"))
    validation_fail_count = len(validation_reports) - validation_pass_count
    standard_leftovers = sum(int(report.get("true_unresolved_standard_semicolon_entity_count", 0)) for report in validation_reports)
    double_escaped = sum(int(report.get("double_escaped_standard_entity_count", 0)) for report in validation_reports)
    return {
        "xml_output_count": len(xml_paths),
        "validation_json_count": len(validation_reports),
        "validation_pass_count": validation_pass_count,
        "validation_fail_count": validation_fail_count,
        "xml_declaration_count": sum(1 for path in xml_paths if path.read_text(encoding="utf-8").lstrip().startswith("<?xml")),
        "entity_placeholder_count": sum(int(report.get("entity_placeholder_count", 0)) for report in validation_reports),
        "standard_html_entity_leftover_count": standard_leftovers + double_escaped,
        "double_escaped_standard_entity_leftover_count": double_escaped,
        "partial_unescape_residue_count": sum(int(report.get("partial_unescape_residue_count", 0)) for report in validation_reports),
        "confirmed_truncation_bug_count": sum(int(report.get("confirmed_truncation_bug_count", 0)) for report in validation_reports),
        "unsafe_manual_review_needed_count": sum(int(report.get("unsafe_manual_review_needed_count", 0)) for report in validation_reports),
        "reviewed_preserved_unch_count": sum(int(report.get("reviewed_preserved_unch_count", 0)) for report in validation_reports),
        "literal_ampersand_context_count": sum(int(report.get("literal_ampersand_context_count", 0)) for report in validation_reports),
        "normal_apostrophe_tokenization_preserved": normal_apostrophe_tokenization_preserved(xml_paths),
        "data_modified": protected_before["DATA"] != protected_after["DATA"],
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


def known_entity_correction_rows(output_root: Path, project_root: Path) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    corpus = "ice_canada_spoken"
    canonical_file_id = "s2b006"
    source_rel = Path("DATA/ICE-corpus/ICE_CAN_Originals/S2B-006.TXT")
    source_path = project_root / source_rel
    corpus_spec = next(spec for spec in CORPUS_SPECS if spec.target_name == corpus)
    # The file may be split into per-subtext outputs (s2b006_2.xml, ...).
    result_dir = corpus_result_dir(output_root, corpus_spec)
    xml_paths = sorted([*result_dir.glob(f"{canonical_file_id}.xml"), *result_dir.glob(f"{canonical_file_id}_*.xml")])
    raw_context_token = "Mille i&icircumflexle bridge"
    corrected_context = "Mille îles bridge"

    source_text = source_path.read_text(encoding="utf-8", errors="replace") if source_path.exists() else ""
    raw_context = snippet_around(source_text, raw_context_token)
    sentence_id = ""
    output_context = ""
    output_has_raw_token = False
    output_has_correction = False
    for xml_path in xml_paths:
        xml_text = xml_path.read_text(encoding="utf-8")
        output_has_raw_token = output_has_raw_token or raw_context_token in xml_text or "&icircumflexle" in xml_text
        tree = parse_xml(xml_path)
        for sentence in tree.findall(".//s"):
            candidate_id = sentence.get("id", "")
            if "_s2b006_" not in candidate_id:
                continue
            text = collapse_whitespace("".join(sentence.itertext()))
            if corrected_context in text and not output_has_correction:
                sentence_id = candidate_id
                output_context = snippet_around(text, corrected_context)
                output_has_correction = True

    if raw_context and output_has_correction and not output_has_raw_token:
        return [
            {
                "Corpus": corpus,
                "CanonicalFileId": canonical_file_id,
                "SourcePath": source_rel.as_posix(),
                "SentenceId": sentence_id,
                "RawToken": "&icircumflexle",
                "RawContext": raw_context,
                "CorrectedText": corrected_context,
                "RuleName": "manual_single_context_partial_entity_correction",
                "RuleScope": "single_context",
                "Confidence": "high",
                "ReviewerStatus": "auto_applied_single_context_reviewed",
                "OutputImpact": "partial-unescape residue removed from final XML; sentence and boundary model unchanged",
                "Notes": "Exact source context only; same-corpus Canada spoken context uses 'Mille îles bridge' in s2b005.",
            }
        ], []

    return [], [
        {
            "Corpus": corpus,
            "CanonicalFileId": canonical_file_id,
            "SourcePath": source_rel.as_posix(),
            "SentenceId": sentence_id,
            "IssueType": "partial_unescape_residue_final_decision",
            "RawSnippet": raw_context,
            "OutputSnippet": output_context,
            "DecisionRequired": "Confirm the intended lexical form for 'Mille i&icircumflexle bridge'.",
            "Notes": "The pipeline did not apply the single-context correction because source/output evidence was incomplete.",
        }
    ]


def snippet_around(text: str, needle: str, radius: int = 140) -> str:
    if not text:
        return ""
    index = text.find(needle)
    if index < 0:
        return collapse_whitespace(text[: radius * 2])
    start = max(0, index - radius)
    end = min(len(text), index + len(needle) + radius)
    return collapse_whitespace(text[start:end])


def release_ready_base(checks: dict[str, object]) -> bool:
    source_boundary_marker_count = int(
        checks.get("source_boundary_marker_leak_count", checks.get("source_boundary_marker_residue_count", 0)) or 0
    )
    return all(
        [
            int(checks.get("xml_output_count", 0) or 0) == 4822,
            int(checks.get("validation_json_count", 0) or 0) == 21,
            int(checks.get("validation_pass_count", 0) or 0) == 21,
            int(checks.get("validation_fail_count", 0) or 0) == 0,
            int(checks.get("partial_unescape_residue_count", 0) or 0) == 0,
            source_boundary_marker_count == 0,
            int(checks.get("speaker_marker_fragment_residue_count", 0) or 0) == 0,
            int(checks.get("pending_marker_count", 0) or 0) == 0,
            bool(checks.get("all_stats_have_4500_rows")),
            bool(checks.get("sentence_counts_original_matches_boundary_policy")),
            bool(checks.get("scoped_release_ready")),
            bool(checks.get("protected_directories_unchanged")),
            int(checks.get("final_human_decision_required_count", 0) or 0) == 0,
        ]
    )


def normal_apostrophe_tokenization_preserved(xml_paths: list[Path]) -> bool:
    combined = "\n".join(" ".join(etree.parse(str(path)).getroot().itertext()) for path in xml_paths).lower()
    required = ["i 'm", "it 's", "we 're", "you 've", "they 'll"]
    return all(token in combined for token in required)


def read_allowed_vocabulary(path: Path) -> dict[str, dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    return {
        row["TagName"]: {
            "VocabularyClass": row["VocabularyClass"],
            "ExpectedToRemainInFinalOutput": row["ExpectedToRemainInFinalOutput"],
        }
        for row in rows
    }


def protected_manifests(project_root: Path) -> dict[str, str]:
    return {dirname: directory_manifest(project_root / dirname, project_root) for dirname in PROTECTED_DIRS}


def directory_manifest(directory: Path, project_root: Path) -> str:
    if not directory.exists():
        return ""
    lines: list[str] = []
    for path in sorted(item for item in directory.rglob("*") if item.is_file()):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        lines.append(f"{digest}  {path.relative_to(project_root)}")
    return "\n".join(lines)


def write_csv(path: Path, rows: list[dict[str, str]], fieldnames: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def strip_sourceish_markup(text: str) -> str:
    text = re.sub(r"<[^<>\n]+>", " ", text)
    text = re.sub(r"&[A-Za-z0-9#][A-Za-z0-9_.:-]*;?", "X", text)
    return collapse_whitespace(text)


def collapse_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


if __name__ == "__main__":
    main()
