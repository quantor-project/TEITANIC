from __future__ import annotations

import argparse
import csv
import hashlib
import shutil
import sys
import time
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path

sys.dont_write_bytecode = True

if __package__ is None or __package__ == "":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from extractors import extract_ea_master, extract_gb_master, extract_nig_spoken_record, extract_nig_written_record, extract_records
from extractors.common import note_for_units
from families.entities import apply_entity_mode_b
from rules.load_rule_schema import RuleSchema
from shared.decoding import read_text_with_fallback
from shared.file_discovery import CHANNEL_FILENAME_PREFIX, discover_source_files, resolve_data_submodule_source_dir
from shared.id_policy import canonical_file_id_from_name, filename_pattern_type
from shared.models import ExtractionResult, SourceFileRecord
from shared.sentence_writer import build_text_tree, resolve_wordless_sentences, write_xml
from shared.source_corrections import SOURCE_EMENDATION_COLUMNS, SourceCorrectionTracker, apply_exact_file_corrections, apply_file_corrections, emendation_log_rows
from shared.validation import validate_xml_file, write_validation_report
from shared.xml_build import build_corpus


PROTECTED_DIRS = ["DATA"]
NIG_SOURCE_ROOT = Path("DATA") / "ICE-corpus" / "ICE_NIG_Originals"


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
    started = time.monotonic()

    script_path = Path(__file__).resolve()
    project_root = script_path.parents[1]
    config_dir = project_root / "config"
    output_root = project_root / "output"

    target_filter = set(args.targets or [])
    specs = [spec for spec in CORPUS_SPECS if not target_filter or spec.target_name in target_filter]
    if target_filter and len(specs) != len(target_filter):
        unknown = sorted(target_filter - {spec.target_name for spec in specs})
        raise SystemExit(f"Unknown targets: {unknown}")

    # Parts whose source data is missing are skipped, before anything is deleted.
    available_specs: list[CorpusSpec] = []
    skipped_by_source: dict[str, list[str]] = {}
    for spec in specs:
        source = spec_source_path(project_root, spec)
        if source.exists():
            available_specs.append(spec)
        else:
            skipped_by_source.setdefault(rel_path(project_root, source), []).append(spec.target_name)
    for source, target_names in skipped_by_source.items():
        say(f"WARNING: {source} not found, skipping {', '.join(target_names)}")
    if skipped_by_source:
        say("")
    if not available_specs:
        raise SystemExit("No source data found in DATA/ICE-corpus/. Nothing was converted.")
    specs = available_specs

    say(f"Converting {len(specs)} corpus part{'s' if len(specs) != 1 else ''} from DATA/ICE-corpus/")
    say("Clearing output/ ...")
    prepare_output_dirs(output_root)
    protected_before = protected_manifests(project_root)
    schema = RuleSchema(config_dir / "ice_tags_rule_schema.csv", config_dir / "tags.csv")
    say("")

    source_emendation_rows: list[dict[str, str]] = []
    totals: Counter[str] = Counter()
    failed_parts: list[str] = []
    name_width = max(len(spec.target_name) for spec in specs)
    for index, spec in enumerate(specs, start=1):
        say(f"[{index:>2}/{len(specs)}] {spec.target_name:<{name_width}} ... ", end="")
        part_started = time.monotonic()
        result = run_one_corpus(project_root=project_root, output_root=output_root, spec=spec, schema=schema)
        report = result["validation_report"]
        status = "OK" if report["validation_passed"] else "VALIDATION FAILED"
        source_count = result["source_file_count"]
        say(
            f"{source_count:>4} source file{'s' if source_count != 1 else ' '} -> "
            f"{result['xml_file_count']:>4} XML files, {int(report['sentence_count']):>7,} sentences   "
            f"{status}  ({format_duration(time.monotonic() - part_started)})"
        )
        if result["xml_file_count"] == 0:
            say(f"        WARNING: no texts found for {spec.target_name}")
        if not report["validation_passed"]:
            failed_parts.append(spec.target_name)
        source_emendation_rows.extend(result["source_emendation_rows"])
        totals["xml_files"] += result["xml_file_count"]
        totals["sentences"] += int(report["sentence_count"])

    emendation_rows = emendation_log_rows(source_emendation_rows, lambda path: rel_path(project_root, path))
    write_csv(output_root / "source_emendation_log.csv", emendation_rows, SOURCE_EMENDATION_COLUMNS)
    say("")
    say("Checking that the source files are unchanged ...")
    data_unchanged = protected_manifests(project_root) == protected_before

    say("")
    say(f"Done in {format_duration(time.monotonic() - started)}.")
    say(f"  {totals['xml_files']:,} XML files, {totals['sentences']:,} sentences, written to output/result/")
    say(f"  Validation: {len(specs) - len(failed_parts)}/{len(specs)} parts passed (reports in output/validation/)")
    for target_name in failed_parts:
        say(f"    FAILED: {target_name}, see output/validation/validation_{target_name}.json")
    say(f"  Source files unchanged: {'yes' if data_unchanged else 'NO, files in DATA/ changed during the run'}")
    say(f"  {len(emendation_rows):,} source corrections applied, listed in output/source_emendation_log.csv")
    if failed_parts or not data_unchanged:
        raise SystemExit(1)


def say(message: str, end: str = "\n") -> None:
    print(message, end=end, flush=True)


def format_duration(seconds: float) -> str:
    if seconds < 60:
        return f"{seconds:.0f}s"
    minutes, seconds = divmod(round(seconds), 60)
    return f"{minutes}m {seconds:02d}s"


def spec_source_path(project_root: Path, spec: CorpusSpec) -> Path:
    """The folder or master file a corpus part is read from."""
    if spec.kind == "directory":
        return resolve_data_submodule_source_dir(project_root, spec.source_country_dir or "")
    if spec.kind in {"nig_spoken", "nig_written"}:
        return project_root / NIG_SOURCE_ROOT / ("spoken" if spec.kind == "nig_spoken" else "written")
    return project_root / (spec.source_file or "")


def prepare_output_dirs(output_root: Path) -> None:
    for dirname in ["result", "validation"]:
        path = output_root / dirname
        if path.exists():
            shutil.rmtree(path)
        path.mkdir(parents=True, exist_ok=True)
    emendation_log = output_root / "source_emendation_log.csv"
    if emendation_log.exists():
        emendation_log.unlink()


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
        # into headings and paragraphs.
        corrected_records = [
            replace(record, raw_text=apply_file_corrections(record.raw_text, record.source_path, record.canonical_file_id, source_correction_tracker))
            for record in source_records
        ]
        extraction = extract_records(corrected_records, spec.extractor_name or "")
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
        source_files_processed = 1
        notes = f"split from single EA master input ({spec.channel}) by row-level file id + carry-forward"
    elif spec.kind in {"nig_spoken", "nig_written"}:
        channel_dir = "spoken" if spec.kind == "nig_spoken" else "written"
        extension = ".txt" if spec.kind == "nig_spoken" else ".xml"
        extractor_fn = extract_nig_spoken_record if spec.kind == "nig_spoken" else extract_nig_written_record
        source_root = project_root / NIG_SOURCE_ROOT / channel_dir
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
        source_files_processed = 1
        notes = "split from single GB master input by internal s/w file ids"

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

    validation_reports = [validate_xml_file(xml_path, spec.target_name) for xml_path in text_xml_paths]
    validation_report = aggregate_validation_reports(validation_reports, build_result)
    validation_report["notes"] = notes
    write_validation_report(output_root / "validation" / f"validation_{spec.target_name}.json", validation_report)

    return {
        "source_file_count": source_files_processed,
        "xml_file_count": len(text_xml_paths),
        "validation_report": validation_report,
        "source_emendation_rows": source_correction_tracker.rows(),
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


if __name__ == "__main__":
    main()
