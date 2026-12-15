#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build a public-oriented, amount-free coverage flag table from the internal
entity-year-level coverage matrix.

Input (read-only):
  --source <path to the internal entity-year-level coverage matrix CSV>

Outputs (all under the user-supplied --out-dir):
  entity_year_level_coverage_flags.csv  one row per entity_key x year x level
  data_dictionary.csv                   English field dictionary
  manifest.json                         source/output hashes, counts and scope notes

The export contains no monetary values, no underlying economic records, no
entity names and no geographic dictionary. It is a project-level summary over
the internal complete research catalog, not coverage of a GitHub-downloadable
subset and not a complete jurisdiction census. No input data are bundled with
this repository; pass the source path explicitly.

Run:
  python -I -B pipeline/coverage_export/build_coverage_export.py \
      --source <path/to/08_基础223实体_年度层级缺报矩阵.csv> \
      --out-dir <output-directory>
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import sys
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True

SCHEMA_VERSION = "coverage-export-1.0"
EXPORT_FILENAME = "entity_year_level_coverage_flags.csv"
DICTIONARY_FILENAME = "data_dictionary.csv"
MANIFEST_FILENAME = "manifest.json"

EXPECTED_ENTITY_COUNT = 223
YEAR_MIN = 1992
YEAR_MAX = 2026
EXPECTED_YEARS = tuple(range(YEAR_MIN, YEAR_MAX + 1))
EXPECTED_LEVELS = (0, 1, 2, 3)
EXPECTED_ROWS = EXPECTED_ENTITY_COUNT * len(EXPECTED_YEARS) * len(EXPECTED_LEVELS)

# Output field order: keys, categorical status, then boolean flags.
BOOLEAN_FIELDS = (
    ("any_record", "有任意值"),
    ("no_record", "无记录"),
    ("statistical_gdp_total", "严格统计或汇编GDP总额"),
    ("derived_gdp_total", "有派生GDP总额"),
    ("mixed_gdp_total", "有混合GDP总额"),
    ("estimated_or_model_gdp_total", "有估计或模型GDP总额"),
    ("forecast_gdp_total", "有预测GDP总额"),
    ("statistical_gdp_other_accounting_only", "统计GDP+仅其他核算"),
    ("complete_three_sector_statistical", "完整三行业_统计"),
    ("complete_three_sector_statistical_or_derived", "完整三行业_含可追溯派生"),
    ("statistical_gva_total", "有统计GVA总额"),
    ("statistical_or_derived_mixed_gva_total", "有统计或明确派生/混合GVA总额"),
    ("statistical_or_derived_mixed_sector_amount", "有统计或明确派生/混合行业金额"),
    ("model_or_per_capita_only", "仅模型或人均"),
)
BOOLEAN_NAMES = tuple(name for name, _ in BOOLEAN_FIELDS)
SOURCE_BOOLEAN_COLUMNS = tuple(src for _, src in BOOLEAN_FIELDS)

OUTPUT_COLUMNS = (
    "entity_key", "year", "level", "coverage_status", *BOOLEAN_NAMES,
)
REQUIRED_SOURCE_COLUMNS = (
    "entity_key", "year", "level", "缺失/覆盖状态", *SOURCE_BOOLEAN_COLUMNS,
)

# English categorical labels for the source status vocabulary. The source
# builder's priority order is reproduced in derive_status().
STATUS_EN = {
    "无记录(0-3级)": "no_record",
    "仅模型或人均": "model_or_per_capita_only",
    "有统计GDP+统计完整三行业": "statistical_gdp_and_complete_sector_triplet_statistical",
    "有统计GDP+含派生完整三行业": "statistical_gdp_and_complete_sector_triplet_including_derived",
    "有统计GDP但无完整三行业": "statistical_gdp_without_complete_sector_triplet",
    "仅统计完整三行业": "statistical_complete_sector_triplet_only",
    "仅派生完整三行业": "derived_complete_sector_triplet_only",
    "有统计GVA总额但无GDP/完整三行业": "statistical_gva_total_without_gdp_or_complete_sector_triplet",
    "有明确派生或混合GVA总额但无GDP/完整三行业": "derived_or_mixed_gva_total_without_gdp_or_complete_sector_triplet",
    "有行业金额支撑但无GDP/完整三行业": "sector_amount_support_without_gdp_or_complete_sector_triplet",
    "有其他金额/非金额": "other_amount_or_non_amount",
}

DICTIONARY_ROWS = (
    {
        "field_name": "entity_key",
        "data_type": "string",
        "allowed_values": "non-empty stable entity key",
        "source_field": "entity_key",
        "description": (
            "Stable key of one of the 223 baseline statistical entities in the project's "
            "internal catalog. Identifiers only; entity names and geographic dictionaries "
            "are intentionally omitted. The 223 entities include territories and other "
            "economies and are not 223 sovereign states."
        ),
    },
    {
        "field_name": "year",
        "data_type": "integer",
        "allowed_values": f"{YEAR_MIN}-{YEAR_MAX}",
        "source_field": "year",
        "description": (
            "Reference year in the internal 1992-2026 window (35 years). 2026 is the "
            "current forecast year; 2026 rows are not observed annual GDP and carry no "
            "strict statistical GDP total in this snapshot."
        ),
    },
    {
        "field_name": "level",
        "data_type": "integer",
        "allowed_values": "0|1|2|3",
        "source_field": "level",
        "description": (
            "Project-integrated geographic level from the upstream 90 crosswalk: 0 = "
            "national/economy; 1-3 = supported subnational levels. Level -1 "
            "(statistical/special/unconfirmed geography) is excluded from this matrix. "
            "Levels are project conventions, not proof of an official administrative hierarchy."
        ),
    },
    {
        "field_name": "coverage_status",
        "data_type": "string enum",
        "allowed_values": "|".join(STATUS_EN.values()),
        "source_field": "缺失/覆盖状态",
        "description": (
            "English categorical summary of the row's coverage flags, derived with the "
            "same priority order as the source coverage matrix builder. Use the boolean fields "
            "for exact logic rather than inferring flags from this label alone."
        ),
    },
    {
        "field_name": "any_record",
        "data_type": "boolean",
        "allowed_values": "true|false",
        "source_field": "有任意值",
        "description": (
            "true if the internal integration long table contains any positive record at "
            "this entity-year-level (levels 0-3)."
        ),
    },
    {
        "field_name": "no_record",
        "data_type": "boolean",
        "allowed_values": "true|false",
        "source_field": "无记录",
        "description": (
            "true if no record exists at this entity-year-level across levels 0-3; "
            "complement of any_record."
        ),
    },
    {
        "field_name": "statistical_gdp_total",
        "data_type": "boolean",
        "allowed_values": "true|false",
        "source_field": "严格统计或汇编GDP总额",
        "description": (
            "true if a strict statistical or compiled GDP total is present under the 93 "
            "status whitelist. Does not assert row-by-row official verification or "
            "complete geographic coverage."
        ),
    },
    {
        "field_name": "derived_gdp_total",
        "data_type": "boolean",
        "allowed_values": "true|false",
        "source_field": "有派生GDP总额",
        "description": (
            "true if an explicitly derived GDP total is present (for example a component "
            "sum or a source-flagged derivation)."
        ),
    },
    {
        "field_name": "mixed_gdp_total",
        "data_type": "boolean",
        "allowed_values": "true|false",
        "source_field": "有混合GDP总额",
        "description": (
            "true if a mixed-source or mixed observation/estimate GDP total is present as "
            "declared by the source/upstream integration."
        ),
    },
    {
        "field_name": "estimated_or_model_gdp_total",
        "data_type": "boolean",
        "allowed_values": "true|false",
        "source_field": "有估计或模型GDP总额",
        "description": (
            "true if an estimated, modeled, interpolated, extrapolated, backcast or proxy "
            "GDP total is present."
        ),
    },
    {
        "field_name": "forecast_gdp_total",
        "data_type": "boolean",
        "allowed_values": "true|false",
        "source_field": "有预测GDP总额",
        "description": (
            "true if a forecast or projection GDP total is present, including current-year "
            "2026 forecasts."
        ),
    },
    {
        "field_name": "statistical_gdp_other_accounting_only",
        "data_type": "boolean",
        "allowed_values": "true|false",
        "source_field": "统计GDP+仅其他核算",
        "description": (
            "true if a strict statistical GDP total exists but no statistical or "
            "traceable-derived complete three-sector triplet exists at this level. "
            "Indicates other accounting/records only; does not imply sector completeness "
            "or additivity."
        ),
    },
    {
        "field_name": "complete_three_sector_statistical",
        "data_type": "boolean",
        "allowed_values": "true|false",
        "source_field": "完整三行业_统计",
        "description": (
            "true if a complete A/I/S GVA triplet exists from the same "
            "source/entity/level/geo/year/price/unit/sector basis and all components are "
            "classified as statistical. Complete triplets are not guaranteed to be "
            "additive to GDP."
        ),
    },
    {
        "field_name": "complete_three_sector_statistical_or_derived",
        "data_type": "boolean",
        "allowed_values": "true|false",
        "source_field": "完整三行业_含可追溯派生",
        "description": (
            "true if a complete A/I/S triplet exists and is statistical or traceably "
            "derived (statistical plus explicit derived). Complete triplets are not "
            "guaranteed to be additive to GDP."
        ),
    },
    {
        "field_name": "statistical_gva_total",
        "data_type": "boolean",
        "allowed_values": "true|false",
        "source_field": "有统计GVA总额",
        "description": (
            "true if a positive statistical GVA total is present. GVA is not GDP and is "
            "not counted as a GDP total."
        ),
    },
    {
        "field_name": "statistical_or_derived_mixed_gva_total",
        "data_type": "boolean",
        "allowed_values": "true|false",
        "source_field": "有统计或明确派生/混合GVA总额",
        "description": (
            "true if a statistical, explicitly derived or mixed GVA total is present. "
            "Includes statistical_gva_total; distinct from a GDP total and from a complete "
            "three-sector triplet."
        ),
    },
    {
        "field_name": "statistical_or_derived_mixed_sector_amount",
        "data_type": "boolean",
        "allowed_values": "true|false",
        "source_field": "有统计或明确派生/混合行业金额",
        "description": (
            "true if any statistical, explicitly derived or mixed sector-level amount is "
            "present, including detailed industry rows. Does not imply a complete "
            "three-sector triplet."
        ),
    },
    {
        "field_name": "model_or_per_capita_only",
        "data_type": "boolean",
        "allowed_values": "true|false",
        "source_field": "仅模型或人均",
        "description": (
            "true if the entity-year-level has no statistical/derived/mixed GDP total, no "
            "statistical/derived/mixed complete three-sector triplet, no positive "
            "statistical/derived/mixed GVA total and no substantive "
            "statistical/traceable-derived/mixed sector amount, but has estimated/model/"
            "forecast or per-capita/per-worker records."
        ),
    },
)

SCOPE_STATEMENT = (
    "Project-level coverage flags over the complete internal research library "
    "(223 baseline statistical entities, 1992-2026, levels 0-3). This scope is the "
    "entire internal research library, not a downloadable subset, and not a complete "
    "jurisdiction census. Contains no monetary values, underlying economic records, "
    "entity names or geographic dictionaries."
)

LIMITATIONS = [
    "Project-level statistics over the complete internal research library; the scope is the entire research library and does not represent coverage of any downloadable subset. Availability of any downloadable asset is governed by Global-RDB-GDP/metadata/distribution.csv and is not implied by this export.",
    "Not a complete jurisdiction census: the 223 baseline statistical entities include territories and other economies and are not 223 sovereign states.",
    "Presence flags only; no monetary values, no underlying economic records, no entity names and no geographic dictionaries are included.",
    "A true flag records presence in the internal catalog; it does not prove official reporting, full geographic coverage, non-overlap of sources, or public data availability.",
    "2026 is the current forecast year, not observed annual GDP.",
    "Per-source table coverage summary is maintained in Global-RDB-GDP/metadata/coverage.csv and is intentionally not duplicated here.",
]


class ExportError(ValueError):
    """Raised when the source matrix or export schema is invalid."""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def source_label(source_path: Path) -> str:
    """Return a portable basename-only source label; never an absolute path."""
    return source_path.name


def parse_bool(value: str, source_column: str, row_number: int) -> bool:
    text = (value or "").strip()
    if text == "是":
        return True
    if text == "否":
        return False
    raise ExportError(
        f"row {row_number}: column {source_column!r} must be '是' or '否', got {value!r}"
    )


def derive_status(flags: dict[str, bool]) -> str:
    """Reproduce the source coverage matrix builder's status priority order."""
    if flags["no_record"]:
        return "no_record"
    if flags["statistical_gdp_total"] and flags["complete_three_sector_statistical"]:
        return "statistical_gdp_and_complete_sector_triplet_statistical"
    if flags["statistical_gdp_total"] and flags["complete_three_sector_statistical_or_derived"]:
        return "statistical_gdp_and_complete_sector_triplet_including_derived"
    if flags["statistical_gdp_total"]:
        return "statistical_gdp_without_complete_sector_triplet"
    if flags["complete_three_sector_statistical"]:
        return "statistical_complete_sector_triplet_only"
    if flags["complete_three_sector_statistical_or_derived"]:
        return "derived_complete_sector_triplet_only"
    if flags["statistical_gva_total"]:
        return "statistical_gva_total_without_gdp_or_complete_sector_triplet"
    if flags["statistical_or_derived_mixed_gva_total"]:
        return "derived_or_mixed_gva_total_without_gdp_or_complete_sector_triplet"
    if flags["statistical_or_derived_mixed_sector_amount"]:
        return "sector_amount_support_without_gdp_or_complete_sector_triplet"
    if flags["model_or_per_capita_only"]:
        return "model_or_per_capita_only"
    if flags["any_record"]:
        return "other_amount_or_non_amount"
    return "no_record"


def validate_invariants(flags: dict[str, bool], entity_key: str, year: int, level: int) -> None:
    where = f"{entity_key} {year} level {level}"
    if flags["no_record"] == flags["any_record"]:
        raise ExportError(f"{where}: no_record must be the complement of any_record")
    if flags["no_record"] and any(
        flags[name] for name in BOOLEAN_NAMES if name not in ("any_record", "no_record")
    ):
        raise ExportError(f"{where}: no_record cannot coexist with other positive flags")
    if flags["statistical_gdp_other_accounting_only"] and (
        not flags["statistical_gdp_total"]
        or flags["complete_three_sector_statistical_or_derived"]
    ):
        raise ExportError(
            f"{where}: statistical_gdp_other_accounting_only requires statistical_gdp_total "
            "and excludes complete_three_sector_statistical_or_derived"
        )
    if flags["statistical_gva_total"] and not flags["statistical_or_derived_mixed_gva_total"]:
        raise ExportError(
            f"{where}: statistical_gva_total requires statistical_or_derived_mixed_gva_total"
        )
    if (
        flags["complete_three_sector_statistical"]
        and not flags["complete_three_sector_statistical_or_derived"]
    ):
        raise ExportError(
            f"{where}: complete_three_sector_statistical requires "
            "complete_three_sector_statistical_or_derived"
        )
    if flags["model_or_per_capita_only"] and any(
        flags[name]
        for name in (
            "statistical_gdp_total",
            "complete_three_sector_statistical",
            "complete_three_sector_statistical_or_derived",
            "statistical_gva_total",
            "statistical_or_derived_mixed_gva_total",
            "statistical_or_derived_mixed_sector_amount",
        )
    ):
        raise ExportError(
            f"{where}: model_or_per_capita_only cannot coexist with statistical GDP, "
            "complete triplet, GVA or sector-amount support flags"
        )


def load_source(source_path: Path) -> tuple[list[dict[str, str]], dict]:
    if not source_path.is_file():
        raise ExportError(f"source file not found: {source_path}")
    raw = source_path.read_bytes()
    source_sha = sha256_bytes(raw)
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ExportError(f"source is not valid UTF-8: {exc}") from exc
    reader = csv.DictReader(io.StringIO(text, newline=""))
    if reader.fieldnames is None:
        raise ExportError("source CSV has no header")
    fields = [name.lstrip("\ufeff") for name in reader.fieldnames]
    if fields != reader.fieldnames:
        reader.fieldnames = fields
    missing = [col for col in REQUIRED_SOURCE_COLUMNS if col not in fields]
    if missing:
        raise ExportError(f"source is missing required columns: {', '.join(missing)}")

    records: list[dict[str, str]] = []
    seen: set[tuple[str, int, int]] = set()
    entity_keys: set[str] = set()
    years: set[int] = set()
    levels: set[int] = set()

    for row_number, row in enumerate(reader, start=2):
        entity_key = (row.get("entity_key") or "").strip()
        if not entity_key:
            raise ExportError(f"row {row_number}: empty entity_key")
        try:
            year = int((row.get("year") or "").strip())
        except ValueError as exc:
            raise ExportError(f"row {row_number}: invalid year {row.get('year')!r}") from exc
        try:
            level = int((row.get("level") or "").strip())
        except ValueError as exc:
            raise ExportError(f"row {row_number}: invalid level {row.get('level')!r}") from exc
        if year < YEAR_MIN or year > YEAR_MAX:
            raise ExportError(f"row {row_number}: year {year} outside {YEAR_MIN}-{YEAR_MAX}")
        if level not in EXPECTED_LEVELS:
            raise ExportError(f"row {row_number}: level {level} outside 0-3")

        key = (entity_key, year, level)
        if key in seen:
            raise ExportError(f"row {row_number}: duplicate entity_key/year/level {key}")
        seen.add(key)
        entity_keys.add(entity_key)
        years.add(year)
        levels.add(level)

        flags: dict[str, bool] = {}
        for out_name, source_column in BOOLEAN_FIELDS:
            flags[out_name] = parse_bool(row.get(source_column), source_column, row_number)
        validate_invariants(flags, entity_key, year, level)

        source_status = (row.get("缺失/覆盖状态") or "").strip()
        if source_status not in STATUS_EN:
            raise ExportError(
                f"row {row_number}: unknown source coverage status {source_status!r}"
            )
        mapped_status = STATUS_EN[source_status]
        derived_status = derive_status(flags)
        if mapped_status != derived_status:
            raise ExportError(
                f"row {row_number}: coverage status {mapped_status!r} disagrees with "
                f"boolean flags (expected {derived_status!r})"
            )

        out_row = {
            "entity_key": entity_key,
            "year": str(year),
            "level": str(level),
            "coverage_status": mapped_status,
        }
        for name in BOOLEAN_NAMES:
            out_row[name] = "true" if flags[name] else "false"
        records.append(out_row)

    if len(records) != EXPECTED_ROWS:
        raise ExportError(
            f"source row count {len(records)} != expected {EXPECTED_ROWS} "
            f"({EXPECTED_ENTITY_COUNT} entities x {len(EXPECTED_YEARS)} years x {len(EXPECTED_LEVELS)} levels)"
        )
    if len(entity_keys) != EXPECTED_ENTITY_COUNT:
        raise ExportError(
            f"entity_key count {len(entity_keys)} != expected {EXPECTED_ENTITY_COUNT}"
        )
    if sorted(years) != list(EXPECTED_YEARS):
        raise ExportError("year set does not match the expected 1992-2026 window")
    if sorted(levels) != list(EXPECTED_LEVELS):
        raise ExportError("level set does not match the expected 0-3 levels")

    expected_keys = {
        (entity_key, year, level)
        for entity_key in entity_keys
        for year in EXPECTED_YEARS
        for level in EXPECTED_LEVELS
    }
    if seen != expected_keys:
        missing_keys = sorted(expected_keys - seen)[:5]
        extra_keys = sorted(seen - expected_keys)[:5]
        raise ExportError(
            f"entity-year-level cell set is incomplete; missing examples={missing_keys}, "
            f"extra examples={extra_keys}"
        )

    records.sort(key=lambda r: (r["entity_key"], int(r["year"]), int(r["level"])))
    meta = {
        "sha256": source_sha,
        "bytes": len(raw),
        "rows": len(records),
        "entity_count": len(entity_keys),
        "year_min": min(years),
        "year_max": max(years),
        "year_count": len(years),
        "levels": sorted(levels),
        "cells": len(seen),
    }
    return records, meta


def _csv_text(header: list[str], rows: list[dict[str, str]]) -> str:
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=header, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue()


def _atomic_write_text(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="")
    tmp.replace(path)


def build_export(
    source_path: Path,
    out_dir: Path,
    expected_source_sha256: str | None = None,
) -> dict:
    source_path = Path(source_path)
    out_dir = Path(out_dir)
    records, source_meta = load_source(source_path)
    if expected_source_sha256 and source_meta["sha256"] != expected_source_sha256.lower():
        raise ExportError(
            f"source sha256 {source_meta['sha256']} != expected {expected_source_sha256}"
        )

    csv_text = _csv_text(list(OUTPUT_COLUMNS), records)
    csv_bytes = csv_text.encode("utf-8")

    dict_header = ["field_name", "data_type", "allowed_values", "source_field", "description"]
    dict_text = _csv_text(dict_header, [dict(row) for row in DICTIONARY_ROWS])
    dict_bytes = dict_text.encode("utf-8")

    status_counts = Counter(row["coverage_status"] for row in records)
    flag_counts = {
        name: {
            "true": sum(1 for row in records if row[name] == "true"),
            "false": sum(1 for row in records if row[name] == "false"),
        }
        for name in BOOLEAN_NAMES
    }

    manifest = {
        "schema_version": SCHEMA_VERSION,
        "dataset": "Global-RDB-GDP project-level entity-year-level coverage flags",
        "scope_statement": SCOPE_STATEMENT,
        "source": {
            "path": source_label(source_path),
            "sha256": source_meta["sha256"],
            "bytes": source_meta["bytes"],
            "rows": source_meta["rows"],
            "snapshot_context": "Derived from the internal entity-year-level coverage matrix built on the project integration release (final level/entity_key; snapshot build_id formal_final_20261215_v2).",
        },
        "output": {
            "file": EXPORT_FILENAME,
            "sha256": sha256_bytes(csv_bytes),
            "bytes": len(csv_bytes),
            "rows": len(records),
            "columns": list(OUTPUT_COLUMNS),
        },
        "dictionary": {
            "file": DICTIONARY_FILENAME,
            "sha256": sha256_bytes(dict_bytes),
            "bytes": len(dict_bytes),
            "rows": len(DICTIONARY_ROWS),
        },
        "dimensions": {
            "entity_count": source_meta["entity_count"],
            "year_min": source_meta["year_min"],
            "year_max": source_meta["year_max"],
            "year_count": source_meta["year_count"],
            "levels": source_meta["levels"],
            "expected_entity_year_level_cells": EXPECTED_ROWS,
            "actual_entity_year_level_cells": source_meta["cells"],
        },
        "flag_counts": flag_counts,
        "status_counts": {key: status_counts[key] for key in sorted(status_counts)},
        "omitted_source_fields": [
            {
                "field": "iso3",
                "reason": "Redundant code; entity_key is retained. No name/geography dictionary is republished.",
            },
            {
                "field": "name_en",
                "reason": "Entity display name omitted; no name table is republished.",
            },
            {
                "field": "GVA总额支撑来源",
                "reason": "Internal source-support string list omitted; boolean support flags are retained instead.",
            },
            {
                "field": "行业金额支撑来源",
                "reason": "Internal source-support string list omitted; boolean support flags are retained instead.",
            },
        ],
        "related_references": {
            "source_table_coverage_summary": "Global-RDB-GDP/metadata/coverage.csv",
            "note": "Per-source table coverage summary is intentionally not duplicated in this export. That file is one row per table_id/source; this export is one row per entity_key x year x level.",
            "rights": "Global-RDB-GDP/DATA_LICENSES.md; Global-RDB-GDP/docs/sources.md; Global-RDB-GDP/metadata/sources.csv",
            "distribution_manifest": "Global-RDB-GDP/metadata/distribution.csv (authoritative for available downloads; not implied by this export)",
        },
        "rights": {
            "registration": {
                "scope": "project_generated_material",
                "source_id": "PROJECT_COVERAGE_FLAGS",
                "decision": "allow",
                "external_license": "none",
                "unified_project_license": "not selected",
                "note": "Self-authored project-generated boolean coverage summary. The allow decision is not a third-party data licence, does not claim a third-party licence grant, and does not imply provider endorsement.",
            },
            "license_status": "No unified project license has been selected for this export or for the Global-RDB-GDP repository code. No license is granted by this package; this export is self-authored project-generated material with no external license.",
            "third_party_terms": "Third-party source terms remain in force for the underlying sources and vary by source (including attribution, conditional, pending-review, restricted and redistribution-prohibited terms). This export is a factual boolean summary, not a third-party data licence grant and not an endorsement of any provider. See Global-RDB-GDP/DATA_LICENSES.md, Global-RDB-GDP/docs/sources.md and Global-RDB-GDP/metadata/sources.csv.",
            "redistribution_status": "Registered project-generated material (project_generated_material, decision allow) for project distribution packaging; no external licence. Availability of any downloadable asset is governed by the actual distribution manifest Global-RDB-GDP/metadata/distribution.csv; consult that manifest. This export is not itself a download release, and any public release or website use requires separate rights review. Do not claim a third-party licence grant or provider endorsement.",
            "website": "No website is built or deployed by this package.",
        },
        "limitations": LIMITATIONS,
    }
    manifest_bytes = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")

    out_dir.mkdir(parents=True, exist_ok=True)
    _atomic_write_text(out_dir / EXPORT_FILENAME, csv_text)
    _atomic_write_text(out_dir / DICTIONARY_FILENAME, dict_text)
    _atomic_write_text(out_dir / MANIFEST_FILENAME, manifest_bytes.decode("utf-8"))
    return manifest


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, OSError):
            pass
    parser = argparse.ArgumentParser(
        description="Build the amount-free entity-year-level coverage flag export."
    )
    parser.add_argument("--source", required=True, help="input 08 coverage matrix CSV")
    parser.add_argument("--out-dir", required=True, help="output directory")
    parser.add_argument(
        "--expected-source-sha256",
        default=None,
        help="optional expected SHA256 for the source CSV",
    )
    parser.add_argument("--quiet", action="store_true", help="suppress summary JSON")
    args = parser.parse_args(argv)
    try:
        manifest = build_export(
            Path(args.source),
            Path(args.out_dir),
            expected_source_sha256=args.expected_source_sha256,
        )
    except ExportError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if not args.quiet:
        summary = {
            "output": str(Path(args.out_dir) / EXPORT_FILENAME),
            "rows": manifest["output"]["rows"],
            "source_sha256": manifest["source"]["sha256"],
            "output_sha256": manifest["output"]["sha256"],
            "cells": manifest["dimensions"]["actual_entity_year_level_cells"],
            "dictionary": str(Path(args.out_dir) / DICTIONARY_FILENAME),
            "manifest": str(Path(args.out_dir) / MANIFEST_FILENAME),
        }
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
