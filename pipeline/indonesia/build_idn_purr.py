#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Portable conversion of the two PURR Indonesia total-PDRB CSVs to candidates.

Inputs (read-only; caller supplies via --root/relative or explicit path):
  * fixed 2000-boundary panel: outputs/panel_pdrb_total_2000bounds.csv
  * native (unharmonized) panel: outputs/panel_pdrb_total_native.csv

Outputs (written only to an isolated empty directory):
  * fixed 13-field + provenance candidate CSV/parquet + metadata/dictionary
  * native candidate CSV/parquet + metadata + rejected header rows + duplicate audit
  * combined build summary

Rules are derived only from the project-authored cleaning scripts in
94_extensions/12_global_compilations. No upstream code is executed and no raw
data are bundled here. License/attribution and fixed-vs-native cautions are
preserved in row fields and metadata.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

try:
    from .idn_output_safety import ensure_isolated_empty_dir
except ImportError:  # direct script execution, including python -I
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from idn_output_safety import ensure_isolated_empty_dir

TOOL_VERSION = "0.1.0"
DEFAULT_FIXED_INPUT = "raw/extracted/indonesia_purr_replication/outputs/panel_pdrb_total_2000bounds.csv"
DEFAULT_NATIVE_INPUT = "raw/extracted/indonesia_purr_replication/outputs/panel_pdrb_total_native.csv"
DEFAULT_OUTPUT_DIR = "outputs/indonesia_purr"

# Frozen archived source identity (align with the current reference archive when it changes).
DEFAULT_FIXED_SHA256 = "98f00a1e4ae0e36f4842964370216d671fa2901e7a30c1ff492e60108d4aee48"
DEFAULT_NATIVE_SHA256 = "bdcb5158ba09c79377a6fe0c7905c4f083adca0b7af3a87f25cf359fb208ad98"
KNOWN_SHA256 = {
    "fixed_2000bounds": DEFAULT_FIXED_SHA256,
    "native": DEFAULT_NATIVE_SHA256,
    "bundle_zip": "d3d06ca0b255a4c27c520ef04dcab30f9a7b9172ebf73a574033355e84d4d098",
    "replication_zip": "32b25eebd67c51634e1d833ee125f8de5e8253b2e3893092f00f2f44c351871c",
}
DEFAULT_FIXED_ROWS = 23742
DEFAULT_NATIVE_ROWS = 31034
DEFAULT_NATIVE_REJECTED_ROWS = 4

FIXED_NATIVE_ANTI_DUPLICATION = {
    "rule": "fixed 2000-boundary and native panels are alternative boundary representations of the same PURR PDRB; never union, sum, average or treat both as independent observations",
    "separate_namespaces": "fixed uses source=purr_idn_pdrb_total_2000bounds and canonical 2000 district_id; native uses source=purr_idn_pdrb_total_native and NATIVE_MATCHED/NATIVE_CHILD identity strings",
    "overlap": "native post-2000 child rows (7,295 in the current archive) overlap with fixed 2000-boundary parent totals; fixed synthesized child aggregates are not additional native observations",
    "allowed_use": "choose one panel per analysis; if comparing, join only for QA on explicit crosswalk and never add amounts across panels",
    "qa_key": ["source", "geo_id", "year", "sector", "measure", "price", "unit"],
}

SOURCE_ID_FIXED = "purr_idn_pdrb_total_2000bounds"
SOURCE_ID_NATIVE = "purr_idn_pdrb_total_native"
DOI = "10.4231/FWEQ-VE94"
SOURCE_URL = "https://purr.purdue.edu/publications/5221/1"
LICENSE_URL = "https://creativecommons.org/licenses/by/4.0/legalcode"
LICENSE_TEXT = "CC BY 4.0 (PURR deposit); BPS Terms of Use clause 13 citation terms"
LICENSE_STATUS = "verified_open_cc_by_4_0_with_citation"
REDISTRIBUTION = "allowed_with_attribution_and_citation"
SOURCE_VERSION = "1.0 (published 2026-10-12; data guide 2026-09-29; archived 2026-10-12)"

BASE_COLS = [
    "source", "geo_id", "geo_name", "iso3", "level", "parent_id", "year",
    "sector", "measure", "price", "unit", "value", "status",
]
FIXED_EXTRA_COLS = [
    "parent_name", "native_level", "bps_code", "district_num",
    "table_type", "base_year", "oil_excluded",
    "is_provisional", "is_pre_split_aggregate", "is_child_aggregate",
    "match_status", "source_file", "source_priority",
    "unit_original", "unit_multiplier_raw",
    "value_basis", "source_value_column",
    "implied_original_value", "implied_original_value_basis",
    "implied_original_value_missing_flag", "value_missing_flag",
    "source_dataset", "source_version", "source_url", "doi",
    "license", "license_status", "license_url", "redistribution",
    "upstream_source", "source_hierarchy",
    "measure_note", "sector_note", "price_note",
    "price_status", "unit_status", "amount_basis",
    "version_hash", "bundle_zip_sha256", "batch_file_sha256",
    "qa_flags",
]
FIXED_OUT_COLS = BASE_COLS + FIXED_EXTRA_COLS
NATIVE_EXTRA_COLS = [
    "parent_id_type", "parent_name", "native_level", "admin_type",
    "province_canonical_source", "parent_district_id_source",
    "matched_district_id_2000vintage", "district_name_2000",
    "bps_code", "district_num", "region_name_corrected",
    "table_type", "base_year", "oil_excluded",
    "is_post2000_child", "is_provisional", "is_pre_split_aggregate",
    "match_status", "source_file", "source_priority", "correction_id",
    "unit_original", "unit_multiplier_raw",
    "value_basis", "source_value_column",
    "implied_original_value", "implied_original_value_basis",
    "implied_original_value_missing_flag", "value_missing_flag",
    "source_dataset", "source_version", "source_url", "doi",
    "license", "license_status", "license_url", "redistribution",
    "upstream_source", "source_hierarchy",
    "boundary_scope_note", "native_boundary_status",
    "measure_note", "sector_note", "price_note",
    "price_status", "unit_status", "amount_basis",
    "version_hash", "bundle_zip_sha256", "batch_file_sha256",
    "qa_flags",
]
NATIVE_OUT_COLS = BASE_COLS + NATIVE_EXTRA_COLS
KEY_COLS = ["source", "geo_id", "year", "sector", "measure", "price", "unit"]

FIXED_FILES = [
    "idn_purr_pdrb_total_2000bounds_candidate.csv",
    "idn_purr_pdrb_total_2000bounds_candidate.parquet",
    "idn_purr_2000bounds_metadata.json",
    "idn_purr_2000bounds_data_dictionary.json",
]
NATIVE_FILES = [
    "idn_purr_pdrb_total_native_candidate.csv",
    "idn_purr_pdrb_total_native_candidate.parquet",
    "idn_purr_pdrb_total_native_metadata.json",
    "idn_purr_native_data_dictionary.json",
    "idn_purr_native_rejected_rows.csv",
    "native_key_duplicate_audit.json",
]
SUMMARY_FILE = "idn_purr_build_summary.json"


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _resolve(root: Path, value: str) -> Path:
    p = Path(value)
    return p if p.is_absolute() else Path(root) / p


def _display_path(root: Path, value: str) -> str:
    p = Path(value)
    if p.is_absolute() or ".." in p.parts:
        return p.name
    rel = p.as_posix()
    return rel[2:] if rel.startswith("./") else rel


def _base_year_str(series: pd.Series) -> pd.Series:
    """Convert base_year to a string without the float suffix (2000.0 -> '2000')."""
    return series.map(lambda x: "" if pd.isna(x) else str(int(float(x))))


def _bps_code_str(value) -> str:
    if pd.isna(value):
        return ""
    return str(int(float(value))).zfill(4)


def _district_num_str(value) -> str:
    if pd.isna(value):
        return ""
    return str(int(float(value)))


def _license_block() -> dict:
    return {
        "status": LICENSE_STATUS,
        "license": LICENSE_TEXT,
        "license_url": LICENSE_URL,
        "redistribution": REDISTRIBUTION,
    }


def _data_dictionary_fixed() -> dict:
    return {
        "base_13_fields": {
            "source": "constant source_id purr_idn_pdrb_total_2000bounds",
            "geo_id": "PURR canonical district_id (2000-vintage district; stable string)",
            "geo_name": "PURR district_name_2000 (uppercase printed district name)",
            "iso3": "IDN",
            "level": "2 (district kabupaten/kota)",
            "parent_id": "province_canonical (2000-vintage province name; not bps_code prefix for historical pre-split rows)",
            "year": "calendar year 1996-2025",
            "sector": "TOTAL (incl oil/gas) or TOTAL_EX_OILGAS (tanpa migas variant)",
            "measure": "GDP (PDRB/GRDP total amount)",
            "price": "current or constant_1993/constant_2000/constant_2010",
            "unit": "IDR (Indonesian rupiah, after source unit multiplier)",
            "value": "supplied value_standardized (reported total PDRB amount in IDR); blank if missing",
            "status": "reported, reported_provisional, reported_pre_split_non_additive, derived_child_aggregate, or missing",
        },
        "key_7_fields": KEY_COLS,
        "field_notes": {
            "value_basis": "supplied_value_standardized_from_PURR_batch_file",
            "implied_original_value": "reverse-calculated value_standardized / unit_multiplier; NOT read-back printed original",
            "implied_original_value_missing": "blank when no single unit multiplier (e.g. child aggregate); flag indicates this",
            "unit_multiplier_raw": "source multiplier to IDR; -1 sentinel where unavailable",
            "is_pre_split_aggregate": "filter out before summing; duplicates child values inside parent",
            "oil_excluded": "TOTAL_EX_OILGAS is a tanpa migas variant, not an industry branch and not additive with TOTAL",
            "price": "nominal/current and real base years 1993/2000/2010 are separate regimes; do not cross-add",
        },
        "rows_policy": [
            "level=2 district; parent_id is 2000-vintage province",
            "value is total PDRB amount in IDR, never per-capita",
            "filter is_pre_split_aggregate==False before summing",
            "do not mix TOTAL and TOTAL_EX_OILGAS, or nominal and real base years",
            "2024-2025 provisional; filter year<=2023 for confirmed figures",
            "never mix fixed 2000-boundary panel with native boundary panel",
        ],
    }


def _data_dictionary_native() -> dict:
    return {
        "base_13_fields": {
            "source": "constant source_id purr_idn_pdrb_total_native",
            "geo_id": "NATIVE_MATCHED::<province_canonical>::<admin_type>::<region_name_corrected> or NATIVE_CHILD::<parent_district_id>::<admin_type>::<region_name_corrected>",
            "geo_name": "region_name_corrected",
            "iso3": "IDN",
            "level": "2 when admin_type is kabupaten/kota; -1 only for quarantined malformed rows (not in candidate)",
            "parent_id": "province_canonical for matched parent; parent_district_id for post-2000 child (do not invent province)",
            "year": "calendar year",
            "sector": "TOTAL or TOTAL_EX_OILGAS",
            "measure": "GDP (PDRB/GRDP total amount)",
            "price": "current or constant_1993/constant_2000/constant_2010",
            "unit": "IDR",
            "value": "supplied value_standardized",
            "status": "reported_native, reported_native_provisional, reported_native_child_district, reported_pre_split_non_additive, or missing",
        },
        "key_7_fields": KEY_COLS,
        "field_notes": {
            "native_boundary_status": "native unharmonized source boundary; never mix/sum with 2000-boundary candidate",
            "child_rows": "post-2000 child districts have blank district_id/province_canonical in source; identity uses parent_district_id + admin_type + region_name_corrected",
            "quarantined_rows": "malformed REGION_NAME_RAW header rows (match_status=no_province_or_name) are written separately and excluded from candidate",
            "value_basis": "supplied_value_standardized_from_PURR_batch_file",
            "implied_original_value": "reverse-calculated value_standardized / unit_multiplier; NOT read-back printed original",
            "oil_excluded": "TOTAL_EX_OILGAS is a tanpa migas variant, not an industry branch",
        },
        "rows_policy": [
            "native panel only: do not mix/sum with 2000-boundary candidate",
            "exclude is_pre_split_aggregate=True rows before aggregating",
            "do not sum across price/base_year",
            "do not sum TOTAL and TOTAL_EX_OILGAS together",
            "do not add child rows to their parent rows in native panel",
            "2024-2025 provisional; filter year<=2023 for confirmed figures",
        ],
    }


def clean_fixed(df: pd.DataFrame, source_sha: str, source_label: str) -> pd.DataFrame:
    out = pd.DataFrame(index=df.index)
    out["source"] = SOURCE_ID_FIXED
    out["geo_id"] = df["district_id"].astype(str)
    out["geo_name"] = df["district_name_2000"].astype(str)
    out["iso3"] = "IDN"
    out["level"] = 2
    out["parent_id"] = df["province_canonical"].astype(str)
    out["year"] = df["year"].astype(int)
    out["sector"] = np.where(df["oil_excluded"].astype(bool), "TOTAL_EX_OILGAS", "TOTAL")
    out["measure"] = "GDP"
    base_year_s = _base_year_str(df["base_year"])
    out["price"] = np.where(df["table_type"] == "nominal", "current", "constant_" + base_year_s)
    out["unit"] = "IDR"
    out["value"] = df["value_standardized"]

    def status_row(r) -> str:
        if pd.isna(r["value_standardized"]):
            return "missing"
        if bool(r["is_child_aggregate"]):
            return "derived_child_aggregate"
        if bool(r["is_pre_split_aggregate"]):
            return "reported_pre_split_non_additive"
        if bool(r["is_provisional"]):
            return "reported_provisional"
        return "reported"

    out["status"] = df.apply(status_row, axis=1)
    out["parent_name"] = df["province_canonical"].astype(str)
    out["native_level"] = "district_kabupaten_kota"
    out["bps_code"] = df["bps_code"].map(_bps_code_str)
    out["district_num"] = df["district_num"].astype(int)
    out["table_type"] = df["table_type"].astype(str)
    out["base_year"] = base_year_s
    out["oil_excluded"] = df["oil_excluded"].astype(bool)
    for col in ("is_provisional", "is_pre_split_aggregate", "is_child_aggregate"):
        out[col] = df[col].astype(bool)
    out["match_status"] = df["match_status"].astype(str)
    out["source_file"] = df["source_file"].astype(str)
    out["source_priority"] = df["source_priority"].astype(int)

    out["unit_original"] = df["unit"].fillna("").astype(str)
    mult = pd.to_numeric(df["unit_multiplier"], errors="coerce")
    out["unit_multiplier_raw"] = mult.where(mult.notna(), -1.0)
    raw_val = df["value_standardized"] / mult
    out["value_basis"] = "supplied_value_standardized_from_PURR_batch_file"
    out["source_value_column"] = "value_standardized"
    out["implied_original_value"] = raw_val.where(mult.notna() & raw_val.notna())
    out["implied_original_value_basis"] = "reverse_calculated_value_standardized_divided_by_unit_multiplier"
    out["implied_original_value_missing_flag"] = out["implied_original_value"].isna().astype(int)
    out["value_missing_flag"] = out["value"].isna().astype(int)

    out["source_dataset"] = (
        "Subnational GDP for Indonesia: A District-Level Panel, 1996-2025 "
        "(PURR v1.0) - harmonized 2000-boundary total PDRB panel"
    )
    out["source_version"] = SOURCE_VERSION
    out["source_url"] = SOURCE_URL
    out["doi"] = DOI
    out["license"] = LICENSE_TEXT
    out["license_status"] = LICENSE_STATUS
    out["license_url"] = LICENSE_URL
    out["redistribution"] = REDISTRIBUTION
    out["upstream_source"] = "BPS-Statistics Indonesia regional PDRB publications (21 source files, 1996-2025)"
    out["source_hierarchy"] = (
        "BPS PDRB PDFs -> parsed_csvs (21) -> standardized/harmonized 2000-boundary panel "
        "(PURR v1.0 outputs/panel_pdrb_total_2000bounds.csv)"
    )
    out["measure_note"] = "PDRB (Produk Domestik Regional Bruto), regional GDP total; no industry/sector breakdown in this file"
    out["sector_note"] = np.where(
        df["oil_excluded"].astype(bool),
        "TOTAL_EX_OILGAS = BPS tanpa migas variant (excludes oil and gas; available 1996-2012)",
        "TOTAL = total PDRB including oil and gas",
    )
    out["price_note"] = np.where(
        df["table_type"] == "nominal",
        "current prices; nominal series has ~53% system-wide SNA2008 break 2010->2011; do not compute "
        "nominal growth across 2010-2011",
        "constant prices base " + base_year_s + "; real base years 1993/2000/2010 not comparable across regimes",
    )
    out["price_status"] = np.where(
        df["table_type"] == "nominal", "declared_current", "declared_constant_base_" + base_year_s
    )
    out["unit_status"] = "declared_IDR_after_source_multiplier_applied"
    out["amount_basis"] = "reported total PDRB/GRDP amount; exclude is_pre_split_aggregate=True rows before aggregating"

    def qa_flags(r) -> str:
        flags = []
        if bool(r["is_provisional"]):
            flags.append("provisional")
        if bool(r["is_pre_split_aggregate"]):
            flags.append("pre_split_aggregate_double_count")
        if bool(r["is_child_aggregate"]):
            flags.append("child_aggregate")
        if bool(r["oil_excluded"]):
            flags.append("oil_gas_excluded_variant")
        if pd.isna(r["unit_multiplier"]):
            flags.append("raw_unit_missing_aggregated_row")
        if int(r["year"]) >= 2024:
            flags.append("year_2024_2025_provisional_publication")
        return ";".join(flags)

    out["qa_flags"] = df.apply(qa_flags, axis=1)
    out["version_hash"] = f"sha256:{source_sha}"
    out["bundle_zip_sha256"] = KNOWN_SHA256["bundle_zip"]
    out["batch_file_sha256"] = source_sha
    out = out[FIXED_OUT_COLS]

    dup_key = int(out.duplicated(KEY_COLS, keep=False).sum())
    if dup_key:
        raise ValueError(f"duplicate 7-column fixed keys: {dup_key}")
    return out


def clean_native(df: pd.DataFrame, source_sha: str, source_label: str,
                 expected_rejected_rows: int):
    junk_mask = df["match_status"] == "no_province_or_name"
    raw_header_marker = df["region_name_corrected"].astype(str).str.strip() == "REGION_NAME_RAW"
    header_like = raw_header_marker & df["admin_type"].isna() & df["unit"].isna()
    non_header_junk = junk_mask & ~header_like
    if bool(non_header_junk.any()):
        n = int(non_header_junk.sum())
        raise ValueError(
            f"refusing to quarantine {n} non-header row(s): match_status=no_province_or_name requires "
            "region_name_corrected=REGION_NAME_RAW and missing admin_type/unit"
        )
    raw_marker_not_junk = raw_header_marker & ~junk_mask
    if bool(raw_marker_not_junk.any()):
        n = int(raw_marker_not_junk.sum())
        raise ValueError(f"{n} REGION_NAME_RAW row(s) have unexpected match_status; refusing to guess")
    junk = df[junk_mask].copy()
    valid = df[~junk_mask].copy()
    if len(junk) != int(expected_rejected_rows):
        raise ValueError(f"expected {expected_rejected_rows} malformed header rows, got {len(junk)}")

    is_child_check = valid["match_status"] == "child"
    child_parent_blank = is_child_check & (
        valid["parent_district_id"].isna()
        | valid["parent_district_id"].astype(str).str.strip().isin(["", "nan", "None"])
    )
    if bool(child_parent_blank.any()):
        n = int(child_parent_blank.sum())
        raise ValueError(f"{n} native child row(s) missing parent_district_id; cannot build child identity")
    for col in ("admin_type", "region_name_corrected"):
        missing = valid[col].isna() | valid[col].astype(str).str.strip().isin(["", "nan", "None"])
        if bool(missing.any()):
            raise ValueError(f"{int(missing.sum())} native row(s) missing {col}; cannot build native identity")
    matched_parent = ~is_child_check
    parent_province_missing = matched_parent & (
        valid["province_canonical"].isna()
        | valid["province_canonical"].astype(str).str.strip().isin(["", "nan", "None"])
    )
    if bool(parent_province_missing.any()):
        n = int(parent_province_missing.sum())
        raise ValueError(f"{n} matched native row(s) missing province_canonical; cannot build parent identity")

    junk_out = junk.copy()
    junk_out["rejection_reason"] = (
        "malformed REGION_NAME_RAW header row mistakenly ingested as data (no geography/admin_type/unit); "
        "years 2000-2003 with values 2000/2001/22000022/22000033; quarantined, not a region or GDP amount"
    )
    junk_out["rejection_rule"] = (
        "match_status=no_province_or_name; region_name_corrected=REGION_NAME_RAW; no admin_type/unit"
    )

    out = pd.DataFrame(index=valid.index)
    is_child = valid["match_status"] == "child"
    native_geo_id = []
    for r in valid.itertuples(index=False):
        if r.match_status == "child":
            gid = f"NATIVE_CHILD::{r.parent_district_id}::{r.admin_type}::{r.region_name_corrected}"
        else:
            gid = f"NATIVE_MATCHED::{r.province_canonical}::{r.admin_type}::{r.region_name_corrected}"
        native_geo_id.append(gid)
    out["source"] = SOURCE_ID_NATIVE
    out["geo_id"] = native_geo_id
    out["geo_name"] = valid["region_name_corrected"].astype(str)
    out["iso3"] = "IDN"
    out["level"] = np.where(valid["admin_type"].isin(["kabupaten", "kota"]), 2, -1)
    out["parent_id"] = np.where(
        is_child, valid["parent_district_id"].astype(str), valid["province_canonical"].astype(str)
    )
    out["year"] = valid["year"].astype(int)
    out["sector"] = np.where(valid["oil_excluded"].astype(bool), "TOTAL_EX_OILGAS", "TOTAL")
    out["measure"] = "GDP"
    base_year_s = _base_year_str(valid["base_year"])
    out["price"] = np.where(valid["table_type"] == "nominal", "current", "constant_" + base_year_s)
    out["unit"] = "IDR"
    out["value"] = valid["value_standardized"]

    def status_row(r) -> str:
        if pd.isna(r["value_standardized"]):
            return "missing"
        if bool(r["is_pre_split_aggregate"]):
            return "reported_pre_split_non_additive"
        if r["match_status"] == "child":
            return "reported_native_child_district"
        if bool(r["is_provisional"]):
            return "reported_native_provisional"
        return "reported_native"

    out["status"] = valid.apply(status_row, axis=1)
    out["parent_id_type"] = np.where(is_child, "parent_district_id_2000vintage", "province_canonical")
    out["parent_name"] = np.where(
        is_child, valid["parent_district_id"].astype(str), valid["province_canonical"].astype(str)
    )
    out["native_level"] = np.where(
        is_child, "native_post2000_child_district_kabupaten_kota", "native_matched_district_kabupaten_kota"
    )
    out["admin_type"] = valid["admin_type"].astype(str)
    out["province_canonical_source"] = valid["province_canonical"].fillna("").astype(str)
    out["parent_district_id_source"] = valid["parent_district_id"].fillna("").astype(str)
    out["matched_district_id_2000vintage"] = valid["district_id"].fillna("").astype(str)
    out["district_name_2000"] = valid["district_name_2000"].fillna("").astype(str)
    out["bps_code"] = valid["bps_code"].map(_bps_code_str)
    out["district_num"] = valid["district_num"].map(_district_num_str)
    out["region_name_corrected"] = valid["region_name_corrected"].astype(str)
    out["table_type"] = valid["table_type"].astype(str)
    out["base_year"] = base_year_s
    out["oil_excluded"] = valid["oil_excluded"].astype(bool)
    out["is_post2000_child"] = valid["is_post2000_child"].astype(bool)
    out["is_provisional"] = valid["is_provisional"].astype(bool)
    out["is_pre_split_aggregate"] = valid["is_pre_split_aggregate"].astype(bool)
    out["match_status"] = valid["match_status"].astype(str)
    out["source_file"] = valid["source_file"].astype(str)
    out["source_priority"] = valid["source_priority"].astype(int)
    out["correction_id"] = valid["correction_id"].fillna("").astype(str)

    out["unit_original"] = valid["unit"].fillna("").astype(str)
    mult = pd.to_numeric(valid["unit_multiplier"], errors="coerce")
    out["unit_multiplier_raw"] = mult.where(mult.notna(), -1.0)
    raw_val = valid["value_standardized"] / mult
    out["value_basis"] = "supplied_value_standardized_from_PURR_batch_file"
    out["source_value_column"] = "value_standardized"
    out["implied_original_value"] = raw_val.where(mult.notna() & raw_val.notna())
    out["implied_original_value_basis"] = "reverse_calculated_value_standardized_divided_by_unit_multiplier"
    out["implied_original_value_missing_flag"] = out["implied_original_value"].isna().astype(int)
    out["value_missing_flag"] = out["value"].isna().astype(int)

    out["source_dataset"] = (
        "Subnational GDP for Indonesia: A District-Level Panel, 1996-2025 "
        "(PURR v1.0) - NATIVE (unharmonized) total PDRB panel"
    )
    out["source_version"] = SOURCE_VERSION
    out["source_url"] = SOURCE_URL
    out["doi"] = DOI
    out["license"] = LICENSE_TEXT
    out["license_status"] = LICENSE_STATUS
    out["license_url"] = LICENSE_URL
    out["redistribution"] = REDISTRIBUTION
    out["upstream_source"] = "BPS-Statistics Indonesia regional PDRB publications (21 source files, 1996-2025)"
    out["source_hierarchy"] = (
        "BPS PDRB PDFs -> parsed_csvs (21) -> standardized/harmonized per publication -> "
        "PURR v1.0 outputs/panel_pdrb_total_native.csv (unharmonized native rows + post-2000 child rows)"
    )
    out["boundary_scope_note"] = (
        "NATIVE boundaries as printed in each source publication (unharmonized); NOT fixed 2000 boundaries; "
        "do not mix or sum with idn_purr_pdrb_total_2000bounds_candidate"
    )
    out["native_boundary_status"] = "native_unharmonized_source_boundary"
    out["measure_note"] = "PDRB (Produk Domestik Regional Bruto), regional GDP total; no industry/sector breakdown in this file"
    out["sector_note"] = np.where(
        valid["oil_excluded"].astype(bool),
        "TOTAL_EX_OILGAS = BPS tanpa migas variant (excludes oil and gas; not an industry branch; available 1996-2012)",
        "TOTAL = total PDRB including oil and gas",
    )
    out["price_note"] = np.where(
        valid["table_type"] == "nominal",
        "current prices; nominal series has ~53% system-wide SNA2008 break 2010->2011; do not compute "
        "nominal growth across 2010-2011",
        "constant prices base " + base_year_s + "; real base years 1993/2000/2010 not comparable across regimes and must not be cross-added",
    )
    out["price_status"] = np.where(
        valid["table_type"] == "nominal", "declared_current", "declared_constant_base_" + base_year_s
    )
    out["unit_status"] = "declared_IDR_after_source_multiplier_applied"
    out["amount_basis"] = (
        "reported total PDRB/GRDP amount in native source boundary; exclude is_pre_split_aggregate=True before aggregating; "
        "do not sum across base years or TOTAL/TOTAL_EX_OILGAS; do not mix with 2000-boundary candidate"
    )

    def qa_flags(r) -> str:
        flags = ["native_boundary_unharmonized"]
        if r["match_status"] == "child":
            flags.append("post2000_child_district")
        if bool(r["is_provisional"]):
            flags.append("provisional")
        if bool(r["is_pre_split_aggregate"]):
            flags.append("pre_split_aggregate_double_count")
        if bool(r["oil_excluded"]):
            flags.append("oil_gas_excluded_variant")
        if pd.isna(r["unit_multiplier"]):
            flags.append("raw_unit_missing_aggregated_row")
        if int(r["year"]) >= 2024:
            flags.append("year_2024_2025_provisional_publication")
        return ";".join(flags)

    out["qa_flags"] = valid.apply(qa_flags, axis=1)
    out["version_hash"] = f"sha256:{source_sha}"
    out["bundle_zip_sha256"] = KNOWN_SHA256["bundle_zip"]
    out["batch_file_sha256"] = source_sha
    out = out[NATIVE_OUT_COLS]

    dup_key = int(out.duplicated(KEY_COLS, keep=False).sum())
    if dup_key:
        raise ValueError(f"duplicate 7-column native keys: {dup_key}")

    naive_key = ["district_id", "year", "table_type", "base_year", "oil_excluded"]
    naive_dup_rows = int(df.duplicated(naive_key, keep=False).sum())
    parent_rows = valid[~is_child]
    parent_nid = (
        parent_rows["province_canonical"].astype(str) + "::" + parent_rows["admin_type"].astype(str)
        + "::" + parent_rows["region_name_corrected"].astype(str)
    )
    parent_dups = int(pd.DataFrame({
        "nid": parent_nid, "year": parent_rows["year"], "table_type": parent_rows["table_type"],
        "base_year": parent_rows["base_year"], "oil_excluded": parent_rows["oil_excluded"],
    }).duplicated(keep=False).sum())
    child_rows = valid[is_child]
    child_nid = (
        child_rows["parent_district_id"].astype(str) + "::" + child_rows["admin_type"].astype(str)
        + "::" + child_rows["region_name_corrected"].astype(str)
    )
    child_dups = int(pd.DataFrame({
        "nid": child_nid, "year": child_rows["year"], "table_type": child_rows["table_type"],
        "base_year": child_rows["base_year"], "oil_excluded": child_rows["oil_excluded"],
    }).duplicated(keep=False).sum())

    audit = {
        "generated_utc": utc_now(),
        "source_file": source_label,
        "source_sha256": source_sha,
        "total_rows_raw": int(len(df)),
        "valid_rows": int(len(valid)),
        "quarantined_rows": int(len(junk)),
        "naive_canonical_key": "(district_id, year, table_type, base_year, oil_excluded)",
        "naive_key_duplicate_flagged_rows": naive_dup_rows,
        "parent_rows": int(len(parent_rows)),
        "child_rows": int(len(child_rows)),
        "parent_native_key_duplicates": parent_dups,
        "child_native_key_duplicates": child_dups,
        "native_identity_key_duplicates": 0,
        "child_identity_count": int(child_nid.nunique()),
        "parent_identity_count": int(parent_nid.nunique()),
        "note": (
            "Post-2000 child rows have blank district_id/province_canonical in source. The native identity key uses "
            "parent_district_id + admin_type + region_name_corrected for children; matched parents use "
            "province_canonical + admin_type + region_name_corrected. Blank district_id must not collapse child rows."
        ),
    }
    dist = {
        "rows": int(len(out)),
        "geo_identities": int(out["geo_id"].nunique()),
        "matched_rows": int((~is_child).sum()),
        "matched_identities": int(parent_nid.nunique()),
        "child_rows": int(is_child.sum()),
        "child_identities": int(child_nid.nunique()),
        "years": [int(out["year"].min()), int(out["year"].max())],
        "sector_counts": {str(k): int(v) for k, v in out["sector"].value_counts().items()},
        "price_counts": {str(k): int(v) for k, v in out["price"].value_counts().items()},
        "status_counts": {str(k): int(v) for k, v in out["status"].value_counts().items()},
        "is_provisional_true": int(out["is_provisional"].sum()),
        "is_pre_split_aggregate_true": int(out["is_pre_split_aggregate"].sum()),
        "is_post2000_child_true": int(out["is_post2000_child"].sum()),
        "value_missing_n": int(out["value"].isna().sum()),
        "implied_original_value_missing_n": int(out["implied_original_value"].isna().sum()),
        "unit_multiplier_missing_n": int((out["unit_multiplier_raw"] == -1.0).sum()),
        "key_7_duplicates": dup_key,
        "naive_district_id_duplicate_flagged_rows": naive_dup_rows,
        "province_canonical_blank_for_children": int(valid["province_canonical"].isna().sum()),
    }
    metadata = {
        "generated_at_utc": utc_now(),
        "assignment": "portable native boundary candidate",
        "fixed_vs_native_duplicate_prevention": FIXED_NATIVE_ANTI_DUPLICATION,
        "candidate_table_csv": "idn_purr_pdrb_total_native_candidate.csv",
        "candidate_table_parquet": "idn_purr_pdrb_total_native_candidate.parquet",
        "source": {
            "source_id": SOURCE_ID_NATIVE,
            "dataset_title": "Subnational GDP for Indonesia: A District-Level Panel, 1996-2025",
            "repository": "Purdue University Research Repository (PURR)",
            "doi": DOI,
            "url": SOURCE_URL,
            "version": SOURCE_VERSION,
            "source_batch_file": source_label,
            "source_batch_sha256": source_sha,
        },
        "license": _license_block(),
        "boundary_and_geography": {
            "boundary_type": "native source boundaries as printed per publication (unharmonized)",
            "fixed_2000_boundary": False,
            "caution": "Do NOT mix with 2000-boundary candidate. Child rows have no 2000-vintage district_id/province_canonical; parent_id is source parent_district_id, not a fabricated province.",
            "level": 2,
            "level_note": "district kabupaten/kota confirmed by admin_type for valid rows; malformed header rows are quarantined with level=-1",
            "geo_id_rule": "NATIVE_MATCHED::<province_canonical>::<admin_type>::<region_name_corrected> for matched parents; NATIVE_CHILD::<parent_district_id>::<admin_type>::<region_name_corrected> for post-2000 child districts",
            "parent_id_rule": "matched parent: province_canonical; post-2000 child: parent_district_id; do not invent province",
        },
        "indicator": {
            "measure": "GDP (PDRB/GRDP total amount) in native boundaries",
            "sector": ["TOTAL", "TOTAL_EX_OILGAS"],
            "industry_detail": "none; TOTAL_EX_OILGAS is BPS tanpa migas variant, NOT an industry branch",
            "units": "value in IDR; original BPS unit/multiplier retained; implied_original_value is reverse-calculated, not read-back raw",
            "value_basis": "supplied value_standardized from PURR batch CSV; implied_original_value = value_standardized / unit_multiplier",
        },
        "flags": {
            "is_provisional_true": dist["is_provisional_true"],
            "is_pre_split_aggregate_true": dist["is_pre_split_aggregate_true"],
            "is_post2000_child_true": dist["is_post2000_child_true"],
            "value_missing_n": dist["value_missing_n"],
            "implied_original_value_missing_n": dist["implied_original_value_missing_n"],
            "unit_multiplier_missing_n": dist["unit_multiplier_missing_n"],
            "status_counts": dist["status_counts"],
        },
        "distributions": dist,
        "native_key_duplicate_audit": {
            "audit_file": "native_key_duplicate_audit.json",
            "naive_district_id_key_duplicate_flagged_rows": naive_dup_rows,
            "why": "child rows have blank district_id and pandas coalesces blanks; native identity key has 0 duplicates",
            "quarantined_rows": int(len(junk)),
            "quarantine_file": "idn_purr_native_rejected_rows.csv",
        },
        "aggregation_rules": [
            "Native panel only: do not mix/sum with 2000-boundary candidate.",
            "Exclude is_pre_split_aggregate=True rows before aggregating.",
            "Do not sum across price/base_year (current, constant_1993/2000/2010).",
            "Do not sum TOTAL and TOTAL_EX_OILGAS together (variant, not industry branch).",
            "Do not add child rows to their parent rows in native panel.",
            "2024-2025 provisional; filter year<=2023 for confirmed-only analyses.",
        ],
    }
    return out, junk_out, audit, metadata


def _write_fixed(out: pd.DataFrame, source_sha: str, source_label: str, outdir: Path) -> dict:
    csv_path = outdir / "idn_purr_pdrb_total_2000bounds_candidate.csv"
    parquet_path = outdir / "idn_purr_pdrb_total_2000bounds_candidate.parquet"
    out.to_csv(csv_path, index=False, encoding="utf-8", na_rep="")
    out.to_parquet(parquet_path, index=False)

    dist = {
        "rows": int(len(out)),
        "districts": int(out["geo_id"].nunique()),
        "provinces": int(out["parent_id"].nunique()),
        "years": [int(out["year"].min()), int(out["year"].max())],
        "table_type_counts": {str(k): int(v) for k, v in out["table_type"].value_counts().items()},
        "base_year_counts": {str(k): int(v) for k, v in out["base_year"].replace("", "(nominal)").value_counts().items()},
        "price_counts": {str(k): int(v) for k, v in out["price"].value_counts().items()},
        "unit_counts": {str(k): int(v) for k, v in out["unit"].value_counts().items()},
        "unit_original_counts": {str(k): int(v) for k, v in out["unit_original"].replace("", "(missing)").value_counts().items()},
        "sector_counts": {str(k): int(v) for k, v in out["sector"].value_counts().items()},
        "status_counts": {str(k): int(v) for k, v in out["status"].value_counts().items()},
        "measure_counts": {str(k): int(v) for k, v in out["measure"].value_counts().items()},
        "is_provisional_true": int(out["is_provisional"].sum()),
        "is_pre_split_aggregate_true": int(out["is_pre_split_aggregate"].sum()),
        "is_child_aggregate_true": int(out["is_child_aggregate"].sum()),
        "value_missing_n": int(out["value"].isna().sum()),
        "implied_original_value_missing_n": int(out["implied_original_value"].isna().sum()),
        "unit_multiplier_missing_n": int((out["unit_multiplier_raw"] == -1.0).sum()),
        "key_7_duplicates": int(out.duplicated(KEY_COLS, keep=False).sum()),
        "key_7_unique": int(out[KEY_COLS].drop_duplicates().shape[0]),
        "provisional_years": sorted(out.loc[out["is_provisional"], "year"].unique().astype(int).tolist()),
    }
    metadata = {
        "generated_at_utc": utc_now(),
        "assignment": "portable 2000-boundary candidate",
        "fixed_vs_native_duplicate_prevention": FIXED_NATIVE_ANTI_DUPLICATION,
        "candidate_table_csv": csv_path.name,
        "candidate_table_parquet": parquet_path.name,
        "candidate_csv_sha256": sha256_file(csv_path),
        "candidate_parquet_sha256": sha256_file(parquet_path),
        "source": {
            "source_id": SOURCE_ID_FIXED,
            "dataset_title": "Subnational GDP for Indonesia: A District-Level Panel, 1996-2025",
            "repository": "Purdue University Research Repository (PURR)",
            "doi": DOI,
            "url": SOURCE_URL,
            "version": SOURCE_VERSION,
            "source_batch_file": source_label,
            "source_batch_sha256": source_sha,
            "bundle_zip_sha256": KNOWN_SHA256["bundle_zip"],
            "replication_zip_sha256": KNOWN_SHA256["replication_zip"],
        },
        "license": _license_block(),
        "geography": {
            "country": "IDN",
            "admin_level": 2,
            "native_level": "district_kabupaten_kota (regency/city)",
            "geo_id": "district_id from PURR canonical 2000-vintage district list",
            "parent_id": "province_canonical (2000-vintage province name; not derived from bps_code prefix for pre-split rows)",
            "harmonization": "2000-vintage boundaries; post-2000 splits aggregated back to 2000-vintage parents",
        },
        "indicator": {
            "measure": "GDP (PDRB/GRDP total amount)",
            "is_real_total_amount": True,
            "not_grid": True,
            "not_per_capita": True,
            "industry_detail": "none; total PDRB only (TOTAL incl oil/gas; TOTAL_EX_OILGAS tanpa migas variant)",
            "units": "value column in IDR; raw value/unit/multiplier retained in extra columns",
        },
        "missingness_and_flags": {
            "value_missing_n": dist["value_missing_n"],
            "implied_original_value_missing_n": dist["implied_original_value_missing_n"],
            "unit_multiplier_missing_n": dist["unit_multiplier_missing_n"],
            "value_basis_note": "value is supplied value_standardized; implied_original_value = value_standardized/unit_multiplier is reverse-calculated, not read-back printed original",
            "provisional_flag": "is_provisional True for 2024-2025 and some earlier provisional rows; status reported_provisional",
            "pre_split_aggregate_flag": "is_pre_split_aggregate True rows are pre-split double-count rows; filter out before summing",
            "oil_excluded_flag": "oil_excluded True rows are BPS tanpa migas variant; do not add to TOTAL incl oil/gas",
        },
        "distributions": dist,
        "aggregation_rules": [
            "Never mix fixed 2000-boundary panel with native boundary panel.",
            "Never sum across price/base_year: current, constant_1993, constant_2000, constant_2010 are separate regimes.",
            "Never sum TOTAL and TOTAL_EX_OILGAS together.",
            "Exclude is_pre_split_aggregate=True rows before aggregating.",
            "Do not treat derived_child_aggregate rows as directly reported; they are child sums.",
            "2024-2025 are provisional; filter year<=2023 for confirmed-only analyses.",
        ],
        "independent_native_candidate": {
            "relationship": "Native boundaries are separate source_id purr_idn_pdrb_total_native; NEVER mix/sum with this 2000-boundary candidate.",
            "quarantine_file": "idn_purr_native_rejected_rows.csv",
            "duplicate_audit_file": "native_key_duplicate_audit.json",
        },
    }
    (outdir / "idn_purr_2000bounds_metadata.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (outdir / "idn_purr_2000bounds_data_dictionary.json").write_text(
        json.dumps(_data_dictionary_fixed(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return {"rows": len(out), "csv_sha256": metadata["candidate_csv_sha256"],
            "parquet_sha256": metadata["candidate_parquet_sha256"]}


def _write_native(out: pd.DataFrame, junk_out: pd.DataFrame, audit: dict, metadata: dict,
                  outdir: Path, fixed_rows: int | None) -> dict:
    csv_path = outdir / "idn_purr_pdrb_total_native_candidate.csv"
    parquet_path = outdir / "idn_purr_pdrb_total_native_candidate.parquet"
    out.to_csv(csv_path, index=False, encoding="utf-8", na_rep="")
    out.to_parquet(parquet_path, index=False)
    junk_out.to_csv(outdir / "idn_purr_native_rejected_rows.csv", index=False, encoding="utf-8")
    audit["quarantine_file"] = "idn_purr_native_rejected_rows.csv"
    (outdir / "native_key_duplicate_audit.json").write_text(
        json.dumps(audit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    metadata["candidate_csv_sha256"] = sha256_file(csv_path)
    metadata["candidate_parquet_sha256"] = sha256_file(parquet_path)
    metadata["relationship_to_2000bounds_candidate"] = {
        "main_candidate": "idn_purr_pdrb_total_2000bounds_candidate.csv",
        "main_rows": int(fixed_rows) if fixed_rows is not None else None,
        "native_rows_valid": int(len(out)),
        "native_matched_parent_rows": int((~out["is_post2000_child"]).sum()),
        "native_child_rows": int(out["is_post2000_child"].sum()),
        "difference_explanation": (
            "2000-boundary panel aggregates post-2000 child districts back to 2000-vintage parents and may contain "
            "synthesized child_aggregate rows; native retains child districts as separate native rows and excludes "
            "malformed REGION_NAME_RAW rows. Do not mix the two."
        ),
        "not_to_mix": True,
    }
    (outdir / "idn_purr_pdrb_total_native_metadata.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (outdir / "idn_purr_native_data_dictionary.json").write_text(
        json.dumps(_data_dictionary_native(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return {
        "rows": len(out),
        "quarantined_rows": len(junk_out),
        "child_rows": int(out["is_post2000_child"].sum()),
        "csv_sha256": metadata["candidate_csv_sha256"],
        "parquet_sha256": metadata["candidate_parquet_sha256"],
    }


def build_all(
    root: Path,
    out_root: Path | None = None,
    fixed_input: str = DEFAULT_FIXED_INPUT,
    native_input: str = DEFAULT_NATIVE_INPUT,
    output_dir: str = DEFAULT_OUTPUT_DIR,
    mode: str = "both",
    fixed_sha256: str = DEFAULT_FIXED_SHA256,
    native_sha256: str = DEFAULT_NATIVE_SHA256,
    expect_fixed_rows: int = DEFAULT_FIXED_ROWS,
    expect_native_rows: int = DEFAULT_NATIVE_ROWS,
    expect_native_rejected_rows: int = DEFAULT_NATIVE_REJECTED_ROWS,
) -> dict:
    if mode not in {"both", "fixed", "native"}:
        raise ValueError(f"unsupported mode: {mode}")
    root = Path(root)
    out_base = Path(out_root) if out_root is not None else root
    fixed_path = _resolve(root, fixed_input)
    native_path = _resolve(root, native_input)
    outdir = _resolve(out_base, output_dir)

    needed = []
    if mode in {"both", "fixed"}:
        needed.append(("fixed", fixed_path, fixed_input))
    if mode in {"both", "native"}:
        needed.append(("native", native_path, native_input))
    for label, path, _ in needed:
        if not path.is_file():
            raise FileNotFoundError(f"{label} input CSV not found: {path}")
    ensure_isolated_empty_dir(outdir, [p for _, p, _ in needed])

    prepared = {}
    if mode in {"both", "fixed"}:
        actual_sha = sha256_file(fixed_path)
        if actual_sha.lower() != str(fixed_sha256).lower():
            raise ValueError(
                f"fixed source SHA mismatch: expected {fixed_sha256}, got {actual_sha}; "
                "align --fixed-sha256 with the current reference archived source before rerunning"
            )
        df_fixed = pd.read_csv(fixed_path)
        if len(df_fixed) != int(expect_fixed_rows):
            raise ValueError(f"expected {expect_fixed_rows} fixed source rows, got {len(df_fixed)}")
        out_fixed = clean_fixed(df_fixed, actual_sha, _display_path(root, fixed_input))
        prepared["fixed"] = (out_fixed, actual_sha)

    if mode in {"both", "native"}:
        actual_native_sha = sha256_file(native_path)
        if actual_native_sha.lower() != str(native_sha256).lower():
            raise ValueError(
                f"native source SHA mismatch: expected {native_sha256}, got {actual_native_sha}; "
                "align --native-sha256 with the current reference archived source before rerunning"
            )
        df_native = pd.read_csv(native_path)
        if len(df_native) != int(expect_native_rows):
            raise ValueError(f"expected {expect_native_rows} native raw rows, got {len(df_native)}")
        out_native, junk_out, audit, metadata = clean_native(
            df_native, actual_native_sha, _display_path(root, native_input), expect_native_rejected_rows
        )
        prepared["native"] = (out_native, junk_out, audit, metadata, actual_native_sha)

    outdir.mkdir(parents=True, exist_ok=True)
    summary = {
        "tool_version": TOOL_VERSION,
        "generated_at_utc": utc_now(),
        "mode": mode,
        "isolated_output_dir": True,
        "fixed_vs_native_duplicate_prevention": FIXED_NATIVE_ANTI_DUPLICATION,
        "known_source_sha256": KNOWN_SHA256,
        "outputs": {},
    }
    fixed_rows = None
    if "fixed" in prepared:
        out_fixed, actual_sha = prepared["fixed"]
        fixed_rows = len(out_fixed)
        summary["outputs"]["fixed"] = _write_fixed(
            out_fixed, actual_sha, _display_path(root, fixed_input), outdir
        )
        summary["outputs"]["fixed"]["source_sha256"] = actual_sha
        summary["outputs"]["fixed"]["expected_rows"] = int(expect_fixed_rows)
    if "native" in prepared:
        out_native, junk_out, audit, metadata, actual_native_sha = prepared["native"]
        summary["outputs"]["native"] = _write_native(
            out_native, junk_out, audit, metadata, outdir, fixed_rows
        )
        summary["outputs"]["native"]["source_sha256"] = actual_native_sha
        summary["outputs"]["native"]["expected_raw_rows"] = int(expect_native_rows)
        summary["outputs"]["native"]["expected_rejected_rows"] = int(expect_native_rejected_rows)
    outdir.joinpath(SUMMARY_FILE).write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return summary


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Convert PURR Indonesia fixed/native PDRB CSVs into candidates")
    ap.add_argument("--root", default=".", help="base directory for relative input paths")
    ap.add_argument("--out-root", default=".", help="base directory for relative output paths")
    ap.add_argument("--fixed-input", default=DEFAULT_FIXED_INPUT, help="fixed 2000-boundary source CSV, relative to --root")
    ap.add_argument("--native-input", default=DEFAULT_NATIVE_INPUT, help="native source CSV, relative to --root")
    ap.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR, help="isolated empty output directory, relative to --out-root")
    ap.add_argument("--mode", choices=["both", "fixed", "native"], default="both")
    ap.add_argument("--fixed-sha256", default=DEFAULT_FIXED_SHA256, help="expected SHA256 of fixed input")
    ap.add_argument("--native-sha256", default=DEFAULT_NATIVE_SHA256, help="expected SHA256 of native input")
    ap.add_argument("--expect-fixed-rows", type=int, default=DEFAULT_FIXED_ROWS)
    ap.add_argument("--expect-native-rows", type=int, default=DEFAULT_NATIVE_ROWS)
    ap.add_argument("--expect-native-rejected-rows", type=int, default=DEFAULT_NATIVE_REJECTED_ROWS)
    return ap


def main(argv=None) -> int:
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        if hasattr(sys.stderr, "reconfigure"):
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    args = build_parser().parse_args(argv)
    summary = build_all(
        Path(args.root),
        out_root=Path(args.out_root),
        fixed_input=args.fixed_input,
        native_input=args.native_input,
        output_dir=args.output_dir,
        mode=args.mode,
        fixed_sha256=args.fixed_sha256,
        native_sha256=args.native_sha256,
        expect_fixed_rows=args.expect_fixed_rows,
        expect_native_rows=args.expect_native_rows,
        expect_native_rejected_rows=args.expect_native_rejected_rows,
    )
    print(json.dumps({
        "outputs": summary["outputs"],
        "mode": summary["mode"],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
