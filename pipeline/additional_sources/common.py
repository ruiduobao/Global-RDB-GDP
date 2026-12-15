# -*- coding: utf-8 -*-
"""Shared standard-schema helpers for portable additional-source cleaners.

Derived from the project's own schema utilities (standard long-table contract),
with no paths or data baked in.
"""
from __future__ import annotations

import hashlib
import math
from pathlib import Path

import pandas as pd

try:  # pycountry is listed in the project requirements
    import pycountry
    _VALID_ISO3 = {c.alpha_3 for c in pycountry.countries}
except Exception:  # pragma: no cover
    _VALID_ISO3 = None

REQUIRED_COLUMNS = [
    "source", "geo_id", "geo_name", "iso3", "level", "parent_id", "year",
    "sector", "measure", "price", "unit", "value", "status",
]

STANDARD_EXTRA_COLUMNS = [
    "native_level", "source_geo_code", "source_table",
    "qa_repair_flag", "qa_price_label_flag",
    "qa_table9_endpoint_ok", "qa_country_level_ok",
    "qa_table9_mismatch_n", "qa_country_level_mismatch_n",
    "qa_small_sample_flag", "qa_validation_sample",
]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def validate_standard_frame(df: pd.DataFrame, source: str | None = None,
                            min_year: int = 1992, max_year: int = 2026) -> list[str]:
    """Return a list of schema errors (empty means pass)."""
    errors: list[str] = []
    missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if missing:
        return ["missing required columns: %s" % missing]
    if df.empty:
        return ["frame is empty"]
    if source is not None and not (df["source"] == source).all():
        errors.append("source column is not uniformly %r" % source)
    for col in REQUIRED_COLUMNS:
        if df[col].isna().any():
            errors.append("%s has %d null values" % (col, int(df[col].isna().sum())))
    if not pd.api.types.is_integer_dtype(df["level"]):
        errors.append("level must be integer dtype")
    if not pd.api.types.is_integer_dtype(df["year"]):
        errors.append("year must be integer dtype")
    if not pd.api.types.is_float_dtype(df["value"]):
        errors.append("value must be float dtype")
    if not df["level"].isin([-1, 0, 1, 2, 3]).all():
        errors.append("level values outside {-1,0,1,2,3}")
    if not df["year"].between(min_year, max_year).all():
        errors.append("year outside %d..%d" % (min_year, max_year))
    if not df["value"].map(lambda x: isinstance(x, (int, float)) and math.isfinite(float(x))).all():
        errors.append("value has non-finite entries")
    if _VALID_ISO3 is not None:
        bad_iso = sorted(set(df.loc[(df["iso3"] != "") & (~df["iso3"].isin(_VALID_ISO3)), "iso3"]))
        if bad_iso:
            errors.append("invalid non-empty iso3 values: %s" % bad_iso)
    if (df["iso3"] == "").any() and not (df.loc[df["iso3"] == "", "parent_id"].astype(str).str.len() > 0).all():
        errors.append("empty iso3 rows lack parent_id")
    if (df["geo_id"].astype(str) == "").any() or (df["parent_id"].astype(str) == "").any():
        errors.append("empty geo_id or parent_id")
    if "native_level" not in df.columns:
        errors.append("missing native_level column")
    elif (df["level"] == -1).any() and df.loc[df["level"] == -1, "native_level"].isna().any():
        errors.append("level=-1 rows must carry native_level")
    for col in ["sector", "measure", "price", "unit", "status"]:
        if col in df.columns and (df[col].astype(str).str.strip() == "").any():
            errors.append("%s has empty values" % col)
    key = ["source", "geo_id", "year", "sector", "measure", "price", "unit"]
    dups = df.duplicated(key, keep=False)
    if dups.any():
        errors.append("duplicate observation key rows: %d" % int(dups.sum()))
    return errors


def write_parquet_atomic(df: pd.DataFrame, path: Path) -> Path:
    import pyarrow as pa
    import pyarrow.parquet as pq
    path.parent.mkdir(parents=True, exist_ok=True)
    table = pa.Table.from_pandas(df, preserve_index=False)
    tmp = path.with_suffix(path.suffix + ".tmp")
    pq.write_table(table, tmp, compression="zstd")
    tmp.replace(path)
    return path
