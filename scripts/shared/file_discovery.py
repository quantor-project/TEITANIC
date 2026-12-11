from __future__ import annotations

import csv
from collections import Counter
from pathlib import Path

from shared.decoding import read_text_with_fallback
from shared.id_policy import canonical_file_id_from_name, filename_pattern_type
from shared.models import SourceFileRecord


# Maps a CorpusSpec's source_country_dir (still used for the output directory layout
# and other bookkeeping) to its folder name under the DATA/ICE-corpus submodule, whose
# per-corpus folders mix spoken and written files together in one flat directory
# (unlike the old data/<Country>/<Spoken|Written>/ layout).
DATA_SUBMODULE_FOLDER_BY_COUNTRY_DIR = {
    "ICE_Canada": "ICE_CAN_Originals",
    "ICE_HK": "ICE_HK_Originals",
    "ICE_India": "ICE_IND_Originals",
    "ICE_Ireland": "ICE_IRE_Originals",
    "ICE_Jamaica": "ICE_JA_Originals",
    "ICE_NZ": "ICE_NZ_Originals",
    "ICE_Philippines": "ICE_PHI_Originals",
    "ICE_Singapore": "ICE_SIN_Originals",
}
# ICE filenames encode channel as a leading "S"/"W" (case varies file to file), so a
# merged directory is split back into spoken/written by filtering on this prefix.
CHANNEL_FILENAME_PREFIX = {"spoken": "s", "written": "w"}


def resolve_data_submodule_source_dir(project_root: Path, source_country_dir: str) -> Path:
    folder = DATA_SUBMODULE_FOLDER_BY_COUNTRY_DIR[source_country_dir]
    return project_root / "DATA" / "ICE-corpus" / folder


def discover_source_files(
    source_dir: Path,
    corpus_name: str,
    region: str,
    channel: str,
    filename_prefix: str | None = None,
) -> list[SourceFileRecord]:
    records: list[SourceFileRecord] = []
    for path in sorted(source_dir.iterdir()):
        if path.name.startswith(".") or ":" in path.name or not path.is_file():
            continue
        if path.suffix.lower() != ".txt":
            continue
        if filename_prefix is not None and not path.name.lower().startswith(filename_prefix.lower()):
            continue
        raw_text, encoding = read_text_with_fallback(path)
        records.append(
            SourceFileRecord(
                corpus_name=corpus_name,
                region=region,
                channel=channel,
                source_path=str(path),
                filename_pattern_type=filename_pattern_type(path),
                canonical_file_id=canonical_file_id_from_name(path.name),
                detected_encoding=encoding,
                decode_strategy=f"fallback_chain->{encoding}",
                raw_text=raw_text,
            )
        )
    return records


def inventory_rows_from_records(
    records: list[SourceFileRecord],
    notes_by_source_path: dict[str, str] | None = None,
) -> list[dict[str, str]]:
    notes_by_source_path = notes_by_source_path or {}
    duplicate_counts = Counter(record.canonical_file_id for record in records)
    rows: list[dict[str, str]] = []
    for record in records:
        rows.append(
            {
                "corpus": record.corpus_name,
                "channel": record.channel,
                "source_path": record.source_path,
                "canonical_file_id": record.canonical_file_id,
                "filename_pattern_type": record.filename_pattern_type,
                "detected_encoding": record.detected_encoding,
                "decode_strategy": record.decode_strategy,
                "is_duplicate_candidate": "true" if duplicate_counts[record.canonical_file_id] > 1 else "false",
                "notes": notes_by_source_path.get(record.source_path, ""),
            }
        )
    return rows


def write_csv(path: Path, rows: list[dict[str, str]], fieldnames: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

