from __future__ import annotations

from .common import note_for_units
from .ea import extract_ea_master
from .gb_splitter import extract_gb_master
from .ireland_spoken import extract_ireland_spoken_record
from .ireland_written import extract_ireland_written_record
from .jamaica_spoken import extract_jamaica_spoken_record
from .jamaica_written import extract_jamaica_written_record
from .nig import extract_nig_spoken_record, extract_nig_written_record
from .shared_spoken import extract_shared_spoken_record
from .shared_written import extract_shared_written_record
from shared.models import ExtractedTextSource, ExtractionResult, SourceFileRecord


def extract_records(records: list[SourceFileRecord], extractor_name: str) -> ExtractionResult:
    text_sources: list[ExtractedTextSource] = []
    notes_by_source_path: dict[str, str] = {}
    for record in records:
        if extractor_name == "shared_spoken":
            units = extract_shared_spoken_record(record)
        elif extractor_name == "shared_written":
            units = extract_shared_written_record(record)
        elif extractor_name == "ireland_spoken":
            units = extract_ireland_spoken_record(record)
        elif extractor_name == "ireland_written":
            units = extract_ireland_written_record(record)
        elif extractor_name == "jamaica_spoken":
            units = extract_jamaica_spoken_record(record)
        elif extractor_name == "jamaica_written":
            units = extract_jamaica_written_record(record)
        else:
            raise ValueError(f"Unsupported extractor: {extractor_name}")
        text_sources.extend(units)
        notes_by_source_path[record.source_path] = note_for_units(units)
    return ExtractionResult(text_sources=text_sources, notes_by_source_path=notes_by_source_path)

