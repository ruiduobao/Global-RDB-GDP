#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Shared schema, classification, hashing and rule-loading helpers for the integration release."""
from __future__ import annotations

import csv
import hashlib
import json
import re
import unicodedata
from pathlib import Path
from typing import Any, Iterable

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

YEAR_MIN = 1992
YEAR_MAX = 2026
ALLOWED_LEVELS = (-1, 0, 1, 2, 3)
LEVEL_MEANING = {
    -1: "statistical area or undetermined administrative level (unverified)",
    0: "country/economy level",
    1: "confirmed administrative level 1",
    2: "confirmed administrative level 2",
    3: "confirmed administrative level 3",
}

REQUIRED_FIELDS = [
    "source", "geo_id", "geo_name", "iso3", "level", "parent_id", "year",
    "sector", "measure", "price", "unit", "value", "status",
]

STANDARD_TYPES = {
    "source": pa.string(),
    "geo_id": pa.string(),
    "geo_name": pa.string(),
    "iso3": pa.string(),
    "level": pa.int8(),
    "parent_id": pa.string(),
    "year": pa.int16(),
    "sector": pa.string(),
    "measure": pa.string(),
    "price": pa.string(),
    "unit": pa.string(),
    "value": pa.float64(),
    "status": pa.string(),
}

# Derived fields appended to every normalized long-table row. The level_* fields
# are the explicit extension mapping columns requested for verified level crosswalk integration.
DERIVED_FIELDS = [
    ("source_dir", pa.string()),
    ("source_file", pa.string()),
    ("source_file_sha256", pa.string()),
    ("source_priority", pa.int16()),
    ("entity_key", pa.string()),
    ("value_kind", pa.string()),
    ("measure_class", pa.string()),
    ("price_class", pa.string()),
    ("status_class", pa.string()),
    ("usable_amount", pa.bool_()),
    ("comparison_group_id", pa.string()),
    ("primary_candidate", pa.bool_()),
    ("primary_rule", pa.string()),
    ("primary_source_dir", pa.string()),
    ("source_level_raw", pa.int8()),
    ("level_mapped", pa.bool_()),
    ("level_map_status", pa.string()),
    ("level_map_rule_version", pa.string()),
    ("level_map_note", pa.string()),
    ("zero_value_review", pa.bool_()),
]
DERIVED_TYPES = dict(DERIVED_FIELDS)
RESERVED_FIELDS = set(REQUIRED_FIELDS) | set(DERIVED_TYPES)

LEVEL_MAP_FIELDS = [
    "source_level_raw", "level_mapped", "level_map_status",
    "level_map_rule_version", "level_map_note",
]

COVERAGE_LEVEL_FIELDS = ["n_distinct_geo_ids", "coverage_status", "full_coverage_verified"]

STATUS_MODEL_RE = re.compile(
    r"(model|modell?ed|estimat|project|forecast|interpolat|extrapolat|synthetic|imput|nowcast|"
    r"filled|predict|proxy|equal[_ ]?split|backcast)",
    re.I,
)
STATUS_UNAVAILABLE_RE = re.compile(r"(unavailable|missing|not[_ ]available|no[_ ]data|^\s*na\s*$)", re.I)
PERWORKER_RE = re.compile(r"(per[_ ]?worker|per[_ ]?employee|per[_ ]?job|\bpw\b)", re.I)
PERCAP_RE = re.compile(r"(per[_ ]?capita|percap|per[_ ]?person|per[_ ]?head|/capita|\bcapita\b|\bpc\b)", re.I)
INDEX_RE = re.compile(r"(index|growth|rate|percent|share|ratio|deflator|\bpct\b|\brel\b|relative|eu27_avg|^\s*%\s*$|%)", re.I)
CURRENCY_RE = re.compile(
    r"(usd|eur|dollar|yuan|rmb|lcU|local[_ ]currency|ppp|meur|mek|million|billion|thousand|current|constant|nominal|real|price|value|gdp|gva)",
    re.I,
)


def sha256_file(path: Path, chunk_size: int = 8 * 1024 * 1024) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        while True:
            b = f.read(chunk_size)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def sha256_text(s: str, n: int = 16) -> str:
    return hashlib.sha1(s.encode("utf-8")).hexdigest()[:n]


def norm_token(s: Any) -> str:
    """Lower-case, whitespace/punctuation-collapsed token used for comparison keys."""
    if s is None:
        return ""
    s = str(s).strip().lower()
    s = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "_", s)
    return s.strip("_")


def norm_name(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def _norm_text(x: Any) -> str:
    return re.sub(r"[_/\-]+", " ", str(x or "").strip().lower())


def classify_measure(measure: Any) -> str:
    s = _norm_text(measure)
    if re.search(r"\bgdp\b|\bgrp\b|gross domestic product|gross regional product|国内生产总值", s):
        return "GDP"
    if re.search(r"\bgva\b|gross value added|value added|\bva\b|增加值", s):
        return "GVA"
    return "OTHER"


def classify_value_kind(measure: Any, unit: Any) -> str:
    m = _norm_text(measure)
    u = _norm_text(unit)
    text = f"{m} {u}"
    # Relative/index/rate measures (e.g. GDP_PC_REL_EU27 with unit pct_EU27_avg)
    # take precedence over per-capita wording; they are not per-capita levels.
    if INDEX_RE.search(text):
        return "index_or_rate"
    if PERWORKER_RE.search(text):
        return "per_worker"
    if PERCAP_RE.search(text):
        return "per_capita"
    if classify_measure(m) in ("GDP", "GVA") or CURRENCY_RE.search(text):
        return "amount"
    return "other"


def classify_price(price: Any, unit: Any = "") -> str:
    p = str(price or "").strip().lower()
    if not p or p in {"unspecified", "unknown", "na", "n/a", "none"}:
        u = str(unit or "").strip().lower()
        if "ppp" in u or "international" in u:
            return "ppp"
        if any(k in u for k in ("const", "real", "kd", "volume")):
            return "constant"
        if any(k in u for k in ("current", "nominal")):
            return "current"
        return "unspecified"
    if "ppp" in p or "international" in p:
        return "ppp"
    if any(k in p for k in ("const", "real", "chain", "volume", "kd")):
        return "constant"
    if any(k in p for k in ("current", "nominal", "market")):
        return "current"
    return "other"


USABLE_STATUS_CLASSES = {"observed_reported", "observed_definition_differs"}

STATUS_CLASS_VALUES = [
    "observed_reported",
    "observed_definition_differs",
    "model_prediction",
    "backcast",
    "mixed_non_observed",
    "derived_non_observed",
    "limited_compilation",
    "source_estimate",
    "flagged_non_observed",
    "zero_value_pending_review",
    "unavailable",
    "unknown",
]

_OBSERVED_STATUS_EXACT = {
    "observed", "reported", "compiled", "compiled_raw", "official",
    "official_yearbook", "city_yearbook", "regional_yearbook",
    "provisional", "break_in_time_series", "normal", "actual",
    "intl_official_aggregate", "reported_national",
    "reported_source_compilation", "reported_harmonised",
}


def classify_status(status: Any) -> str:
    """Conservative status classifier separating observed from predictions,
    backcasts, mixed chains, derived compilations, source estimates and flags.

    Only observed_reported / observed_definition_differs amount rows can be
    usable_amount primary candidates. Unknown statuses are never auto-usable.
    """
    s = str(status or "").strip()
    if not s:
        return "unknown"
    sl = s.lower()
    compact = re.sub(r"[\s\-]+", "_", sl)
    # Single-letter status codes (OECD: A normal, P provisional, E estimated,
    # B break in series, D definition differs).
    if len(sl) == 1:
        if sl == "e":
            return "model_prediction"
        if sl == "d":
            return "observed_definition_differs"
        if sl in ("a", "p", "b"):
            return "observed_reported"
        if sl in ("m", "n", "w"):
            return "unavailable"
        return "unknown"
    if STATUS_UNAVAILABLE_RE.search(compact):
        return "unavailable"
    # Explicit mixed chains / ambiguous multi-source chains (independent class).
    if (compact in {"mixed_county_targets_chain", "mixed_source", "mixed_sources", "mixed",
                    "ardeco_compiled_official_estimate_mixed"}
            or compact.startswith("mixed_")
            or ("mixed" in compact and ("ardeco" in compact or "official_estimate" in compact))):
        return "mixed_non_observed"
    if "backcast" in compact:
        return "backcast"
    if compact == "compilation":
        return "limited_compilation"
    if compact == "source_estimate":
        return "source_estimate"
    if compact == "inferred_estimate":
        return "source_estimate"
    if compact == "inferred_projection":
        return "model_prediction"
    if "definition_differs" in compact:
        if "derived" in compact:
            return "derived_non_observed"
        return "observed_definition_differs"
    if compact == "compiled_inferred_scale_correction":
        return "flagged_non_observed"
    if "derived" in compact:
        if "estimat" in compact:
            return "model_prediction"
        return "derived_non_observed"
    if compact in {"wiki_compiled", "third_party_series", "third_party",
                   "county_aggregate_derived", "derived_sector_amount"}:
        return "derived_non_observed"
    if compact in {"proxy_ntl_pop", "proxy_anchor"}:
        return "model_prediction"
    if STATUS_MODEL_RE.search(compact):
        return "model_prediction"
    if compact in _OBSERVED_STATUS_EXACT:
        return "observed_reported"
    if compact.startswith(("reported_", "observed_", "official_", "compiled_", "actual_")):
        return "observed_reported"
    return "unknown"


def is_usable_amount(value_kind: str, status_class: str) -> bool:
    return value_kind == "amount" and status_class in USABLE_STATUS_CLASSES


def norm_str_array(arr: pa.Array, upper: bool = False) -> pa.Array:
    t = arr.type
    if not (pa.types.is_string(t) or pa.types.is_large_string(t)):
        try:
            arr = pc.cast(arr, pa.string(), safe=False)
        except Exception:
            vals = []
            for v in arr.to_pylist():
                vals.append(None if v is None else str(v))
            arr = pa.array(vals, type=pa.string())
    arr = pc.utf8_trim_whitespace(arr)
    if upper:
        arr = pc.utf8_upper(arr)
    return arr


def cast_int64_array(arr: pa.Array) -> pa.Array:
    try:
        if pa.types.is_integer(arr.type):
            return pc.cast(arr, pa.int64(), safe=False)
        return pc.cast(arr, pa.int64(), safe=False)
    except Exception:
        vals = []
        for v in arr.to_pylist():
            if v is None or isinstance(v, bool):
                vals.append(None)
                continue
            try:
                s = str(v).strip()
                if s == "":
                    vals.append(None)
                else:
                    try:
                        vals.append(int(s))
                    except Exception:
                        f = float(s)
                        vals.append(int(f) if f.is_integer() else None)
            except Exception:
                vals.append(None)
        return pa.array(vals, type=pa.int64())


def cast_float64_array(arr: pa.Array) -> pa.Array:
    try:
        return pc.cast(arr, pa.float64(), safe=False)
    except Exception:
        vals = []
        for v in arr.to_pylist():
            if v is None:
                vals.append(None)
                continue
            try:
                s = str(v).strip()
                vals.append(None if s == "" else float(s))
            except Exception:
                vals.append(None)
        return pa.array(vals, type=pa.float64())


def read_records(path: Path, columns: Iterable[str] | None = None) -> list[dict]:
    """Read a small CSV or Parquet reference table into a list of dicts."""
    path = Path(path)
    if path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f))
    table = pq.read_table(path, columns=list(columns) if columns else None)
    return table.to_pylist()


def load_priority(path: Path) -> tuple[dict[str, tuple[int, str, str]], list[dict]]:
    rows = read_records(path)
    out: dict[str, tuple[int, str, str]] = {}
    for r in rows:
        sd = str(r.get("source_dir", "")).strip()
        if not sd:
            continue
        try:
            rank = int(float(str(r.get("priority_rank", "1000")).strip()))
        except Exception:
            rank = 1000
        out[sd] = (rank, str(r.get("priority_label", "")).strip(), str(r.get("rationale", "")).strip())
    return out, rows


def priority_for(source_dir: str, priorities: dict[str, tuple[int, str, str]]) -> tuple[int, str, str]:
    if source_dir in priorities:
        return priorities[source_dir]
    m = re.match(r"^(\d{2})_", source_dir)
    rank = 900 + int(m.group(1)) if m else 999
    return (rank, "unregistered_source_directory", "No explicit row in source_priority.csv; deterministic fallback rank pending review.")


def discover_source_dirs(root: Path) -> list[Path]:
    out = []
    for p in sorted(root.iterdir(), key=lambda x: x.name):
        if not p.is_dir():
            continue
        m = re.match(r"^(\d{2})_", p.name)
        if not m or int(m.group(1)) >= 90:
            continue
        out.append(p)
    return out


def discover_clean_files(source_dir: Path) -> list[Path]:
    clean = source_dir / "clean"
    if not clean.exists() or not clean.is_dir():
        return []
    files = []
    for p in sorted(clean.rglob("*.parquet"), key=lambda x: x.as_posix()):
        if p.is_file() and not p.name.startswith("~$"):
            files.append(p)
    return files


def discover_level_crosswalk(root: Path, explicit: str | None) -> Path | None:
    if explicit:
        p = Path(explicit)
        return p if p.exists() else None
    candidates = [
        root / "level_crosswalk" / "level_crosswalk.parquet",
        root / "level_crosswalk" / "level_crosswalk.csv",
        root / "level_crosswalk" / "clean" / "level_crosswalk.parquet",
        root / "level_crosswalk" / "clean" / "level_crosswalk.csv",
        root / "level_crosswalk" / "audit" / "level_crosswalk.parquet",
        root / "level_crosswalk" / "audit" / "level_crosswalk.csv",
    ]
    for p in candidates:
        if p.exists() and p.is_file():
            return p
    return None


def discover_region_universe(root: Path, explicit: str | None) -> Path | None:
    if explicit:
        p = Path(explicit)
        return p if p.exists() else None
    candidates = [
        root / "level_crosswalk" / "region_universe.parquet",
        root / "level_crosswalk" / "region_universe.csv",
        root / "level_crosswalk" / "clean" / "region_universe.parquet",
        root / "level_crosswalk" / "clean" / "region_universe.csv",
        root / "level_crosswalk" / "audit" / "region_universe.parquet",
        root / "level_crosswalk" / "audit" / "region_universe.csv",
    ]
    for p in candidates:
        if p.exists() and p.is_file():
            return p
    return None


def _first_key(row: dict, names: Iterable[str]):
    for n in names:
        if n in row and str(row[n]).strip() != "":
            return row[n]
    return None


def _to_int_or_none(v) -> int | None:
    if v is None:
        return None
    try:
        s = str(v).strip()
        if s == "" or s.lower() in {"nan", "none", "null", "na"}:
            return None
        f = float(s)
        return int(f) if f.is_integer() else None
    except Exception:
        return None


def _parse_bool(v) -> bool | None:
    if v is None:
        return None
    s = str(v).strip().lower()
    if s in {"1", "true", "yes", "y", "t", "verified", "confirmed"}:
        return True
    if s in {"0", "false", "no", "n", "f", "unverified", "unconfirmed"}:
        return False
    return None


def parse_native_level_numeric(native_level: Any) -> int | None:
    """Parse source native_level labels (NUTS3/TL3/SR2/COUNTRY/CTRY/GADM_ADM1) to 0-3.
    Used only to match verified verified level crosswalk rules in approved 04/05/09 sources; the
    source `level` column remains untouched in source_level_raw."""
    s = str(native_level or "").strip().upper()
    if not s:
        return None
    s = re.sub(r"\s+", "_", s)
    if s in {"0", "1", "2", "3"}:
        return int(s)
    if re.search(r"(COUNTRY|CTRY|NATIONAL|NATION|PAIS|PAÍS|NUTS0|TL0|ADM0|LEVEL0)", s):
        return 0
    m = re.search(r"(?:NUTS|TL|SR|ADM|LEVEL)[_ -]?([0-3])(?!\d)", s)
    if m:
        return int(m.group(1))
    return None


class LevelCrosswalk:
    """Optional conservative verified level crosswalk crosswalk.

    A source level is changed ONLY when a matching rule is explicitly marked
    reliable/verified. Otherwise the original level (including -1) is retained.
    """

    RELIABLE_STATUS = {
        "verified", "confirmed", "approved", "accepted", "reliable", "ok",
        "pass", "passed", "high", "high_confidence", "validated",
    }
    UNRELIABLE_STATUS = {
        "unverified", "unconfirmed", "unresolved", "uncertain", "unknown",
        "low", "low_confidence", "rejected", "reject", "hold", "pending",
        "ambiguous", "not_verified", "not_checked",
    }

    DEFAULT_ALLOWED_SOURCE_DIRS = {"04_eurostat", "05_oecd", "09_ardeco"}

    def __init__(self, path: Path | None, allowed_source_dirs: set[str] | None = None):
        self.path = path
        self.sha256 = None
        self.rules: list[dict] = []
        self.by_geo: dict[str, list[dict]] = {}
        self.by_geo_upper: dict[str, list[dict]] = {}
        self.load_error: str | None = None
        self.rule_count_raw = 0
        self.allowed_source_dirs = (self.DEFAULT_ALLOWED_SOURCE_DIRS
                                    if allowed_source_dirs is None else set(allowed_source_dirs))
        if path is None:
            return
        try:
            self.sha256 = sha256_file(path)
            rows = read_records(path)
            self.rule_count_raw = len(rows)
            for r in rows:
                geo = _first_key(r, ["geo_id", "source_geo_id", "region_id", "code"])
                if geo is None:
                    continue
                verified = _first_key(r, [
                    "verified_level", "mapped_level", "level_verified", "final_level",
                    "verified_admin_level", "level",
                ])
                vl = _to_int_or_none(verified)
                if vl not in ALLOWED_LEVELS:
                    continue
                raw_level = _to_int_or_none(_first_key(r, [
                    "raw_level", "source_level", "original_level", "native_level",
                    "reported_level",
                ]))
                year_from = _to_int_or_none(_first_key(r, [
                    "year_from", "valid_from", "from_year", "start_year", "year_min",
                ]))
                year_to = _to_int_or_none(_first_key(r, [
                    "year_to", "valid_to", "to_year", "end_year", "year_max",
                ]))

                verified_flag = _parse_bool(_first_key(r, [
                    "verified", "is_verified", "reliable", "is_reliable", "accepted",
                ]))
                status_val = _first_key(r, [
                    "verification_status", "status", "confidence", "confidence_level",
                    "review_status", "rule_status",
                ])
                status_s = str(status_val).strip().lower() if status_val is not None else ""
                confidence = str(_first_key(r, ["confidence", "confidence_level"]) or "").strip().lower()

                reliable = False
                if verified_flag is True:
                    reliable = True
                elif verified_flag is False:
                    reliable = False
                elif status_s in self.RELIABLE_STATUS:
                    reliable = True
                elif status_s in self.UNRELIABLE_STATUS:
                    reliable = False
                elif confidence in self.RELIABLE_STATUS:
                    reliable = True
                elif confidence in self.UNRELIABLE_STATUS:
                    reliable = False
                else:
                    # No explicit verification marker: be conservative.
                    reliable = False

                rule = {
                    "source_dir": str(_first_key(r, ["source_dir", "source", "source_group"]) or "*").strip(),
                    "geo_id": str(geo).strip(),
                    "raw_level": raw_level,
                    "year_from": year_from,
                    "year_to": year_to,
                    "verified_level": vl,
                    "reliable": reliable,
                    "status": status_s,
                    "rule_version": str(_first_key(r, [
                        "rule_version", "version", "crosswalk_version", "boundary_version",
                    ]) or "").strip(),
                    "note": str(_first_key(r, [
                        "note", "reason", "basis", "rule_note", "comment",
                    ]) or "").strip(),
                    "country_iso3": str(_first_key(r, ["country_iso3", "iso3", "country"]) or "").strip().upper(),
                    "code_dictionary": str(_first_key(r, ["code_dictionary", "dictionary"]) or "").strip(),
                    "grid_family": str(_first_key(r, ["grid_family"]) or "").strip(),
                    "mapping_class": str(_first_key(r, ["mapping_class", "domain_class"]) or "").strip().lower(),
                }
                self.rules.append(rule)
                self.by_geo.setdefault(rule["geo_id"], []).append(rule)
                self.by_geo_upper.setdefault(rule["geo_id"].upper(), []).append(rule)
        except Exception as exc:  # keep build alive; fall back to identity
            self.load_error = f"{type(exc).__name__}: {exc}"
            self.rules = []
            self.by_geo = {}
            self.by_geo_upper = {}

    def map(self, source_dir: str, geo_id: str, raw_level: int, year: int,
            iso3: str = "", version_hints: list[str] | None = None,
            native_level_num: int | None = None, level_mismatch: bool = False) -> dict:
        if self.path is None:
            return {
                "level": raw_level, "mapped": False,
                "status": "no_crosswalk_file_identity",
                "rule_version": "", "note": "No verified level crosswalk crosswalk file found; original level retained.",
            }
        if source_dir not in self.allowed_source_dirs:
            return {
                "level": raw_level, "mapped": False,
                "status": "source_dir_not_in_crosswalk_scope_identity",
                "rule_version": "",
                "note": "verified level crosswalk crosswalk application is restricted to verified 04/05/09 sources; original level retained for this source_dir.",
            }
        if self.load_error:
            return {
                "level": raw_level, "mapped": False,
                "status": "crosswalk_load_error_identity",
                "rule_version": "", "note": f"Crosswalk load error: {self.load_error}",
            }
        if level_mismatch:
            return {
                "level": raw_level, "mapped": False,
                "status": "level_mismatch_true_identity",
                "rule_version": "",
                "note": "Source extension level_mismatch=True; original level retained pending source-version review.",
            }
        match_level = native_level_num if native_level_num is not None else raw_level
        g = (geo_id or "").strip()
        cands = self.by_geo.get(g)
        if not cands:
            cands = self.by_geo_upper.get(g.upper(), [])
        if not cands:
            return {
                "level": raw_level, "mapped": False,
                "status": "no_crosswalk_rule_identity",
                "rule_version": "", "note": "No crosswalk rule for this geo_id; original level retained.",
            }
        import re as _re
        hint_years = set(_re.findall(r"(?:19|20)\d{2}", " ".join(str(x) for x in (version_hints or []))))
        iso_u = (iso3 or "").strip().upper()
        matched = []
        for rule in cands:
            if rule["source_dir"] not in ("*", "", source_dir):
                continue
            if rule["raw_level"] is not None and rule["raw_level"] != match_level:
                continue
            if rule["year_from"] is not None and year < rule["year_from"]:
                continue
            if rule["year_to"] is not None and year > rule["year_to"]:
                continue
            if rule.get("country_iso3") and iso_u and rule["country_iso3"] != iso_u:
                continue
            rule_years = set(_re.findall(r"(?:19|20)\d{2}", rule.get("code_dictionary", "") + " " + rule.get("grid_family", "")))
            if rule_years and hint_years and not (rule_years & hint_years):
                continue
            matched.append(rule)
        if not matched:
            return {
                "level": raw_level, "mapped": False,
                "status": "no_matching_crosswalk_rule_identity",
                "rule_version": "", "note": "Crosswalk rules exist for geo_id but not for this source/raw_level/year; original level retained.",
            }
        reliable = [r for r in matched if r["reliable"]]
        if not reliable:
            v = matched[0]
            return {
                "level": raw_level, "mapped": False,
                "status": "crosswalk_present_but_unverified_retained",
                "rule_version": v["rule_version"],
                "note": "Crosswalk rule exists but lacks verified/confirmed marker; original level retained.",
            }
        levels = sorted({r["verified_level"] for r in reliable})
        versions = sorted({r["rule_version"] for r in reliable if r["rule_version"]})
        ver = ";".join(versions)
        if len(levels) > 1:
            return {
                "level": raw_level, "mapped": False,
                "status": "ambiguous_verified_rules_retained",
                "rule_version": ver,
                "note": f"Verified rules conflict on level {levels}; original level retained.",
            }
        new_level = levels[0]
        # National whole-country placeholders / same-domain aliases must not be
        # promoted into independent country-level facts; keep original level.
        if any(r.get("mapping_class") in {"national_whole_country", "same_domain_alias_statistical"} for r in reliable) and raw_level == -1 and new_level == 0:
            return {
                "level": raw_level, "mapped": False,
                "status": "national_alias_level_not_upgraded_identity",
                "rule_version": ver,
                "note": "Verified rule classifies this as a national whole-country / same-domain alias; not upgraded to an independent country-level fact; original level -1 retained.",
            }
        if new_level == raw_level:
            return {
                "level": raw_level, "mapped": False,
                "status": "verified_rule_confirms_original_level",
                "rule_version": ver,
                "note": f"Verified crosswalk confirms original level {raw_level} (native_level_num={native_level_num}, match_level={match_level}).",
            }
        note = reliable[0].get("note", "")
        return {
            "level": new_level, "mapped": True,
            "status": "mapped_by_verified_crosswalk",
            "rule_version": ver,
            "note": f"Mapped source_level_raw={raw_level}->final={new_level} by verified verified level crosswalk crosswalk (native_level_num={native_level_num}, match_level={match_level}). {note}".strip(),
        }


class RegionUniverse:
    """Optional expected-region universe for distinguishing presence vs full coverage.

    Accepted columns: geo_id, entity_key/iso3, level, optional valid_from/valid_to
    (or year_from/year_to). If absent, release only reports presence and marks
    full_coverage_verified=False (never infers full coverage from one region).
    """

    def __init__(self, path: Path | None):
        self.path = path
        self.sha256 = None
        self.load_error: str | None = None
        self.entries: list[dict] = []
        self.keys: set[tuple[str, int]] = set()
        if path is None:
            return
        try:
            self.sha256 = sha256_file(path)
            for r in read_records(path):
                geo = _first_key(r, ["geo_id", "region_id", "code"])
                ent = _first_key(r, ["entity_key", "iso3", "country_iso3", "iso3_code"])
                lvl = _to_int_or_none(_first_key(r, ["level", "admin_level"]))
                if geo is None or ent is None or lvl not in (1, 2, 3):
                    continue
                item = {
                    "entity_key": str(ent).strip().upper(),
                    "level": lvl,
                    "geo_id": str(geo).strip(),
                    "year_from": _to_int_or_none(_first_key(r, ["valid_from", "year_from", "from_year", "start_year"])),
                    "year_to": _to_int_or_none(_first_key(r, ["valid_to", "year_to", "to_year", "end_year"])),
                }
                self.entries.append(item)
                self.keys.add((item["entity_key"], lvl))
        except Exception as exc:
            self.load_error = f"{type(exc).__name__}: {exc}"
            self.entries = []

    def expected(self, entity_key: str, level: int, year: int) -> set[str] | None:
        if self.path is None or self.load_error:
            return None
        ek = (entity_key or "").upper()
        if (ek, level) not in self.keys:
            # No universe entries for this entity-level: unknown expected set,
            # not a verified empty set. Presence must not be called full coverage.
            return None
        out = set()
        for e in self.entries:
            if e["entity_key"] != ek or e["level"] != level:
                continue
            if e["year_from"] is not None and year < e["year_from"]:
                continue
            if e["year_to"] is not None and year > e["year_to"]:
                continue
            out.add(e["geo_id"])
        return out


def load_catalog(path: Path) -> tuple[list[dict], dict[str, str]]:
    """Return catalog rows and lookup map alt_code/name -> entity_key."""
    rows = read_records(path)
    lookup: dict[str, str] = {}
    required = {"entity_key", "iso3", "wb_code", "un_code", "name_en"}
    if not rows or not required.issubset(set(rows[0].keys())):
        raise RuntimeError(f"Entity catalog missing required columns: {sorted(required)}; got {list(rows[0].keys()) if rows else []}")
    for r in rows:
        ek = str(r["entity_key"]).strip()
        for col in ("entity_key", "iso3", "wb_code", "un_code"):
            v = str(r.get(col, "") or "").strip()
            if v:
                lookup[v] = ek
                lookup[v.upper()] = ek
        nm = str(r.get("name_en", "") or "").strip()
        if nm:
            lookup[nm] = ek
            lookup[norm_name(nm)] = ek
    return rows, lookup


def resolve_entity_key(iso3: str, geo_id: str, level: int, lookup: dict[str, str],
                       geo_name: str = "") -> tuple[str, bool]:
    """Return (entity_key, is_observed_extra). Unknown ISO3 becomes OBS:<ISO3>.
    Alias/full-name fallback consolidates known variants (e.g. Kosovo XK/UVK/211)."""
    iso = (iso3 or "").strip().upper()
    gid = (geo_id or "").strip()
    gname = (geo_name or "").strip()
    if iso:
        if iso in lookup:
            return lookup[iso], False
        if gname:
            nm = norm_name(gname)
            if nm in lookup:
                return lookup[nm], False
        return f"OBS:{iso}", True
    if gid:
        if gid in lookup:
            return lookup[gid], False
        if gid.upper() in lookup:
            return lookup[gid.upper()], False
        nm = norm_name(gid)
        if nm in lookup:
            return lookup[nm], False
    if gname:
        nm = norm_name(gname)
        if nm in lookup:
            return lookup[nm], False
    if gid and level == 0:
        return f"OBS:{gid}", True
    return "", False


def array_to_string_list(arr: pa.Array) -> list:
    return arr.to_pylist()
