#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Shared constants, portable path resolution and table rules for country tables.

This package rebuilds national annual wide tables from user-supplied cleaned
source tables and a user-supplied entity catalog.  No data, monetary values,
entity lists, local absolute paths or third-party code are stored here.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
from pathlib import Path
from typing import Iterable

import numpy as np
import pandas as pd

MIN_YEAR = 1992
MAX_YEAR = 2026
YEARS = tuple(range(MIN_YEAR, MAX_YEAR + 1))

# Order matches the accepted national annual wide-table schema.
METADATA_FIELDS = [
    "source_geo_code",
    "source_geo_name",
    "scope_caution",
    "source_note",
    "source_version",
    "source_updated",
    "native_indicator_code",
    "native_indicator_name",
    "native_unit",
    "currency",
    "scale",
    "sector_native",
    "sector_method",
    "sector_components",
    "status_basis",
    "status_is_inferred",
    "obs_status_native",
    "footnote_flag",
    "additivity_status",
    "source_file_sha256",
    "overlap_flag",
    "overlap_group",
    "scope_id",
    "scope_relation",
    "is_historical",
    "is_whole_country",
    "price_ref_year",
    "component_proxy_allowed",
]

CLEAN_METADATA_FIELDS = [f for f in METADATA_FIELDS if f != "source_file_sha256"]

CLEAN_REQUIRED_COLUMNS = sorted(set([
    "source", "level", "year", "sector", "measure", "price", "unit",
    "value", "status", "source_geo_code",
] + CLEAN_METADATA_FIELDS))

CATALOG_REQUIRED_COLUMNS = ["entity_key", "iso3", "name_en", "wb_code", "un_code"]

# Table definitions are method/schema rules, not data.
TABLES = {
    "un_2020_constant_usd": {
        "group": "unsd",
        "source_name": "UNSD_AMA",
        "price": "constant_2020",
        "unit": "USD_constant_2020",
        "price_ref_year": "2020",
        "code_column": "un_code",
        "license_status": "UN_Terms_of_Use_reuse_unconfirmed",
        "indicators": (
            ("gdp", "GDP", "TOTAL"),
            ("gva_total", "GVA", "TOTAL"),
            ("gva_a", "GVA", "A"),
            ("gva_i", "GVA", "I"),
            ("gva_s", "GVA", "S"),
        ),
        "residuals": (),
    },
    "un_current_usd": {
        "group": "unsd",
        "source_name": "UNSD_AMA",
        "price": "current",
        "unit": "USD_current",
        "price_ref_year": "",
        "code_column": "un_code",
        "license_status": "UN_Terms_of_Use_reuse_unconfirmed",
        "indicators": (
            ("gdp", "GDP", "TOTAL"),
            ("gva_total", "GVA", "TOTAL"),
            ("gva_a", "GVA", "A"),
            ("gva_i", "GVA", "I"),
            ("gva_s", "GVA", "S"),
        ),
        "residuals": ("gdp_minus_gva", "gva_minus_ais"),
    },
    "wdi_current_lcu": {
        "group": "wdi",
        "source_name": "WDI",
        "price": "current",
        "unit": "LCU_current",
        "price_ref_year": "",
        "code_column": "wb_code",
        "license_status": "CC-BY-4.0_with_World_Bank_additional_terms_and_third_party_caveats",
        "indicators": (
            ("gdp", "GDP", "TOTAL"),
            ("gva_a", "GVA", "A"),
            ("gva_i", "GVA", "I"),
            ("gva_s", "GVA", "S"),
        ),
        "residuals": (),
    },
    "wdi_2021_constant_ppp": {
        "group": "wdi",
        "source_name": "WDI",
        "price": "PPP_constant_2021",
        "unit": "intl$_constant_2021",
        "price_ref_year": "2021",
        "code_column": "wb_code",
        "license_status": "CC-BY-4.0_with_World_Bank_additional_terms_and_third_party_caveats",
        "indicators": (
            ("gdp", "GDP", "TOTAL"),
        ),
        "residuals": (),
    },
}

GROUPS = {
    "wdi": ["wdi_current_lcu", "wdi_2021_constant_ppp"],
    "unsd": ["un_2020_constant_usd", "un_current_usd"],
}

TABLE_ORDER = list(TABLES.keys())

CLEAN_CANDIDATES = {
    "wdi": (
        "01_national/clean/wdi.parquet",
        "clean/wdi.parquet",
        "wdi.parquet",
    ),
    "unsd": (
        "01_national/clean/unsd_ama.parquet",
        "clean/unsd_ama.parquet",
        "unsd_ama.parquet",
    ),
}

OUTPUT_MARKERS = (
    "country_tables_build.json",
    "verification.json",
    "audit_report.json",
)

TRUTHY = {"1", "1.0", "true", "t", "yes", "y"}
FALSY = {"0", "0.0", "false", "f", "no", "n"}

_OBSERVED_STATUSES = {
    "observed", "reported", "compiled", "compiled_raw", "official",
    "official_yearbook", "city_yearbook", "regional_yearbook",
    "provisional", "break_in_time_series", "normal", "actual",
    "intl_official_aggregate", "reported_national",
    "reported_source_compilation", "reported_harmonised",
}


def sha256_file(path: str | os.PathLike) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(1048576), b""):
            h.update(block)
    return h.hexdigest()


def norm_code(value) -> str:
    """Normalize an entity/source code for catalog joins.

    Numeric source codes may arrive as strings with leading zeros, as floats,
    or as integers; letter codes (for example World Bank codes) are unchanged.
    """
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    s = str(value).strip()
    if s and s.replace(".", "", 1).isdigit():
        return str(int(float(s)))
    return s


def normalize_scale(value) -> str:
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    if isinstance(value, (bool, np.bool_)):
        return str(int(value))
    if isinstance(value, (int, np.integer)):
        return str(int(value))
    if isinstance(value, (float, np.floating)):
        if math.isnan(value):
            return ""
        return str(int(value)) if float(value).is_integer() else str(value)
    s = str(value).strip()
    if s.endswith(".0") and s[:-2].lstrip("-").isdigit():
        return s[:-2]
    return s


def format_metadata_value(field: str, value) -> str:
    if field == "scale":
        return normalize_scale(value)
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    return str(value)


def _truthy_series(series: pd.Series) -> pd.Series:
    def one(v) -> bool:
        if pd.isna(v):
            return False
        return str(v).strip().lower() in TRUTHY
    return series.map(one).astype(bool)


def _falsy_series(series: pd.Series) -> pd.Series:
    def one(v) -> bool:
        if pd.isna(v):
            return False
        return str(v).strip().lower() in FALSY
    return series.map(one).astype(bool)


def classify_status_base(status) -> str:
    """Conservative status class matching the repository's integration rule for
    the source statuses used by WDI/UNSD cleaned national tables."""
    if status is None:
        return "unknown"
    try:
        if pd.isna(status):
            return "unknown"
    except (TypeError, ValueError):
        pass
    s = str(status).strip()
    if not s:
        return "unknown"
    sl = s.lower()
    compact = re.sub(r"[\s\-]+", "_", sl)
    if len(sl) == 1:
        if sl == "e":
            return "model_prediction"
        if sl == "d":
            return "observed_definition_differs"
        if sl in {"a", "p", "b"}:
            return "observed_reported"
        if sl in {"m", "n", "w"}:
            return "unavailable"
        return "unknown"
    if "backcast" in compact:
        return "backcast"
    if compact in {"source_estimate", "inferred_estimate"}:
        return "source_estimate"
    if compact == "inferred_projection":
        return "model_prediction"
    if "definition_differs" in compact:
        if "derived" in compact:
            return "derived_non_observed"
        return "observed_definition_differs"
    if "derived" in compact:
        if "estimat" in compact:
            return "model_prediction"
        return "derived_non_observed"
    if compact in {"proxy_ntl_pop", "proxy_anchor"}:
        return "model_prediction"
    if any(tok in compact for tok in (
            "estimate", "projection", "forecast", "interpolat", "extrapolat",
            "predicted", "model")):
        return "model_prediction"
    if compact in _OBSERVED_STATUSES:
        return "observed_reported"
    if compact.startswith(("reported_", "observed_", "official_", "compiled_", "actual_")):
        return "observed_reported"
    return "unknown"


def assign_status_class(df: pd.DataFrame) -> list[str]:
    out: list[str] = []
    for status, value in zip(df["status"].tolist(), df["value"].tolist()):
        cls = classify_status_base(status)
        if cls in {"observed_reported", "observed_definition_differs"}:
            if pd.notna(value) and float(value) == 0.0:
                cls = "zero_value_pending_review"
        out.append(cls)
    return out


def read_catalog(path: str | os.PathLike) -> pd.DataFrame:
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"entity catalog not found: {p}")
    cat = pd.read_csv(p, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    missing = [c for c in CATALOG_REQUIRED_COLUMNS if c not in cat.columns]
    if missing:
        raise ValueError(f"entity catalog missing required columns: {missing}")
    cat = cat.fillna("").copy()
    cat["entity_key"] = cat["entity_key"].astype(str).str.strip()
    if (cat["entity_key"] == "").any():
        raise ValueError("entity catalog contains an empty entity_key")
    if cat["entity_key"].duplicated().any():
        dups = cat.loc[cat["entity_key"].duplicated(), "entity_key"].tolist()[:5]
        raise ValueError(f"entity catalog has duplicate entity_key values: {dups}")
    return cat


def read_clean_parquet(path: str | os.PathLike) -> pd.DataFrame:
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"cleaned source table not found: {p}")
    df = pd.read_parquet(p)
    missing = [c for c in CLEAN_REQUIRED_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"cleaned source table {p.name} missing required columns: {missing}")
    return df


def forecast_mask(df: pd.DataFrame) -> pd.Series:
    """Rows flagged as projection/forecast/predicted; never imputed into tables."""
    mask = pd.Series(False, index=df.index, dtype=bool)
    for col in ("is_projection", "is_forecast"):
        if col in df.columns:
            mask = mask | _truthy_series(df[col])
    if "status" in df.columns:
        status = df["status"].fillna("").astype(str).str.lower()
        mask = mask | status.str.contains("forecast|projection|predicted", regex=True)
    return mask


def filter_country_rows(df: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    level = pd.to_numeric(df["level"], errors="coerce")
    year = pd.to_numeric(df["year"], errors="coerce")
    mask = (
        level.eq(0)
        & _truthy_series(df["is_whole_country"])
        & _falsy_series(df["is_historical"])
        & year.between(MIN_YEAR, MAX_YEAR)
        & df["price"].astype(str).eq(cfg["price"])
        & df["unit"].astype(str).eq(cfg["unit"])
        & ~forecast_mask(df)
    )
    out = df.loc[mask].copy()
    out["year"] = pd.to_numeric(out["year"]).astype("int64")
    return out


def prepare_clean_rows(clean_df: pd.DataFrame, table_name: str,
                       catalog: pd.DataFrame, clean_sha256: str) -> pd.DataFrame:
    """Join cleaned source rows to the catalog and apply the country-table filter."""
    cfg = TABLES[table_name]
    source_vals = clean_df["source"].dropna().astype(str).str.strip()
    unique_sources = sorted(set(source_vals))
    if len(unique_sources) > 1:
        raise ValueError(f"cleaned table has multiple source values: {unique_sources}")
    if unique_sources and unique_sources[0] != cfg["source_name"]:
        raise ValueError(
            f"cleaned table source {unique_sources[0]!r} does not match {table_name!r} "
            f"expected source {cfg['source_name']!r}")
    mapping = catalog[["entity_key", cfg["code_column"]]].copy()
    mapping.columns = ["entity_key", "code"]
    mapping["code"] = mapping["code"].map(norm_code)
    mapping = mapping[mapping["code"] != ""].copy()
    if mapping["code"].duplicated().any():
        dups = mapping.loc[mapping["code"].duplicated(), "code"].tolist()[:5]
        raise ValueError(f"catalog has duplicate {cfg['code_column']} values: {dups}")
    a = clean_df.copy()
    a["code"] = a["source_geo_code"].map(norm_code)
    a = a.merge(mapping, on="code", how="inner", validate="many_to_one")
    a = filter_country_rows(a, cfg)
    a["source_file_sha256"] = clean_sha256
    a["status_class"] = assign_status_class(a)
    return a


def metadata_object(values: dict, source: str, license_status: str) -> dict:
    obj = {f: format_metadata_value(f, values.get(f, "")) for f in METADATA_FIELDS}
    obj["source"] = source
    obj["license_status"] = license_status
    return obj


def metadata_id(obj: dict) -> str:
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def base_grid(catalog: pd.DataFrame) -> pd.DataFrame:
    base = catalog[["entity_key", "iso3", "name_en"]].copy()
    years = pd.DataFrame({"year": list(YEARS)})
    out = base.merge(years, how="cross")
    out["entity_key"] = out["entity_key"].astype(str)
    out["iso3"] = out["iso3"].fillna("").astype(str)
    out["name_en"] = out["name_en"].fillna("").astype(str)
    out["year"] = out["year"].astype("int64")
    return out


def build_wide_table(table_name: str, prepared: pd.DataFrame,
                     catalog: pd.DataFrame, lookup: dict) -> pd.DataFrame:
    cfg = TABLES[table_name]
    out = base_grid(catalog)
    source_name = cfg["source_name"]
    for label, measure, sector in cfg["indicators"]:
        part = prepared[
            prepared["measure"].astype(str).eq(measure)
            & prepared["sector"].astype(str).eq(sector)
        ].copy()
        if part.duplicated(["entity_key", "year"]).any():
            raise ValueError(f"duplicate entity_key/year rows in {table_name} {label}")
        ids: list[str] = []
        for vals in part[METADATA_FIELDS].itertuples(index=False, name=None):
            values = dict(zip(METADATA_FIELDS, vals))
            obj = metadata_object(values, source_name, cfg["license_status"])
            key = metadata_id(obj)
            # Keep the first identical metadata object; content hash guarantees equality.
            lookup.setdefault(key, obj)
            ids.append(key)
        part["metadata_id"] = ids
        if len(part):
            part["value_flag"] = np.where(
                part["value"].eq(0), "zero",
                np.where(part["value"].lt(0), "negative", "positive"))
        else:
            part["value_flag"] = pd.Series(dtype="object")
        part = part[[
            "entity_key", "year", "value", "status", "status_class",
            "value_flag", "metadata_id",
        ]].rename(columns={
            x: f"{label}_{x}"
            for x in ["value", "status", "status_class", "value_flag", "metadata_id"]
        })
        out = out.merge(part, on=["entity_key", "year"], how="left", validate="one_to_one")
    vals = [f"{x[0]}_value" for x in cfg["indicators"]]
    out["all_zero_group"] = out[vals].notna().any(axis=1) & out[vals].fillna(0).eq(0).all(axis=1)
    out["valid_gdp"] = out["gdp_value"].gt(0) & ~out["all_zero_group"]
    sector_cols = ["gva_a_value", "gva_i_value", "gva_s_value"]
    if all(c in out.columns for c in sector_cols):
        sectors = out[sector_cols]
        out["all_zero_ais"] = sectors.notna().all(axis=1) & sectors.eq(0).all(axis=1)
        out["valid_ais"] = sectors.notna().all(axis=1) & ~out["all_zero_ais"]
    if "gdp_minus_gva" in cfg["residuals"]:
        out["gdp_minus_gva"] = out["gdp_value"] - out["gva_total_value"]
    if "gva_minus_ais" in cfg["residuals"]:
        out["gva_minus_ais"] = (
            out["gva_total_value"]
            - out[["gva_a_value", "gva_i_value", "gva_s_value"]].sum(axis=1, min_count=3)
        )
    expected_rows = len(catalog) * len(YEARS)
    if len(out) != expected_rows:
        raise ValueError(f"{table_name}: expected {expected_rows} rows, got {len(out)}")
    if out.duplicated(["entity_key", "year"]).any():
        raise ValueError(f"{table_name}: duplicate entity_key/year in output grid")
    return out


def coverage_by_year(table_name: str, out: pd.DataFrame) -> list[dict]:
    cfg = TABLES[table_name]
    rows: list[dict] = []
    for year, group in out.groupby("year", sort=True):
        item = {
            "table": table_name,
            "year": int(year),
            "entities": len(group),
            "valid_gdp": int(group["valid_gdp"].sum()),
            "all_zero_group": int(group["all_zero_group"].sum()),
        }
        for label, _, _ in cfg["indicators"]:
            col = f"{label}_value"
            item[f"{label}_reported"] = int(group[col].notna().sum())
            item[f"{label}_zero"] = int(group[col].eq(0).sum())
            item[f"{label}_negative"] = int(group[col].lt(0).sum())
        rows.append(item)
    return rows


def write_csv_parquet(df: pd.DataFrame, out_dir: Path, stem: str) -> None:
    df.to_csv(out_dir / f"{stem}.csv", index=False, encoding="utf-8-sig")
    df.to_parquet(out_dir / f"{stem}.parquet", index=False)


# ---------------------------------------------------------------------------
# Portable path resolution and output safety
# ---------------------------------------------------------------------------
def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def resolve_root(explicit: str | os.PathLike | None) -> Path:
    if explicit not in (None, ""):
        p = Path(explicit).expanduser().resolve()
        if not p.is_dir():
            raise FileNotFoundError(f"root directory not found: {p}")
        return p
    env = os.environ.get("GDP_PANEL_ROOT")
    if env and env.strip():
        p = Path(env).expanduser().resolve()
        if not p.is_dir():
            raise FileNotFoundError(f"GDP_PANEL_ROOT directory not found: {p}")
        return p
    return Path.cwd().resolve()


def _find_under(root: Path, relative_candidates: Iterable[str]) -> Path | None:
    for rel in relative_candidates:
        p = (root / rel).resolve()
        if p.is_file():
            return p
    return None


def resolve_clean_path(explicit: str | os.PathLike | None, root: Path,
                       group: str, required: bool = True,
                       option_name: str | None = None) -> Path | None:
    opt = option_name or f"--{group}-clean"
    if explicit not in (None, ""):
        p = Path(explicit).expanduser().resolve()
        if not p.is_file():
            raise FileNotFoundError(f"{group} cleaned table not found: {p}")
        return p
    found = _find_under(root, CLEAN_CANDIDATES[group])
    if found is not None:
        return found
    if required:
        tried = ", ".join(CLEAN_CANDIDATES[group])
        raise FileNotFoundError(
            f"{group} cleaned table not found under {root} (tried: {tried}); "
            f"pass {opt} or use --sources to select available data")
    return None


def resolve_catalog_path(explicit: str | os.PathLike | None, root: Path) -> Path:
    if explicit not in (None, ""):
        p = Path(explicit).expanduser().resolve()
        if not p.is_file():
            raise FileNotFoundError(f"entity catalog not found: {p}")
        return p
    env = os.environ.get("GDP_ENTITY_CATALOG")
    if env and env.strip():
        p = Path(env).expanduser().resolve()
        if not p.is_file():
            raise FileNotFoundError(f"GDP_ENTITY_CATALOG file not found: {p}")
        return p
    direct = [
        root / "reference" / "entity_catalog.csv",
        root / "entity_catalog.csv",
    ]
    for p in direct:
        if p.is_file():
            return p.resolve()
    # Bounded discovery keeps the command portable across workspace layouts
    # without storing any workspace-specific directory name in code.
    globbed = sorted({
        p.resolve()
        for pattern in ("*/reference/entity_catalog.csv", "*/*/reference/entity_catalog.csv")
        for p in root.glob(pattern)
        if p.is_file()
    })
    if len(globbed) == 1:
        return globbed[0]
    if len(globbed) > 1:
        raise ValueError(
            "multiple entity catalogs found under root; pass --catalog explicitly: "
            + ", ".join(str(p) for p in globbed))
    raise FileNotFoundError(
        f"entity catalog not found under {root}; pass --catalog PATH (user-supplied catalog)")


def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def validate_out_dir(out: str | os.PathLike, inputs: Iterable[str | os.PathLike] = ()) -> Path:
    """Validate a dedicated output directory outside the code repository."""
    out_p = Path(out).expanduser().resolve()
    repo = repo_root().resolve()
    if out_p == repo or _is_within(out_p, repo):
        raise ValueError(
            f"refusing output inside the code repository ({out_p}); "
            "choose a working directory outside the repository")
    for item in inputs:
        inp = Path(item).expanduser().resolve()
        if out_p == inp or _is_within(out_p, inp):
            raise ValueError(f"output dir equals an input path: {out_p}")
        if _is_within(inp, out_p):
            raise ValueError(
                f"output dir {out_p} is an ancestor of input {inp}; "
                "choose a dedicated output directory")
    if out_p.exists():
        if not out_p.is_dir():
            raise ValueError(f"output path exists and is not a directory: {out_p}")
        if any(out_p.iterdir()) and not any((out_p / m).exists() for m in OUTPUT_MARKERS):
            raise ValueError(
                f"refusing to overwrite non-empty directory without a country-tables marker: {out_p}")
    return out_p


def validate_report_path(report: str | os.PathLike) -> Path:
    p = Path(report).expanduser().resolve()
    repo = repo_root().resolve()
    if p == repo or _is_within(p, repo):
        raise ValueError(f"report path must be outside the code repository: {p}")
    return p
