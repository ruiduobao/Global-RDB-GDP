# -*- coding: utf-8 -*-
"""Portable CEPALSTAT regional accounts cleaner.

Ported core algorithms from the project's original Latin-America cleaner:
- indicator metadata parsing: currency (USD vs local), scale, price method
  (current / constant base year / chained) from title/unit/note rules;
- source footnote handling with leading-year applicability and note categories
  (preliminary / estimate / provisional / special_geography /
  classification_overlap / statistical_discrepancy / availability / other);
- sector classification: B1GQ -> TOTAL/GDP, B1g -> TOTAL/GVA (never GDP),
  D21/D_21X31/P119 -> auxiliary tax/FISIM rows, single ISIC sections/divisions
  as ISIC_<code>, CEPALSTAT combination aggregates as AGG_<code>;
- hierarchy depth from source geography parents (one country root per indicator);
- base-year conflict freezing: for configured (keep, compare, year) pairs,
  rows whose value differs from or lacks the comparator are removed from the
  main panel, never altered, and returned frozen with reasons;
- no derived A/I/S aggregates are constructed; sector_bucket is classification only.

Input contract (under --root, default CWD):
  inputs/latam/config.json     country_tokens, country_names, local_currency,
      indicator_country_override, base_year_overrides, price_method_overrides,
      excluded_indicators, conflict_pairs (optional)
  inputs/latam/catalog.json    {"indicators":[{"indicator_id": int, "country_token": str}]}
  inputs/latam/cepalstat_ind_<id>/indicator_<id>.json   downloaded indicator payload
Outputs:
  clean/cepalstat_latam_subnational_gdp_1992_latest.parquet
  auxiliary/cepalstat_taxes_fisim.parquet
  auxiliary/cepalstat_qa_frozen_conflicts.parquet
  manifests/cepalstat_build_summary.json
Run: python -I cepalstat_latam_clean.py --root /path/to/data_root
Deps: numpy, pandas, pyarrow.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from common import write_parquet_atomic  # noqa: E402

SOURCE_KEY = "cepalstat_subnat"
START_YEAR = 1992
NOTE_CATEGORIES = ["preliminary", "estimate", "provisional", "special_geography",
                   "classification_overlap", "statistical_discrepancy", "availability", "other"]
FLAG_COLUMNS = ["flag_%s" % c for c in NOTE_CATEGORIES]
BASE_COLUMNS = ["source", "geo_id", "geo_name", "iso3", "level", "parent_id", "year",
                "sector", "measure", "price", "unit", "value", "status"]
EXTRA_COLUMNS = ["indicator_id", "native_level", "sector_code_raw",
                 "sector_name", "sector_name_raw", "sector_bucket", "currency",
                 "currency_basis", "scale", "unit_raw", "price_method", "base_year",
                 "classification_note"]
NOTE_COLUMNS = (["quality_flag", "quality_note", "note_flags"] + FLAG_COLUMNS
                + ["source_note_ids", "applied_note_ids", "source_note_text",
                   "status_note_ids", "status_note_text"])
ALL_COLUMNS = BASE_COLUMNS + ["redistribution"] + EXTRA_COLUMNS + NOTE_COLUMNS

# Archive-layout adapter defaults: match the project's frozen CEPALSTAT audit.
# These are parameter mappings only; no raw data or downstream URLs are bundled.
DEFAULT_ARCHIVE_CONFIG = {
    "country_tokens": {
        "ARGENTINA": "ARG", "BOLIVIA": "BOL", "BRAZIL": "BRA", "BRASIL": "BRA",
        "CHILE": "CHL", "COLOMBIA": "COL", "ECUADOR": "ECU", "GUATEMALA": "GTM",
        "MEXICO": "MEX", "PANAMA": "PAN", "PERU": "PER", "URUGUAY": "URY",
    },
    "country_names": {
        "ARG": "Argentina", "BOL": "Bolivia (Plurinational State of)", "BRA": "Brazil",
        "CHL": "Chile", "COL": "Colombia", "ECU": "Ecuador", "GTM": "Guatemala",
        "MEX": "Mexico", "PAN": "Panama", "PER": "Peru", "URY": "Uruguay",
    },
    "local_currency": {
        "ARG": "ARS", "BOL": "BOB", "BRA": "BRL", "CHL": "CLP", "COL": "COP",
        "ECU": "USD", "GTM": "GTQ", "MEX": "MXN", "PAN": "PAB", "PER": "PEN", "URY": "UYU",
    },
    "native_level": {
        "ARG": "provincia", "BOL": "departamento", "BRA": "estado", "CHL": "región",
        "COL": "departamento", "ECU": "provincia", "GTM": "departamento",
        "MEX": "entidad federativa", "PAN": "provincia", "PER": "departamento", "URY": "departamento",
    },
    "native_level_special": [
        [["ARG", "Ciudad Autónoma de Buenos Aires"], "ciudad autónoma"],
        [["BRA", "Distrito Federal"], "distrito federal"],
        [["COL", "Bogotá, Distrito Capital"], "distrito capital"],
    ],
    "indicator_country_override": {"5048": "PER"},
    "base_year_overrides": {"5035": 2010, "4950": 2018, "4955": 2018},
    "price_method_overrides": {"4998": "chained"},
    "excluded_indicators": {
        "4949": "Ecuador duplicate of retained local-currency 4948: values are key-by-key identical (USD is local currency).",
        "4950": "Ecuador scale-conflict duplicate of retained 4951: 4950 is approximately 1/1000 of 4951 for 3,836 non-zero keys (14 zero keys equal) and has a unit/value conflict; 4951 is retained unchanged, subject to 2018 base-year verification and conflict freezing.",
        "4952": "Ecuador duplicate of retained local-currency 4954: values are key-by-key identical (USD is local currency).",
        "4953": "Ecuador duplicate of retained local-currency 4955: values are key-by-key identical (USD is local currency).",
    },
    "indicator_quality_overrides": {
        "4951": {"flag": "ecuador_scale_verified",
                 "note": "Original 4951/4955 series retained; 2018 base-year values and implied population were verified. Unverifiable/conflicting 2018 rows are frozen separately."},
        "4955": {"flag": "ecuador_scale_verified",
                 "note": "Original 4951/4955 series retained; 2018 base-year values and implied population were verified. Unverifiable/conflicting 2018 rows are frozen separately."},
    },
    "root_geo_id": 84443,
    "conflict_pairs": [[4951, 4948], [4955, 4954]],
    "conflict_year": 2018,
    "license_status": "restricted_noncommercial_internal_use",
}


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def clean_text(value) -> str:
    text = "" if value is None else str(value)
    return re.sub(r"\s+", " ", text.replace("\xa0", " ")).strip()


def note_applicable_years(description: str) -> set:
    """Leading year or year range in a footnote; empty means not year-limited."""
    d = clean_text(description)
    m = re.match(r"^between\s+((?:19|20)\d{2})\s+and\s+((?:19|20)\d{2})", d, re.I)
    if m:
        return set(range(int(m.group(1)), int(m.group(2)) + 1))
    m = re.match(r"^(?:for\s+)?((?:19|20)\d{2})(?:\s+and\s+((?:19|20)\d{2}))?\b", d, re.I)
    if m:
        years = {int(m.group(1))}
        if m.group(2):
            years.add(int(m.group(2)))
        return years
    return set()


def classify_note(description: str) -> set:
    t = clean_text(description).lower()
    out = set()
    if "preliminar" in t or "preliminary" in t:
        out.add("preliminary")
    if "estimat" in t or "estimaci" in t:
        out.add("estimate")
    if "provisional" in t:
        out.add("provisional")
    geography = any(x in t for x in ["geographical structure", "comarca", "bio bio", "ñuble",
                                     "provincies", "province includes", "provincial level considers"])
    if geography:
        out.add("special_geography")
    overlap = any(x in t for x in ["activity m=", "activities include", "non-market production",
                                   "source titles"])
    if not geography and "includes" in t:
        overlap = True
    if overlap:
        out.add("classification_overlap")
    if "statistical discrepancy" in t:
        out.add("statistical_discrepancy")
    if "not available" in t or "national level only" in t:
        out.add("availability")
    if not out:
        out.add("other")
    return out


def row_note_fields(raw_note_ids, year: int, footnotes: dict) -> dict:
    ids = [x.strip() for x in str(raw_note_ids or "").split(",") if x.strip()]
    applied, texts, categories, estimate_ids, estimate_texts = [], [], set(), [], []
    for nid in ids:
        desc = footnotes.get(nid, "")
        yrs = note_applicable_years(desc)
        if yrs and year not in yrs:
            continue
        applied.append(nid)
        if desc:
            texts.append(desc)
        cats = classify_note(desc)
        categories |= cats
        if "estimate" in cats:
            estimate_ids.append(nid)
            if desc:
                estimate_texts.append(desc)
    ordered = [c for c in NOTE_CATEGORIES if c in categories]
    fields = {"note_flags": ";".join(ordered), "source_note_ids": ";".join(ids),
              "applied_note_ids": ";".join(applied), "source_note_text": " | ".join(texts),
              "status_note_ids": ";".join(estimate_ids), "status_note_text": " | ".join(estimate_texts)}
    for cat in NOTE_CATEGORIES:
        fields["flag_%s" % cat] = cat in categories
    return fields


def parse_scale(unit: str) -> str:
    u = unit.lower().strip()
    if u.startswith("thousand"):
        return "thousand"
    if u.startswith("million"):
        return "million"
    if u.startswith("billion"):
        return "billion"
    return "unit"


def parse_indicator(item: dict, payload: dict, config: dict) -> dict:
    iid = int(item["indicator_id"])
    body = payload["body"]
    meta = body["metadata"]
    title = clean_text(meta.get("indicator_name", item.get("title", "")))
    unit_raw = clean_text(meta.get("unit", ""))
    note = clean_text(meta.get("note", ""))
    title_l = title.lower()
    ctok_map = {str(k).upper(): v for k, v in config.get("country_tokens", {}).items()}
    override = {int(k): v for k, v in config.get("indicator_country_override", {}).items()}
    iso3 = override.get(iid)
    if iso3 is None:
        ctok = clean_text(item.get("country_token", title.split(" ")[0] if title else "")).upper()
        iso3 = ctok_map.get(ctok)
    if iso3 is None:
        raise ValueError("Cannot infer country for indicator %d: title=%r" % (iid, title))
    country_names = config.get("country_names", {})
    local_currency = config.get("local_currency", {})
    is_pc = bool(re.search(r"per\s+capita|per\s+inhabitant|per\s+c[aá]pita", title_l))
    is_usd = ("dollar" in title_l) or ("dolar" in title_l) or ("dólar" in title_l)
    currency_basis = "usd" if is_usd else "local"
    currency = "USD" if is_usd else local_currency.get(iso3, "")
    if not currency:
        raise ValueError("local currency unknown for %s (indicator %d)" % (iso3, iid))
    scale = parse_scale(unit_raw)
    base_overrides = {int(k): int(v) for k, v in config.get("base_year_overrides", {}).items()}
    pm_overrides = {int(k): v for k, v in config.get("price_method_overrides", {}).items()}
    if "current prices" in title_l:
        price_method, base_year = "current", None
    else:
        if "chained" in title_l or "rolling-year" in title_l or "chained volume" in note.lower():
            price_method = "chained"
        else:
            price_method = "constant"
        ym = re.search(r"\b(?:of|de)\s+((?:19|20)\d{2})\b", unit_raw, re.I)
        if ym is None:
            ym = re.search(r"\bwith\s+((?:19|20)\d{2})\b", title, re.I)
        if ym is not None:
            base_year = int(ym.group(1))
        elif iid in base_overrides:
            base_year = int(base_overrides[iid])
        elif is_usd:
            base_year = 2018
        else:
            raise ValueError("Cannot infer base year for indicator %d: unit=%r" % (iid, unit_raw))
    price_method = pm_overrides.get(iid, price_method)
    if price_method == "current":
        price, base_year = "current", None
    else:
        price = "constant_%s" % base_year
    excluded = {int(k): v for k, v in config.get("excluded_indicators", {}).items()}
    return {"indicator_id": iid, "country_token": item.get("country_token", ""), "iso3": iso3,
            "country_name": country_names.get(iso3, iso3), "title": title, "unit_raw": unit_raw,
            "currency": currency, "currency_basis": currency_basis, "scale": scale,
            "unit_std": "%s_%s" % (currency, scale), "price": price, "price_method": price_method,
            "base_year": base_year, "is_pc": is_pc, "note": note,
            "has_gdp_code": False, "included": iid not in excluded,
            "exclusion_reason": excluded.get(iid, "")}


def standardize_sector_code(code: str) -> str:
    """Prefix source codes so accommodation (ISIC I) cannot be mistaken for industry."""
    if code in {"B1GQ", "B1g", "D21", "D_21X31", "D21X31", "P119"}:
        return code
    if re.fullmatch(r"[A-T]", code) or re.fullmatch(r"[A-T]\d{2}", code):
        return "ISIC_%s" % code
    return "AGG_%s" % code


def classify_sector(code: str, raw_name: str, iso3: str, is_pc: bool):
    """Return sector, measure, sector_name, bucket, note, is_auxiliary."""
    raw_name = clean_text(raw_name)
    note, is_aux = "", False
    if code == "B1GQ":
        sector, measure, sector_name, bucket = "TOTAL", "GDP", "Gross domestic product", "TOTAL"
    elif code == "B1g":
        sector, measure, sector_name, bucket = "TOTAL", "GVA", "Gross value added", "TOTAL"
        if iso3 == "PER":
            note = ("Peru source B1g ('Value added, gross') is retained as GVA per SNA code. Its value "
                    "exceeds the sum of listed industries by a residual consistent with net taxes; "
                    "do not interpret it as market-price GDP.")
    elif code in ("D_21X31", "D21X31"):
        sector, measure = code, "TAX_LESS_SUBSIDIES"
        sector_name, bucket, is_aux = raw_name.replace(" menus ", " minus "), "OTHER", True
    elif code == "D21":
        sector, measure, sector_name, bucket, is_aux = code, "TAXES_ON_PRODUCTS", raw_name, "OTHER", True
    elif code == "P119":
        sector, measure, sector_name, bucket, is_aux = code, "FISIM", raw_name, "OTHER", True
    else:
        sector, measure, sector_name = standardize_sector_code(code), "GVA", raw_name
        if code == "A_B":
            bucket = "OTHER"
        elif code.startswith("A"):
            bucket = "A"
        elif re.match(r"^[B-F]", code):
            bucket = "I"
        elif re.match(r"^[G-T]", code):
            bucket = "S"
        else:
            bucket = "OTHER"
    if is_pc:
        measure = "%s_PC" % measure
    return sector, measure, sector_name, bucket, note, is_aux


def build_indicator_frame(cfg: dict, payload: dict, config: dict, root_geo_id=None,
                          start_year: int = START_YEAR):
    body = payload["body"]
    dims = body["dimensions"]
    by_name = {d["name"]: d for d in dims}
    geo_dim = by_name.get("Subnational administrative division")
    year_dim = by_name.get("Years__ESTANDAR")
    act_dim = by_name.get("Economic activity")
    if not geo_dim or not year_dim or not act_dim:
        raise ValueError("Unexpected dimensions for indicator %s: %s" % (
            cfg["indicator_id"], list(by_name)))
    geo_members = {int(m["id"]): m for m in geo_dim["members"]}
    year_members = {int(m["id"]): int(m["name"]) for m in year_dim["members"]}
    act_members = {int(m["id"]): clean_text(m["name"]) for m in act_dim["members"]}
    footnotes = {str(f.get("id")): clean_text(f.get("description", ""))
                 for f in (body.get("footnotes", []) or [])}
    root_id = root_geo_id if root_geo_id is not None else config.get("root_geo_id")
    from functools import lru_cache
    depth_cache = {}

    def depth(gid: int) -> int:
        if gid in depth_cache:
            return depth_cache[gid]
        parent = geo_members[gid].get("parent")
        if parent is None or parent == root_id:
            d = 0
        elif int(parent) in geo_members:
            d = depth(int(parent)) + 1
        else:
            raise ValueError("Unlinked geography %s in indicator %s" % (gid, cfg["indicator_id"]))
        depth_cache[gid] = d
        return d

    for gid in geo_members:
        depth(gid)
    country_geos = [gid for gid in geo_members if depth(gid) == 0]
    if len(country_geos) != 1:
        raise ValueError("Indicator %s has %d country roots" % (cfg["indicator_id"], len(country_geos)))
    act_codes = {}
    for aid, label in act_members.items():
        m = re.match(r"\[([^\]]+)\]\s*(.*)", label)
        if not m:
            raise ValueError("Unparsable activity %r in %s" % (label, cfg["indicator_id"]))
        act_codes[aid] = m.group(1)
    cfg["has_gdp_code"] = "B1GQ" in act_codes.values()
    native_level_map = config.get("native_level", {})
    native_level_special = {}
    raw_special = config.get("native_level_special", {})
    if isinstance(raw_special, dict):
        for key, val in raw_special.items():
            if isinstance(key, (list, tuple)):
                native_level_special[tuple(key)] = val
            elif isinstance(key, str) and "|" in key:
                native_level_special[tuple(key.split("|", 1))] = val
    else:
        for pair in raw_special or []:
            if isinstance(pair, (list, tuple)) and len(pair) == 2:
                native_level_special[tuple(pair[0])] = pair[1]
    quality_overrides = {int(k): v for k, v in config.get("indicator_quality_overrides", {}).items()}
    rows, aux_rows = [], []
    for r in body["data"]:
        val = float(r["value"])
        if not math.isfinite(val):
            continue
        gid = int(r["dim_%s" % geo_dim["id"]])
        year = year_members[int(r["dim_%s" % year_dim["id"]])]
        if year < start_year:
            continue
        aid = int(r["dim_%s" % act_dim["id"]])
        label = act_members[aid]
        code = act_codes[aid]
        raw_name = re.sub(r"^\[[^\]]+\]\s*", "", label)
        sector, measure, sector_name, bucket, class_note, is_aux = classify_sector(
            code, raw_name, cfg["iso3"], cfg["is_pc"])
        gm = geo_members[gid]
        level = depth(gid)
        parent = gm.get("parent")
        if level == 0:
            geo_name, parent_id, native = cfg["country_name"], "", "país"
        else:
            geo_name = clean_text(gm["name"])
            parent_id = str(parent)
            if level == 1:
                native = native_level_special.get(
                    (cfg["iso3"], geo_name), native_level_map.get(cfg["iso3"], "subnational_level_1"))
            else:
                native = "subnational_level_%d" % level
                class_note = (class_note + " " if class_note else "") + (
                    "Native administrative label not verified; level from CEPALSTAT parent chain.")
        note_fields = row_note_fields(r.get("notes_ids"), int(year), footnotes)
        q_override = quality_overrides.get(int(cfg["indicator_id"]), {})
        out_row = {
            "source": SOURCE_KEY, "geo_id": str(gid), "geo_name": geo_name,
            "iso3": cfg["iso3"], "level": int(level), "parent_id": parent_id, "year": int(year),
            "sector": sector, "measure": measure, "price": cfg["price"], "unit": cfg["unit_std"],
            "value": val, "status": "source_estimate" if note_fields["flag_estimate"] else "compilation",
            "redistribution": config.get("license_status", "restricted_internal_use"),
            "indicator_id": int(cfg["indicator_id"]), "native_level": native,
            "sector_code_raw": code, "sector_name": sector_name, "sector_name_raw": raw_name,
            "sector_bucket": bucket, "currency": cfg["currency"],
            "currency_basis": cfg["currency_basis"], "scale": cfg["scale"],
            "unit_raw": cfg["unit_raw"], "price_method": cfg["price_method"],
            "base_year": cfg["base_year"], "classification_note": class_note,
            "quality_flag": q_override.get("flag", ""), "quality_note": q_override.get("note", ""), **note_fields}
        (aux_rows if is_aux else rows).append(out_row)
    footer_n = payload.get("footer", {}).get("records")
    if footer_n is not None and int(footer_n) != len(body["data"]):
        raise ValueError("Indicator %s: footer records %s != rows %s" % (
            cfg["indicator_id"], footer_n, len(body["data"])))
    return pd.DataFrame(rows), pd.DataFrame(aux_rows)


def freeze_baseyear_conflicts(df: pd.DataFrame, conflict_pairs, year: int = 2018):
    """Freeze rows of keep-indicators that mismatch/lack comparator at base year.
    Raw values are never altered; conflicted rows move to a separate frozen table."""
    drop_idx, frozen_parts = [], []
    for pair in conflict_pairs or []:
        keep, comp = int(pair[0]), int(pair[1])
        comp_rows = df[(df["indicator_id"] == comp) & (df["year"] == year)]
        comp_lookup = {(str(r.geo_id), str(r.sector_code_raw)): float(r.value)
                       for r in comp_rows[["geo_id", "sector_code_raw", "value"]].itertuples()}
        keep_rows = df[(df["indicator_id"] == keep) & (df["year"] == year)]
        for idx, row in keep_rows.iterrows():
            key = (str(row["geo_id"]), str(row["sector_code_raw"]))
            expected = comp_lookup.get(key)
            if expected is None:
                reason = "no_%d_counterpart_in_%d" % (year, comp)
                note = (
                    "%d %d sector %s has no counterpart in %d; base-year equality could not be verified; frozen."
                    % (year, keep, row["sector_code_raw"], comp)
                )
            elif float(row["value"]) == expected:
                continue
            else:
                reason = "%d_value_mismatch_vs_%d" % (year, comp)
                note = (
                    "%d %d value differs from %d for the same geography and sector; frozen as a base-year conflict."
                    % (year, keep, comp)
                )
            drop_idx.append(idx)
            frozen = df.loc[[idx]].copy()
            frozen["freeze_reason"] = reason
            frozen["verified_against_indicator"] = comp
            frozen["expected_value"] = float("nan") if expected is None else expected
            frozen["status"] = "frozen_conflict_unusable"
            frozen["quality_flag"] = "frozen_base_year_conflict"
            frozen["quality_note"] = note
            frozen_parts.append(frozen)
    out = df.drop(index=drop_idx).reset_index(drop=True)
    frozen_df = (pd.concat(frozen_parts, ignore_index=True) if frozen_parts
                 else pd.DataFrame(columns=list(df.columns) + ["freeze_reason",
                                                               "verified_against_indicator",
                                                               "expected_value"]))
    return out, frozen_df


def finalize_frame(df: pd.DataFrame) -> pd.DataFrame:
    for col in ALL_COLUMNS:
        if col not in df.columns:
            df[col] = pd.NA
    df = df[ALL_COLUMNS].copy()
    df["year"] = df["year"].astype("int16")
    df["level"] = df["level"].astype("int8")
    df["indicator_id"] = df["indicator_id"].astype("int32")
    df["value"] = df["value"].astype("float64")
    df["base_year"] = pd.to_numeric(df["base_year"], errors="coerce").astype("Int16")
    for col in FLAG_COLUMNS:
        df[col] = df[col].fillna(False).astype(bool)
    for col in ALL_COLUMNS:
        if col not in {"year", "level", "indicator_id", "value", "base_year", *FLAG_COLUMNS}:
            df[col] = df[col].fillna("").astype("string")
    return df.sort_values(["iso3", "geo_id", "year", "indicator_id", "sector_code_raw"],
                          kind="mergesort").reset_index(drop=True)


def _detect_layout(root: Path, layout: str) -> str:
    if layout not in {"auto", "portable", "archive"}:
        raise ValueError("layout must be auto, portable or archive")
    if layout != "auto":
        return layout
    if (root / "manifests" / "indicator_catalog.json").is_file() and (root / "downloads").is_dir():
        return "archive"
    return "portable"


def _load_layout(root: Path, layout: str):
    if layout == "archive":
        config = json.loads(json.dumps(DEFAULT_ARCHIVE_CONFIG))
        catalog_path = root / "manifests" / "indicator_catalog.json"
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
        def payload_path(iid: int) -> Path:
            return root / "downloads" / ("cepalstat_ind_%d" % iid) / ("indicator_%d.json" % iid)
        return config, catalog, payload_path
    in_dir = root / "inputs" / "latam"
    config = json.loads((in_dir / "config.json").read_text(encoding="utf-8"))
    catalog = json.loads((in_dir / "catalog.json").read_text(encoding="utf-8"))
    def payload_path(iid: int) -> Path:
        return in_dir / ("cepalstat_ind_%d" % iid) / ("indicator_%d.json" % iid)
    return config, catalog, payload_path


def build_all(root: Path, out_root=None, layout: str = "auto") -> dict:
    root = Path(root).resolve()
    layout = _detect_layout(root, layout)
    config, catalog, payload_path = _load_layout(root, layout)
    if out_root is None:
        if layout == "archive":
            raise ValueError("archive layout requires an explicit isolated --out-root; refusing to write into source archive")
        out_base = root
    else:
        out_base = Path(out_root).resolve()
        if out_base == root or root in out_base.parents:
            raise ValueError("out-root must be outside the source root/archive")
        prospective = [
            out_base / "clean" / "cepalstat_latam_subnational_gdp_1992_latest.parquet",
            out_base / "auxiliary" / "cepalstat_taxes_fisim.parquet",
            out_base / "manifests" / "cepalstat_build_summary.json",
        ]
        existing = [str(p) for p in prospective if p.exists()]
        if existing:
            raise FileExistsError("refusing to overwrite existing output file(s): " + "; ".join(existing))

    frames, aux_frames = [], []
    n_included = 0
    for item in catalog["indicators"]:
        iid = int(item["indicator_id"])
        payload = json.loads(payload_path(iid).read_text(encoding="utf-8"))
        cfg = parse_indicator(item, payload, config)
        if not cfg["included"]:
            continue
        n_included += 1
        main_df, aux_df = build_indicator_frame(cfg, payload, config,
                                                root_geo_id=config.get("root_geo_id"))
        if not len(main_df):
            raise ValueError("Included indicator %d produced zero clean rows" % iid)
        frames.append(main_df)
        if len(aux_df):
            aux_frames.append(aux_df)
    if not frames:
        raise ValueError("No clean data produced")
    combined_main = finalize_frame(pd.concat(frames, ignore_index=True))
    main, frozen = freeze_baseyear_conflicts(
        combined_main, config.get("conflict_pairs", []), year=int(config.get("conflict_year", 2018)))
    main = finalize_frame(main)
    frozen = frozen.reset_index(drop=True) if len(frozen) else frozen
    aux = (finalize_frame(pd.concat(aux_frames, ignore_index=True)) if aux_frames
           else pd.DataFrame(columns=ALL_COLUMNS))

    clean_path = out_base / "clean" / "cepalstat_latam_subnational_gdp_1992_latest.parquet"
    aux_path = out_base / "auxiliary" / "cepalstat_taxes_fisim.parquet"
    if layout == "archive":
        frozen_path = out_base / "auxiliary" / "qa_ecuador_4951_4955_frozen_conflicts.parquet"
    else:
        frozen_path = out_base / "auxiliary" / "cepalstat_qa_frozen_conflicts.parquet"
    write_parquet_atomic(main, clean_path)
    write_parquet_atomic(aux, aux_path)
    write_parquet_atomic(frozen, frozen_path)
    if layout == "archive":
        frozen.to_csv(out_base / "auxiliary" / "qa_ecuador_4951_4955_frozen_conflicts.csv",
                      index=False, encoding="utf-8-sig")
    summary = {"created_at_utc": utc_now(), "source_key": SOURCE_KEY, "layout": layout,
               "n_catalog_indicators": len(catalog["indicators"]),
               "n_included_indicators": n_included,
               "clean_rows": int(len(main)), "auxiliary_rows": int(len(aux)),
               "frozen_rows": int(len(frozen)),
               "years": [int(main["year"].min()), int(main["year"].max())] if len(main) else [],
               "units": sorted(main["unit"].unique().tolist()),
               "measures": sorted(main["measure"].unique().tolist()),
               "license_status": config.get("license_status", "restricted_internal_use"),
               "clean_path": "clean/cepalstat_latam_subnational_gdp_1992_latest.parquet",
               "auxiliary_path": "auxiliary/cepalstat_taxes_fisim.parquet",
               "frozen_path": frozen_path.relative_to(out_base).as_posix()}
    man = out_base / "manifests"
    man.mkdir(parents=True, exist_ok=True)
    (man / "cepalstat_build_summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("CEPALSTAT: rows=%d aux=%d frozen=%d" % (len(main), len(aux), len(frozen)))
    return summary


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Portable CEPALSTAT regional accounts cleaner")
    ap.add_argument("--root", default=str(Path.cwd()), help="portable input root or archive root")
    ap.add_argument("--out-root", default=None, help="isolated output root (required for archive layout)")
    ap.add_argument("--layout", choices=["auto", "portable", "archive"], default="auto")
    args = ap.parse_args(argv)
    build_all(Path(args.root).resolve(), out_root=args.out_root, layout=args.layout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
