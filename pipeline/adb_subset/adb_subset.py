# -*- coding: utf-8 -*-
"""Portable validation and reproduction logic for the 77-row ADB-only KIDB subset.

Scope
-----
The checked raw attachment is an extracted 77-row subset containing only the
15 original KIDB SDMX columns. This module validates it against the standard
34-column clean subset using only:
  - ASSETS/raw_subset_adb_only.csv (original-column extract; 15 columns),
  - ASSETS/clean_subset_adb_only.csv (standard cleaned subset; 34 columns),
  - optionally ASSETS/raw_subset_index.csv (row-index attachment) to validate
    and reproduce source_row exactly.
It does not need the complete KIDB source, other third-party data, or the full
clean table, and performs no network access. Expected values are always
recomputed forward from raw OBS_VALUE and UNIT_MULT; the clean value is never
used to infer an expected raw value.

Without the optional index, source_file is still derived from INDICATOR, but
source_row cannot be derived from the 15 original columns: source_row is left
blank in forward reproduction and is not compared (33 of 34 clean columns are
checked). With the clean subset CSV, the only resulting field difference is
source_row (blank reproduced value vs original row numbers); see
docs/adb-subset.md for the observed count.

Screening basis
---------------
- Provider: DATA_SOURCE must be exactly "Asian Development Bank".
- Terms: ADB KIDB Terms of Use (https://kidb.adb.org/terms, accessed
  2026-12-15) allow copying/downloading/distributing/adapting and inclusion in
  other products for commercial and non-commercial purposes at no cost with
  attribution, a sub-licence acknowledgement requirement, and no endorsement or
  logo implication -- BUT third-party content may carry different terms:
  * rows with a footnote naming a third-party national source/publication are
    rejected (direct third-party footnote);
  * all rows sharing the same ECONOMY_CODE + TIME_PERIOD as any direct
    third-party footnote are rejected as an indirect same-economy/year warning,
    even if their own footnote is empty (unknown provenance);
  * only the five allowed national economies in GEO_REFERENCE are accepted;
    any other/unknown economy is rejected.
- Units: UNIT must be a 3-letter code, UNIT_MULT in {0,3,6,9,12}, OBS_VALUE
  finite and > 0, year in 1992..2026, INDICATOR in the three national-accounts
  indicators, DATAFLOW == "ADB:DF_NA(1.0)", OBS_STATUS in {A,B,P}.
- Status mapping: provider ADB + OBS_STATUS P -> estimate_provisional; ADB A/B
  -> estimate_adb.
- ISO references: MYA -> Myanmar / MMR; TAJ -> Tajikistan / TJK.
- Value: forward-computed from raw OBS_VALUE * 10**UNIT_MULT; validation accepts
  exact Decimal equality or binary-float rounding within 1e-12 relative.

CLI
---
python -I -X utf8 pipeline/adb_subset/adb_subset.py     --raw ASSETS/raw_subset_adb_only.csv     --clean ASSETS/clean_subset_adb_only.csv     [--raw-index ASSETS/raw_subset_index.csv]     [--terms terms.html]     [--write-clean reproduced_clean.csv]     [--report report.json]

Named synthetic tests are in tests/adb_subset/test_adb_subset.py; attachment
checks are in tests/adb_subset/test_attachments.py.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
import math
import re
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path

PROVIDER_ALLOWED = "Asian Development Bank"
DATAFLOW_ALLOWED = "ADB:DF_NA(1.0)"
ACCESS_DATE = "2026-12-15"
TERMS_URL = "https://kidb.adb.org/terms"

RAW_COLUMNS = [
    "DATAFLOW", "FREQ", "INDICATOR", "ECONOMY_CODE", "TIME_PERIOD", "OBS_VALUE",
    "UNIT", "UNIT_MULT", "DECIMALS", "FOOTNOTE", "OBS_STATUS", "REF_YEAR",
    "BASE_YEAR", "DATA_SOURCE", "METHODOLOGY",
]
CLEAN_COLUMNS = [
    "source", "geo_id", "geo_name", "iso3", "level", "parent_id", "year",
    "sector", "measure", "price", "unit", "value", "status", "redistribution",
    "ancestor_id", "native_level", "geo_type", "is_aggregate", "is_component",
    "source_file", "source_row", "obs_status_raw", "data_source", "footnote",
    "methodology", "ref_year", "base_year", "unit_mult_raw",
    "source_population", "source_area", "source_percapita_gdp",
    "source_population_estimated", "source_note", "notes",
]
INDICATOR_TO_MEASURE = {
    "NGDP_XDC": "GDP",
    "NGDPVA_XDC": "GVA",
    "NGDPPC_XDC": "GDP_PC",
}
INDICATOR_SOURCE_FILE = {
    "NGDP_XDC": "raw/kidb_NGDP_XDC/NGDP_XDC.csv",
    "NGDPVA_XDC": "raw/kidb_NGDPVA_XDC/NGDPVA_XDC.csv",
    "NGDPPC_XDC": "raw/kidb_NGDPPC_XDC/NGDPPC_XDC.csv",
}
GEO_REFERENCE = {
    "AFG": {"geo_name": "Afghanistan", "iso3": "AFG"},
    "MYA": {"geo_name": "Myanmar", "iso3": "MMR"},
    "PLW": {"geo_name": "Palau", "iso3": "PLW"},
    "TAJ": {"geo_name": "Tajikistan", "iso3": "TJK"},
    "TKM": {"geo_name": "Turkmenistan", "iso3": "TKM"},
}
ALLOWED_MULTIPLIERS = {0, 3, 6, 9, 12}
ALLOWED_OBS_STATUS = {"A", "B", "P"}
THIRD_PARTY_FOOTNOTE_RULES = [
    ("PHI_national_accounts_of_philippines", re.compile(r"National Accounts of the Philippines", re.I)),
    ("PNG_department_of_treasury", re.compile(r"\bDepartment of Treasury\b", re.I)),
    ("PNG_national_budget_volume", re.compile(r"National Budget Volume", re.I)),
    ("PNG_nso", re.compile(r"\bNSO\b", re.I)),
    ("PNG_data_taken_from", re.compile(r"data are taken from", re.I)),
    ("generic_third_party", re.compile(r"\bthird[- ]party\b", re.I)),
]
TERMS_REQUIRED_PHRASES = [
    "Unless otherwise indicated, all data and metadata provided in ADB's Key Indicators Database System (KIDB) Online may be copied, downloaded, distributed, adapted, duplicated, linked, displayed or included in other products for commercial and noncommercial purposes at no cost.",
    "sections of the KIDB may link to or contain content which may originate from third parties and use of this content may be subject to different copyright and terms of use.",
    "Users who wish to use content from third-party providers should refer to the source material for the relevant terms of use before such use.",
    "Asian Development Bank: Key Indicators Database Online (https://kidb.adb.org). Accessed on [insert date of access].",
    "When sharing or facilitating access to the KIDB or the data or metadata provided on the KIDB, you agree to include the same acknowledgement requirement in any sub-licenses of the data that you grant, and a requirement than any sub-licensee do the same.",
    "Users may not claim or imply that ADB endorses such use of data, nor may they use ADB's logo in conjunction with such use, unless they have prior written permission from ADB.",
]

SCREENING_POLICY = {
    "provider_allowed": PROVIDER_ALLOWED,
    "dataflow_allowed": DATAFLOW_ALLOWED,
    "terms_url": TERMS_URL,
    "terms_access_date": ACCESS_DATE,
    "allowed_economies": sorted(GEO_REFERENCE),
    "third_party_footnote_rule_ids": [r[0] for r in THIRD_PARTY_FOOTNOTE_RULES],
    "indirect_rule": "any row sharing ECONOMY_CODE + TIME_PERIOD with a direct third-party footnote row is rejected even with empty footnote",
    "value_rule": "expected clean value recomputed forward from raw OBS_VALUE * 10**UNIT_MULT; never inferred from clean",
    "tolerance": "rel_diff <= 1e-12 against exact Decimal product; binary-float product is also recorded",
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_csv_rows(path: Path) -> tuple[list[str], list[dict]]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        header = list(reader.fieldnames or [])
        rows = []
        for i, row in enumerate(reader, start=2):
            row = {k: ("" if v is None else v) for k, v in row.items()}
            row["_csv_row"] = i
            rows.append(row)
    return header, rows


def read_raw_index(path: Path) -> dict:
    """Optional mapping from (indicator, economy_code, time_period) to source_file/source_row."""
    header, rows = read_csv_rows(path)
    required = {"indicator", "economy_code", "time_period", "source_file", "source_row"}
    missing = required - set(header)
    if missing:
        raise ValueError(f"raw index missing columns: {sorted(missing)}")
    out = {}
    for r in rows:
        key = (r["indicator"].strip(), r["economy_code"].strip(), r["time_period"].strip())
        if key in out:
            raise ValueError(f"duplicate raw index key: {key}")
        out[key] = {
            "source_file": r["source_file"].strip(),
            "source_row": str(int(r["source_row"])),
        }
    return out


def _error(errors: list, code: str, row=None, key=None, field=None, message="", detail=None) -> None:
    errors.append({
        "code": code,
        "row": row,
        "key": list(key) if key is not None else None,
        "field": field,
        "message": message,
        "detail": detail,
    })


def direct_footnote_matches(footnote: str) -> list[str]:
    return [name for name, pattern in THIRD_PARTY_FOOTNOTE_RULES if pattern.search(footnote or "")]


def screen_raw_rows(raw_rows: list[dict]) -> dict:
    """Screen raw rows using only the 77-row original-column CSV fields."""
    errors: list[dict] = []
    decisions: list[dict] = []
    direct: dict[int, list[str]] = {}
    groups: dict[tuple, list[int]] = defaultdict(list)
    seen_keys: dict[tuple, int] = {}
    accepted_indices: list[int] = []

    for i, r in enumerate(raw_rows):
        row_no = r.get("_csv_row", i + 2)
        econ = r.get("ECONOMY_CODE", "").strip()
        period = r.get("TIME_PERIOD", "").strip()
        indicator = r.get("INDICATOR", "").strip()
        measure = INDICATOR_TO_MEASURE.get(indicator, "")
        key = (econ, period, measure or indicator)
        matched = direct_footnote_matches(r.get("FOOTNOTE", ""))
        direct[i] = matched
        groups[(econ, period)].append(i)
        row_err_start = len(errors)

        if r.get("DATA_SOURCE", "").strip() != PROVIDER_ALLOWED:
            _error(errors, "PROVIDER_NOT_ALLOWED", row_no, key, "DATA_SOURCE",
                   "DATA_SOURCE must be exactly the allowed ADB provider",
                   {"observed": r.get("DATA_SOURCE", "")})
        if r.get("DATAFLOW", "").strip() != DATAFLOW_ALLOWED:
            _error(errors, "DATAFLOW_NOT_ALLOWED", row_no, key, "DATAFLOW",
                   "DATAFLOW must be the allowed national-accounts dataflow",
                   {"observed": r.get("DATAFLOW", "")})
        if indicator not in INDICATOR_TO_MEASURE:
            _error(errors, "INDICATOR_NOT_ALLOWED", row_no, key, "INDICATOR",
                   "INDICATOR not in allowed national-accounts indicators", {"observed": indicator})
        if econ not in GEO_REFERENCE:
            _error(errors, "ECONOMY_NOT_VETTED", row_no, key, "ECONOMY_CODE",
                   "economy is not in the allowed ADB-only allowlist", {"observed": econ})
        if not re.fullmatch(r"[A-Z]{3}", r.get("UNIT", "").strip()):
            _error(errors, "INVALID_UNIT", row_no, key, "UNIT",
                   "UNIT must be a 3-letter currency code", {"observed": r.get("UNIT", "")})
        try:
            mult = int(r.get("UNIT_MULT", "").strip())
            if mult not in ALLOWED_MULTIPLIERS:
                raise ValueError
        except ValueError:
            mult = None
            _error(errors, "INVALID_UNIT_MULT", row_no, key, "UNIT_MULT",
                   "UNIT_MULT must be one of 0,3,6,9,12", {"observed": r.get("UNIT_MULT", "")})
        try:
            year = int(period)
            if not (1992 <= year <= 2026):
                raise ValueError
        except ValueError:
            year = None
            _error(errors, "INVALID_YEAR", row_no, key, "TIME_PERIOD",
                   "TIME_PERIOD must be an integer year in 1992..2026", {"observed": period})
        obs_s = r.get("OBS_VALUE", "").strip()
        try:
            obs = Decimal(obs_s)
            if not obs.is_finite() or obs <= 0:
                raise InvalidOperation
        except (InvalidOperation, ValueError):
            obs = None
            _error(errors, "INVALID_OBS_VALUE", row_no, key, "OBS_VALUE",
                   "OBS_VALUE must be a finite positive number; expected value is never inferred from clean", {})
        if r.get("OBS_STATUS", "").strip() not in ALLOWED_OBS_STATUS:
            _error(errors, "INVALID_OBS_STATUS", row_no, key, "OBS_STATUS",
                   "OBS_STATUS must be one of A,B,P", {"observed": r.get("OBS_STATUS", "")})
        if matched:
            _error(errors, "THIRD_PARTY_FOOTNOTE_DIRECT", row_no, key, "FOOTNOTE",
                   "footnote identifies/references a third-party national source/publication",
                   {"matched_rules": matched})
        if measure and indicator in INDICATOR_TO_MEASURE:
            raw_key = (indicator, econ, period)
            if raw_key in seen_keys:
                _error(errors, "DUPLICATE_RAW_KEY", row_no, key, None,
                       "duplicate raw key (indicator, economy, period)",
                       {"first_row": seen_keys[raw_key]})
            else:
                seen_keys[raw_key] = row_no
        ok = len(errors) == row_err_start
        decisions.append({"row": row_no, "key": key, "accepted": ok,
                          "error_codes": [e["code"] for e in errors[row_err_start:]]})
        if ok:
            accepted_indices.append(i)

    # Indirect same-economy/year warning: any group with a direct third-party
    # footnote poisons every sibling row in that group (unknown provenance).
    for (econ, period), idxs in groups.items():
        flagged = [i for i in idxs if direct.get(i)]
        if not flagged:
            continue
        for i in idxs:
            if direct.get(i):
                continue
            r = raw_rows[i]
            row_no = r.get("_csv_row", i + 2)
            indicator = r.get("INDICATOR", "").strip()
            measure = INDICATOR_TO_MEASURE.get(indicator, indicator)
            key = (econ, period, measure)
            sib = raw_rows[flagged[0]]
            _error(errors, "THIRD_PARTY_INDIRECT_SAME_ECONOMY_YEAR", row_no, key, "FOOTNOTE",
                   "same economy + year has a sibling row with a direct third-party footnote; unknown provenance is rejected",
                   {"flagged_sibling_indicator": sib.get("INDICATOR", "").strip(),
                    "flagged_sibling_row": sib.get("_csv_row", flagged[0] + 2),
                    "flagged_sibling_markers": direct[flagged[0]]})
            decisions[i]["accepted"] = False
            decisions[i]["error_codes"].append("THIRD_PARTY_INDIRECT_SAME_ECONOMY_YEAR")

    accepted = [raw_rows[i] for i in range(len(raw_rows))
                if decisions[i]["accepted"]]
    return {
        "errors": errors,
        "decisions": decisions,
        "accepted_rows": accepted,
        "accepted_count": len(accepted),
        "rejected_count": len(raw_rows) - len(accepted),
    }


def expected_status(provider: str, obs_status: str) -> str:
    if provider.strip() == PROVIDER_ALLOWED:
        return "estimate_provisional" if obs_status.strip() == "P" else "estimate_adb"
    return ""


def reproduce_clean_rows(raw_rows: list[dict], raw_index: dict | None = None) -> list[dict]:
    """Build the standard 34-column clean rows forward from raw rows only.

    Values are computed as float(raw OBS_VALUE) * 10**UNIT_MULT (the standard
    clean numeric representation); validation additionally checks the exact
    Decimal product. The clean result is never used to infer any field.
    source_file is derived from INDICATOR; source_row is filled only when an
    optional raw_index mapping is supplied (otherwise left blank and skipped in
    comparison with a note).
    """
    screen = screen_raw_rows(raw_rows)
    if screen["errors"]:
        raise ValueError("cannot reproduce clean rows from raw rows with screening errors")
    out = []
    for r in raw_rows:
        indicator = r["INDICATOR"].strip()
        econ = r["ECONOMY_CODE"].strip()
        period = r["TIME_PERIOD"].strip()
        code = r["ECONOMY_CODE"].strip()
        obs_status = r["OBS_STATUS"].strip()
        mult = int(r["UNIT_MULT"].strip())
        obs_val = float(r["OBS_VALUE"].strip())
        value = obs_val * (10.0 ** mult)
        source_row = ""
        source_file = INDICATOR_SOURCE_FILE[indicator]
        if raw_index is not None:
            idx = raw_index.get((indicator, code, period))
            if idx is None:
                raise ValueError(f"raw index missing key {(indicator, code, period)}")
            source_file = idx["source_file"]
            source_row = idx["source_row"]
        ref = GEO_REFERENCE[econ]
        out.append({
            "source": "kidb",
            "geo_id": econ,
            "geo_name": ref["geo_name"],
            "iso3": ref["iso3"],
            "level": "0",
            "parent_id": "",
            "year": str(int(period)),
            "sector": "TOTAL",
            "measure": INDICATOR_TO_MEASURE[indicator],
            "price": "current",
            "unit": r["UNIT"].strip(),
            "value": str(value),
            "status": expected_status(r["DATA_SOURCE"], obs_status),
            "redistribution": "permitted_with_attribution",
            "ancestor_id": "",
            "native_level": "country/economy",
            "geo_type": "country",
            "is_aggregate": "0",
            "is_component": "0",
            "source_file": source_file,
            "source_row": source_row,
            "obs_status_raw": obs_status,
            "data_source": r["DATA_SOURCE"].strip(),
            "footnote": r["FOOTNOTE"].strip(),
            "methodology": r["METHODOLOGY"].strip(),
            "ref_year": r["REF_YEAR"].strip(),
            "base_year": r["BASE_YEAR"].strip(),
            "unit_mult_raw": r["UNIT_MULT"].strip(),
            "source_population": "",
            "source_area": "",
            "source_percapita_gdp": "",
            "source_population_estimated": "",
            "source_note": "",
            "notes": "",
        })
    return out


def write_clean_csv(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CLEAN_COLUMNS, lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow({c: ("" if r.get(c) is None else r.get(c)) for c in CLEAN_COLUMNS})


def extract_terms_text(path: Path) -> str:
    s = path.read_text(encoding="utf-8", errors="replace")
    m = re.search(r"&quot;content&quot;:&quot;(.*?)&quot;,&quot;status&quot;", s, re.S)
    if not m:
        return ""
    txt = html.unescape(m.group(1)).replace("\\/", "/")
    txt = re.sub(r"<[^>]+>", "\n", txt)
    txt = html.unescape(txt)
    lines = [re.sub(r"\s+", " ", x).strip() for x in txt.split("\n")]
    return "\n".join(x for x in lines if x)


def check_terms_file(path: Path) -> dict:
    text = extract_terms_text(path)
    missing = [p for p in TERMS_REQUIRED_PHRASES if p not in text]
    return {
        "path_name": path.name,
        "sha256": sha256_file(path),
        "passed": not missing and bool(text),
        "missing_phrases": missing,
        "required_phrase_count": len(TERMS_REQUIRED_PHRASES),
    }


def validate_subset(raw_path: Path, clean_path: Path | None = None,
                    raw_index_path: Path | None = None,
                    terms_path: Path | None = None) -> dict:
    """Validate raw subset and optionally clean CSV; return a JSON-able report."""
    errors: list[dict] = []
    raw_header, raw_rows = read_csv_rows(raw_path)
    if raw_header != RAW_COLUMNS:
        _error(errors, "RAW_HEADER_MISMATCH", None, None, None,
               "raw CSV header does not match the expected original KIDB 15 columns",
               {"expected": RAW_COLUMNS, "observed": raw_header})
    raw_index = None
    if raw_index_path is not None:
        try:
            raw_index = read_raw_index(raw_index_path)
        except Exception as exc:
            _error(errors, "RAW_INDEX_ERROR", None, None, None, f"raw index could not be read: {exc}")

    screen = screen_raw_rows(raw_rows)
    errors.extend(screen["errors"])

    report = {
        "tool": "adb_subset_portable_v1",
        "raw_name": raw_path.name,
        "clean_name": clean_path.name if clean_path else None,
        "raw_index_name": raw_index_path.name if raw_index_path else None,
        "passed": False,
        "error_count": 0,
        "errors": errors,
        "raw_rows": len(raw_rows),
        "raw_rows_accepted": screen["accepted_count"],
        "raw_rows_rejected": screen["rejected_count"],
        "policy": SCREENING_POLICY,
    }
    if terms_path is not None:
        terms_check = check_terms_file(terms_path)
        report["terms_check"] = terms_check
        if not terms_check["passed"]:
            _error(errors, "TERMS_CHECK_FAILED", None, None, None,
                   "terms snapshot is missing required permission/third-party/attribution phrases",
                   terms_check)

    expected_rows = []
    if not screen["errors"]:
        try:
            expected_rows = reproduce_clean_rows(raw_rows, raw_index=raw_index)
        except Exception as exc:
            _error(errors, "REPRODUCE_ERROR", None, None, None, str(exc))
    report["reproduced_rows"] = len(expected_rows)
    report["source_row_checked"] = raw_index is not None

    # Compare optional clean CSV against forward-reproduced rows, key by key.
    exact_decimal = 0
    exact_float = 0
    tolerance_only = 0
    max_rel = Decimal(0)
    clean_checked = 0
    source_row_skipped_rows = 0
    source_row_nonempty_clean_rows = 0
    if clean_path is not None and not screen["errors"] and expected_rows:
        try:
            clean_header, clean_rows = read_csv_rows(clean_path)
        except Exception as exc:
            _error(errors, "CLEAN_READ_ERROR", None, None, None, f"clean CSV could not be read: {exc}")
            clean_header, clean_rows = [], []
        if clean_header and clean_header != CLEAN_COLUMNS:
            _error(errors, "CLEAN_HEADER_MISMATCH", None, None, None,
                   "clean CSV header does not match the standard 34-column schema",
                   {"expected": CLEAN_COLUMNS, "observed": clean_header})
        if clean_header == CLEAN_COLUMNS:
            expected_by_key = {}
            for r in expected_rows:
                key = (r["geo_id"], r["year"], r["measure"])
                expected_by_key[key] = r
            clean_by_key = {}
            for r in clean_rows:
                try:
                    yr = str(int(r["year"]))
                except Exception:
                    _error(errors, "CLEAN_KEY_INVALID", r.get("_csv_row"), None, "year",
                           "clean year is not an integer", {"observed": r.get("year")})
                    continue
                key = (r["geo_id"].strip(), yr, r["measure"].strip())
                if key in clean_by_key:
                    _error(errors, "DUPLICATE_CLEAN_KEY", r.get("_csv_row"), key, None,
                           "duplicate clean key (geo_id, year, measure)")
                else:
                    clean_by_key[key] = r
            for key in expected_by_key:
                if key not in clean_by_key:
                    _error(errors, "MISSING_CLEAN_KEY", None, key, None,
                           "expected clean row is missing")
            for key in clean_by_key:
                if key not in expected_by_key:
                    _error(errors, "EXTRA_CLEAN_KEY", clean_by_key[key].get("_csv_row"), key, None,
                           "clean row is not in the forward-reproduced key set")
            # Raw lookup for independent value expectations by key.
            raw_by_key = {}
            for r in raw_rows:
                indicator = r["INDICATOR"].strip()
                measure = INDICATOR_TO_MEASURE.get(indicator, "")
                key = (r["ECONOMY_CODE"].strip(), r["TIME_PERIOD"].strip(), measure)
                raw_by_key[key] = r
            for key, exp in expected_by_key.items():
                cr = clean_by_key.get(key)
                if cr is None:
                    continue
                clean_checked += 1
                raw = raw_by_key[key]
                mult = int(raw["UNIT_MULT"].strip())
                obs_dec = Decimal(raw["OBS_VALUE"].strip())
                expected_dec = obs_dec * (Decimal(10) ** mult)
                expected_float = float(raw["OBS_VALUE"].strip()) * (10.0 ** mult)
                clean_val_s = cr.get("value", "").strip()
                try:
                    clean_val = Decimal(clean_val_s)
                    if not clean_val.is_finite():
                        raise InvalidOperation
                except (InvalidOperation, ValueError):
                    _error(errors, "VALUE_INVALID", cr.get("_csv_row"), key, "value",
                           "clean value is not a finite number", {"observed": clean_val_s})
                    continue
                rel = abs(clean_val - expected_dec) / max(Decimal(1), abs(expected_dec))
                max_rel = max(max_rel, rel)
                if clean_val == expected_dec:
                    exact_decimal += 1
                else:
                    if rel > Decimal("1e-12"):
                        _error(errors, "VALUE_MISMATCH", cr.get("_csv_row"), key, "value",
                               "clean value does not match forward Decimal(raw OBS_VALUE * 10^UNIT_MULT) within 1e-12",
                               {"expected_decimal": str(expected_dec), "clean_value": clean_val_s})
                    else:
                        tolerance_only += 1
                if clean_val == Decimal(str(expected_float)):
                    exact_float += 1
                for field in CLEAN_COLUMNS:
                    if field == "value":
                        continue
                    if field == "source_row" and raw_index is None:
                        source_row_skipped_rows += 1
                        if cr.get("source_row", "").strip():
                            source_row_nonempty_clean_rows += 1
                        continue
                    got = cr.get(field, "")
                    exp_val = exp.get(field, "")
                    if got == exp_val:
                        continue
                    if field == "status":
                        code = "STATUS_MISMATCH"
                    elif field == "unit":
                        code = "UNIT_MISMATCH"
                    elif field == "unit_mult_raw":
                        code = "MULTIPLIER_MISMATCH"
                    elif field in ("data_source", "obs_status_raw", "source"):
                        code = "PROVIDER_FLAG_MISMATCH"
                    else:
                        code = "CLEAN_FIELD_MISMATCH"
                    _error(errors, code, cr.get("_csv_row"), key, field,
                           f"clean field {field!r} differs from forward reproduction",
                           {"expected": exp_val, "observed": got})

    report["clean_rows_checked"] = clean_checked
    if raw_index is None:
        report["without_index"] = {
            "source_row_checked": False,
            "source_row_skipped_rows": source_row_skipped_rows,
            "clean_rows_with_source_row": source_row_nonempty_clean_rows,
            "fields_compared": len(CLEAN_COLUMNS) - 1 if clean_checked else 0,
            "fields_not_compared": ["source_row"],
            "reproduced_source_row": "blank",
            "field_diff_if_reproduced_without_index": (
                {"source_row": source_row_nonempty_clean_rows} if source_row_nonempty_clean_rows else {}
            ),
        }
    else:
        report["without_index"] = None
    report["reproduction"] = {
        "exact_decimal_matches": exact_decimal,
        "exact_float_matches": exact_float,
        "tolerance_only_rows": tolerance_only,
        "max_rel_diff_decimal": str(max_rel),
    }
    report["errors"] = errors
    report["error_count"] = len(errors)
    report["passed"] = len(errors) == 0
    return report


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Portable validation/reproduction for the ADB-only KIDB subset")
    ap.add_argument("--raw", required=True, help="77-row original-column raw CSV")
    ap.add_argument("--clean", help="standard 34-column clean CSV to validate")
    ap.add_argument("--raw-index", help="optional raw_subset_index.csv for source_file/source_row")
    ap.add_argument("--terms", help="optional terms.html snapshot to verify required phrases")
    ap.add_argument("--write-clean", help="write forward-reproduced clean CSV to this path")
    ap.add_argument("--report", help="write JSON validation report to this path")
    args = ap.parse_args(argv)
    raw_path = Path(args.raw)
    clean_path = Path(args.clean) if args.clean else None
    raw_index_path = Path(args.raw_index) if args.raw_index else None
    terms_path = Path(args.terms) if args.terms else None
    report = validate_subset(raw_path, clean_path, raw_index_path, terms_path)

    if args.write_clean:
        if report["raw_rows"] and report["raw_rows_accepted"] == report["raw_rows"]:
            _, raw_rows = read_csv_rows(raw_path)
            raw_index = read_raw_index(raw_index_path) if raw_index_path else None
            rows = reproduce_clean_rows(raw_rows, raw_index=raw_index)
            write_clean_csv(Path(args.write_clean), rows)
            report["reproduced_clean_written"] = Path(args.write_clean).name
        else:
            report["reproduced_clean_written"] = None
            report["passed"] = False
            report["error_count"] = len(report["errors"]) + 1
    if args.report:
        rp = Path(args.report)
        if rp.parent and not rp.parent.exists():
            rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    summary = {
        "passed": report["passed"],
        "errors": report["error_count"],
        "raw_rows": report["raw_rows"],
        "accepted": report["raw_rows_accepted"],
        "rejected": report["raw_rows_rejected"],
        "reproduced_rows": report["reproduced_rows"],
        "clean_rows_checked": report["clean_rows_checked"],
        "error_codes": sorted({e["code"] for e in report["errors"]}),
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
