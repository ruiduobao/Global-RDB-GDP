# -*- coding: utf-8 -*-
"""Portable ARDECO NUTS GDP/GVA cleaner + broad-group derivation.

Ported from the project's original ARDECO cleaner (09_ardeco):
- reads raw NUTS CSV exports listed in a manifest (checksum checked when present);
- classifies NUTS codes: level=0 only for confirmed countries (2-letter NUTS0 with
  ISO3); NUTS1/2/3 subnational and level=-1 statistical hierarchy; EU27_2020
  aggregate and Extra-Regio (XXZ/XXZZ/XXZZZ) are isolated in an auxiliary table;
- maps source variables (SUVGD/SOVGD=GDP, SUVGE/SOVGE=GVA, SUVGDP/SOVGDP=GDP_PC,
  SUVGZ/SOVGZ=GVA); unit MIO_EUR2020/EUR2020 -> constant_2020 else current;
- assigns documented time-block status (backcast <=1999; 2025/>=2026 forecast /
  estimate blocks; 2000-2024 mixed compiled);
- derives broad current-price GVA groups I = B-E + F and
  S = G-I + J + K + L + M_N + O-Q + R-U only when all 10 partition sectors and
  total GVA exist and |A + I + S - total GVA| / |total| <= 1%; C and B_D_E are
  detail views and never added; constant-price groups are not derived.

Input contract (under --root, default CWD):
  inputs/ardeco/manifest.csv    columns: file, variable, unit, nuts_version, sector,
                                sha256(optional); file names relative to inputs/ardeco/raw/
  inputs/ardeco/raw/<file>      CSV: TERRITORY_ID, YEAR, LEVEL_ID, NAME_HTML, VALUE,
                                SECTOR (optional when manifest sector is TOTAL)
Outputs:
  clean/ardeco_gdp_gva_total_nuts.parquet, clean/ardeco_gva_sector_nuts.parquet,
  auxiliary/ardeco_gdp_gva_aggregates_extra_regio.parquet,
  manifests/ardeco_derived_coverage.csv, manifests/ardeco_build_summary.json
Run: python -I ardeco_clean.py --root /path/to/data_root
Deps: numpy, pandas, pyarrow.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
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

SOURCE = "ARDECO"
CLEAN_VERSION = 2024
YEAR_MIN, YEAR_MAX = 1992, 2026
CLOSURE_ABS_REL_TOL = 0.01

ISO3 = {"BE": "BEL", "BG": "BGR", "CZ": "CZE", "DK": "DNK", "DE": "DEU", "EE": "EST",
        "IE": "IRL", "EL": "GRC", "ES": "ESP", "FR": "FRA", "HR": "HRV", "IT": "ITA",
        "CY": "CYP", "LV": "LVA", "LT": "LTU", "LU": "LUX", "HU": "HUN", "MT": "MLT",
        "NL": "NLD", "AT": "AUT", "PL": "POL", "PT": "PRT", "RO": "ROU", "SI": "SVN",
        "SK": "SVK", "FI": "FIN", "SE": "SWE", "IS": "ISL", "LI": "LIE", "NO": "NOR",
        "CH": "CHE", "ME": "MNE", "MK": "MKD", "AL": "ALB", "RS": "SRB", "TR": "TUR",
        "UK": "GBR"}
MEASURE = {"SUVGD": "GDP", "SOVGD": "GDP", "SUVGE": "GVA", "SOVGE": "GVA",
           "SUVGDP": "GDP_PC", "SOVGDP": "GDP_PC", "SUVGZ": "GVA", "SOVGZ": "GVA"}
SECTOR_NAMES = {"TOTAL": "Total economy", "A": "Agriculture, forestry and fishing",
                "B-E": "Industry except construction (mining, manufacturing, electricity, gas, water, waste)",
                "C": "Manufacturing (detail within B-E)",
                "B_D_E": "Mining, electricity, gas, water and waste (B-E excluding manufacturing C)",
                "F": "Construction",
                "G-I": "Wholesale and retail trade, transport, accommodation and food services",
                "J": "Information and communication", "K": "Financial and insurance activities",
                "L": "Real estate activities",
                "M_N": "Professional, scientific, technical, administrative and support services",
                "O-Q": "Public administration, defence, education, human health and social work",
                "R-U": "Arts, entertainment, other services, households and extra-territorial bodies"}
PARTITION_10 = {"A", "B-E", "F", "G-I", "J", "K", "L", "M_N", "O-Q", "R-U"}
DETAIL_10 = {"C", "B_D_E"}
REQUIRED = ["source", "geo_id", "geo_name", "iso3", "level", "parent_id", "year",
            "sector", "measure", "price", "unit", "value", "status"]
EXTRA = ["native_level", "native_level_code", "native_code", "geo_level_type",
         "nuts_version", "source_variable", "sector_scheme", "sector_name",
         "price_ref_year", "is_forecast", "is_backcast", "upstream_block",
         "shared_upstream_eurostat", "is_derived", "derived_formula", "derived_components"]
COL_ORDER = REQUIRED + EXTRA
BROAD_DERIVED = {"I": (["B-E", "F"], "B-E + F",
                       "Industry including construction (B-E + F; excludes detail C/B_D_E)"),
                 "S": (["G-I", "J", "K", "L", "M_N", "O-Q", "R-U"],
                       "G-I + J + K + L + M_N + O-Q + R-U",
                       "Services (G-I + J + K + L + M_N + O-Q + R-U)")}
NAME_CLEAN_RE = re.compile(r"\s+")
EXTRA_RE = re.compile(r"^[A-Z]{2}Z{1,3}$")


def clean_name(s) -> str:
    s = html.unescape(str(s))
    s = re.sub(r"<[^>]+>", " ", s)
    return NAME_CLEAN_RE.sub(" ", s).strip()


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def classify(geo_id: str, native_level_code: int):
    """Return (iso3, level, parent_id, geo_level_type, native_level).
    level is 0 ONLY for confirmed countries; everything else is -1."""
    if geo_id == "EU27_2020" or int(native_level_code) == 9:
        return "", -1, "", "supranational", "EU27_aggregate"
    if EXTRA_RE.match(geo_id):
        iso3 = ISO3.get(geo_id[:2], "")
        return iso3, -1, geo_id[:-1], "extra_regio", "Extra-Regio"
    iso3 = ISO3.get(geo_id[:2], "")
    if native_level_code == 0 and len(geo_id) == 2 and iso3 != "":
        return iso3, 0, "", "country", "NUTS0"
    if native_level_code in (1, 2, 3):
        parent = geo_id[: 2 + native_level_code - 1]
        return iso3, -1, parent, "nuts", "NUTS%d" % native_level_code
    return iso3, -1, "", "unknown", "LEVEL_%d" % native_level_code


def cr_level_true(code, val) -> bool:
    return int(code) == int(val)


def status_of_year(year: int):
    if year >= 2026:
        return "ardeco_forecast_ameco", True, False, "ameco_downscaled_forecast_2026", False
    if year == 2025:
        return "ardeco_estimate_or_forecast_2025", True, False, "ameco_downscaled_estimate_or_forecast_2025", False
    if year <= 1999:
        return "ardeco_backcast_1992_1999", False, True, "backcast_ce_erd_nso_1992_1999", False
    return "ardeco_compiled_official_estimate_mixed", False, False, "eurostat_nso_official_plus_ardeco_estimates", True


def derived_status_of_year(year: int):
    if year >= 2026:
        return "ardeco_derived_forecast_ameco", True, False, "ameco_downscaled_forecast_2026", False
    if year == 2025:
        return "ardeco_derived_estimate_or_forecast_2025", True, False, "ameco_downscaled_estimate_or_forecast_2025", False
    if year <= 1999:
        return "ardeco_derived_backcast_1992_1999", False, True, "backcast_ce_erd_nso_1992_1999", False
    return "ardeco_derived_compiled_official_estimate_mixed", False, False, "eurostat_nso_official_plus_ardeco_estimates", True


def build_derived_broad(sector_df: pd.DataFrame, total_df: pd.DataFrame):
    """I = B-E + F and S = G-I + J + K + L + M_N + O-Q + R-U (current GVA EUR, closed groups)."""
    need = ["A", "B-E", "F", "G-I", "J", "K", "L", "M_N", "O-Q", "R-U"]
    base = sector_df[(sector_df["source_variable"] == "SUVGZ") &
                     (sector_df["unit"] == "MIO_EUR") & (sector_df["price"] == "current")].copy()
    base_gy = base.groupby(["geo_id", "year"]).ngroups
    piv = base[base["sector"].isin(need)].pivot(index=["geo_id", "year"], columns="sector", values="value")
    piv = piv.reindex(columns=need)
    tot = total_df[(total_df["source_variable"] == "SUVGE") & (total_df["unit"] == "MIO_EUR") &
                   (total_df["price"] == "current")][["geo_id", "year", "value"]].rename(columns={"value": "TOTAL_GVA"})
    m = piv.reset_index().merge(tot, on=["geo_id", "year"], how="left")
    complete = m[need].notna().all(axis=1)
    with_total = m["TOTAL_GVA"].notna()
    I_val = m["B-E"] + m["F"]
    S_val = (m["G-I"] + m["J"] + m["K"] + m["L"] + m["M_N"] + m["O-Q"] + m["R-U"])
    closure_ok = ((m["A"] + I_val + S_val - m["TOTAL_GVA"]).abs()
                  / m["TOTAL_GVA"].abs().replace(0, np.nan) <= CLOSURE_ABS_REL_TOL)
    ok = complete & with_total & closure_ok.fillna(False)
    m["I_val"], m["S_val"], m["_closed"] = I_val, S_val, ok
    geo_ref = total_df[total_df["source_variable"] == "SUVGE"][
        ["geo_id", "geo_name", "iso3", "level", "parent_id", "native_level",
         "native_level_code", "native_code", "geo_level_type"]].drop_duplicates("geo_id")
    okdf = m[ok][["geo_id", "year", "I_val", "S_val"]].merge(geo_ref, on="geo_id", how="left")
    if okdf["geo_name"].isna().any():
        raise RuntimeError("derived rows missing geo reference")
    out_rows = []
    for g, col in [("I", "I_val"), ("S", "S_val")]:
        comps, formula, name = BROAD_DERIVED[g]
        d = okdf.copy()
        d["value"] = d[col].astype("float64")
        d["source"] = SOURCE
        d["source_variable"] = "SUVGZ"
        d["nuts_version"] = CLEAN_VERSION
        d["sector"] = g
        d["measure"] = "GVA"
        d["price"] = "current"
        d["unit"] = "MIO_EUR"
        d["price_ref_year"] = np.int16(-1)
        d["sector_scheme"] = "NACE2_broad_derived"
        d["sector_name"] = name
        st = [derived_status_of_year(int(y)) for y in d["year"]]
        d["status"] = [x[0] for x in st]
        d["is_forecast"] = np.array([x[1] for x in st], dtype=bool)
        d["is_backcast"] = np.array([x[2] for x in st], dtype=bool)
        d["upstream_block"] = [x[3] for x in st]
        d["shared_upstream_eurostat"] = np.array([x[4] for x in st], dtype=bool)
        d["is_derived"] = True
        d["derived_formula"] = formula
        d["derived_components"] = "|".join(comps)
        d["year"] = d["year"].astype("int16")
        d["native_level_code"] = d["native_level_code"].astype("int8")
        out_rows.append(d[COL_ORDER])
    derived = pd.concat(out_rows, ignore_index=True) if out_rows else pd.DataFrame(columns=COL_ORDER)
    cov = []
    m2 = m.copy()
    m2["year_block"] = np.select(
        [m2["year"] <= 1994, m2["year"].between(1995, 1999), m2["year"].between(2000, 2024),
         m2["year"] == 2025, m2["year"] >= 2026],
        ["1992-1994", "1995-1999", "2000-2024", "2025", "2026"], default="other")
    for blk in ["1992-1994", "1995-1999", "2000-2024", "2025", "2026"]:
        gg = m2[m2["year_block"] == blk]
        complete_mask = gg[need].notna().all(axis=1)
        with_tot_mask = complete_mask & gg["TOTAL_GVA"].notna()
        cov.append({"year_block": blk, "n_geo_years_with_any_sector": int(len(gg)),
                    "n_complete_10sector": int(complete_mask.sum()),
                    "n_complete10_with_total_gva": int(with_tot_mask.sum()),
                    "n_closed_within_1pct": int(gg["_closed"].sum()),
                    "n_derived_I_rows": int(gg["_closed"].sum()),
                    "n_derived_S_rows": int(gg["_closed"].sum()),
                    "complete_10sector_share_of_base_geo_years": float(complete_mask.mean()) if len(gg) else 0.0,
                    "closed_share_of_complete10_with_total": float(gg.loc[with_tot_mask, "_closed"].mean()) if with_tot_mask.any() else 0.0})
    cov_df = pd.DataFrame(cov)
    stats = {"base_geo_years": int(base_gy), "n_complete10": int(complete.sum()),
             "n_complete10_with_total_gva": int((complete & with_total).sum()),
             "n_closed_within_1pct": int(ok.sum()), "closure_tol": CLOSURE_ABS_REL_TOL,
             "n_derived_I": int((derived["sector"] == "I").sum()),
             "n_derived_S": int((derived["sector"] == "S").sum()),
             "n_derived_total": int(len(derived)),
             "derived_year_min": int(derived["year"].min()) if len(derived) else None,
             "derived_year_max": int(derived["year"].max()) if len(derived) else None,
             "coverage_by_block": cov}
    return derived, cov_df, stats


ALLOWED_UNITS = {"MIO_EUR", "MIO_EUR2020", "EUR", "EUR2020",
                 "MIO_PPS_EU27_2020", "PPS_EU27_2020"}


def parse_raw_csv(fpath: Path, variable: str, unit: str, ver: int, sec: str,
                  year_min: int = YEAR_MIN, year_max: int = YEAR_MAX) -> pd.DataFrame:
    if variable not in MEASURE:
        raise ValueError("unsupported ARDECO variable: %s" % variable)
    if unit not in ALLOWED_UNITS:
        raise ValueError("unsupported ARDECO unit: %s" % unit)
    df = pd.read_csv(fpath, dtype={"TERRITORY_ID": str}, keep_default_na=False,
                     na_values=[""], encoding="utf-8")
    val = pd.to_numeric(df["VALUE"], errors="coerce")
    finite = np.isfinite(val.to_numpy(dtype="float64", na_value=np.nan))
    sector_raw = df["SECTOR"].astype(str) if "SECTOR" in df.columns else pd.Series([sec] * len(df), index=df.index)
    if "SECTOR" in df.columns and sec != "TOTAL":
        bad = int((sector_raw != sec).sum())
        if bad:
            raise RuntimeError("sector mismatch in %s: %d" % (fpath, bad))
    year = pd.to_numeric(df["YEAR"], errors="coerce")
    nl = pd.to_numeric(df["LEVEL_ID"], errors="coerce")
    in_window = year.between(year_min, year_max) & year.notna()
    keep = finite & year.notna() & nl.notna() & df["TERRITORY_ID"].astype(str).str.len().gt(0) & in_window
    out = df.loc[keep].copy()
    out["value"] = val.loc[keep].astype("float64").to_numpy()
    out["year"] = year.loc[keep].astype("int16").to_numpy()
    out["native_level_code"] = nl.loc[keep].astype("int8").to_numpy()
    out["geo_id"] = out["TERRITORY_ID"].astype(str).str.strip().to_numpy()
    out["native_code"] = out["geo_id"]
    out["geo_name"] = out["NAME_HTML"].map(clean_name).to_numpy()
    if (out["geo_name"].str.len() == 0).any():
        raise RuntimeError("empty geo_name in %s" % fpath)
    attrs = [classify(g, l) for g, l in zip(out["geo_id"], out["native_level_code"])]
    out["iso3"] = [a[0] for a in attrs]
    out["level"] = np.array([a[1] for a in attrs], dtype="int8")
    out["parent_id"] = [a[2] for a in attrs]
    out["geo_level_type"] = [a[3] for a in attrs]
    out["native_level"] = [a[4] for a in attrs]
    out["source"] = SOURCE
    out["source_variable"] = variable
    out["nuts_version"] = ver
    out["measure"] = MEASURE[variable]
    const_mask = unit in ("MIO_EUR2020", "EUR2020")
    out["price"] = "constant_2020" if const_mask else "current"
    out["price_ref_year"] = np.int16(2020 if const_mask else -1)
    out["unit"] = unit
    out["sector"] = sector_raw.loc[keep].astype(str).str.strip().to_numpy()
    out["sector_scheme"] = np.select(
        [out["sector"] == "TOTAL", out["sector"].isin(PARTITION_10), out["sector"].isin(DETAIL_10)],
        ["total", "NACE2_10sector", "NACE2_10sector_detail"], default="unknown")
    out["sector_name"] = out["sector"].map(SECTOR_NAMES).fillna("").to_numpy()
    st = [status_of_year(int(y)) for y in out["year"]]
    out["status"] = [x[0] for x in st]
    out["is_forecast"] = np.array([x[1] for x in st], dtype=bool)
    out["is_backcast"] = np.array([x[2] for x in st], dtype=bool)
    out["upstream_block"] = [x[3] for x in st]
    out["shared_upstream_eurostat"] = np.array([x[4] for x in st], dtype=bool)
    out["is_derived"] = False
    out["derived_formula"] = ""
    out["derived_components"] = ""
    return out


def load_manifest(manifest_path: Path, profile: str = "auto",
                  clean_version: int = CLEAN_VERSION, purpose: str | None = "clean_primary") -> pd.DataFrame:
    """Read a manifest CSV. Two accepted profiles (auto-detected when 'purpose' column exists):
    - contract: at least file, variable, unit, nuts_version, sector (+ optional sha256);
    - archive : archived fetch manifest (ok, purpose, nuts_version, sha256, ...); rows are
      filtered to ok truthy, purpose == purpose (if given), nuts_version == clean_version.
    """
    man = pd.read_csv(manifest_path, dtype=str)
    if profile == "auto":
        profile = "archive" if "purpose" in man.columns else "contract"
    if profile not in ("contract", "archive"):
        raise ValueError("unknown manifest profile: %s" % profile)
    required = ("file", "variable", "unit", "nuts_version", "sector")
    for c in required:
        if c not in man.columns:
            raise ValueError("manifest missing column %s" % c)
    if profile == "archive":
        if "ok" in man.columns:
            man = man[man["ok"].astype(str).str.strip().str.lower().isin(["true", "1", "yes"])]
        if "purpose" in man.columns and purpose:
            man = man[man["purpose"].astype(str).str.strip() == purpose]
        if "nuts_version" in man.columns:
            man = man[man["nuts_version"].astype(str).str.strip() == str(int(clean_version))]
    else:
        if "nuts_version" in man.columns:
            man = man[man["nuts_version"].astype(str).str.strip() == str(int(clean_version))]
    return man.copy()


def resolve_raw_dir(root: Path, manifest_path: Path, raw_dir: Path | None) -> Path:
    if raw_dir is not None:
        return Path(raw_dir)
    cand = Path(manifest_path).parent / "raw"
    if cand.is_dir():
        return cand
    return Path(root) / "inputs" / "ardeco" / "raw"


def build_all(root: Path, manifest_path: Path | None = None, raw_dir: Path | None = None,
              profile: str = "auto", clean_version: int = CLEAN_VERSION,
              purpose: str | None = "clean_primary", verify_sha256: bool = True) -> dict:
    root = Path(root)
    in_dir = root / "inputs" / "ardeco"
    if manifest_path is None:
        manifest_path = in_dir / "manifest.csv"
    manifest_path = Path(manifest_path)
    raw_dir = resolve_raw_dir(root, manifest_path, raw_dir)
    man = load_manifest(manifest_path, profile=profile, clean_version=clean_version, purpose=purpose)
    frames = {"total": [], "sector": [], "isolated": []}
    parse_log = []
    for _, m in man.iterrows():
        fpath = raw_dir / m["file"]
        if verify_sha256 and "sha256" in man.columns and str(m.get("sha256", "")).strip():
            if sha256_file(fpath) != str(m["sha256"]).strip():
                raise RuntimeError("checksum mismatch: %s" % fpath)
        var, unit, ver, sec = m["variable"], m["unit"], int(m["nuts_version"]), m["sector"]
        out = parse_raw_csv(fpath, var, unit, ver, sec)
        iso_mask = out["geo_level_type"].isin(["extra_regio", "supranational"]).to_numpy(dtype=bool)
        non_iso = ~iso_mask
        is_sector_file = (str(sec) != "TOTAL")
        kinds = []
        isolated_part = out.loc[iso_mask, COL_ORDER]
        if len(isolated_part):
            frames["isolated"].append(isolated_part)
        kinds.append(("isolated", int(len(isolated_part))))
        main_part = out.loc[non_iso, COL_ORDER]
        if is_sector_file:
            if len(main_part):
                frames["sector"].append(main_part)
            kinds.append(("sector", int(len(main_part))))
            kinds.append(("total", 0))
        else:
            if len(main_part):
                frames["total"].append(main_part)
            kinds.append(("sector", 0))
            kinds.append(("total", int(len(main_part))))
        parse_log.append({"file": m["file"], "variable": var, "unit": unit, "nuts_version": ver,
                          "sector": sec, "raw_rows": int(len(out)), "kept_rows": int(len(out)),
                          "rows_total_main": dict(kinds).get("total", 0),
                          "rows_sector_main": dict(kinds).get("sector", 0),
                          "rows_isolated": dict(kinds).get("isolated", 0)})
    df_total = pd.concat(frames["total"], ignore_index=True) if frames["total"] else pd.DataFrame(columns=COL_ORDER)
    df_sector_base = pd.concat(frames["sector"], ignore_index=True) if frames["sector"] else pd.DataFrame(columns=COL_ORDER)
    df_aux = pd.concat(frames["isolated"], ignore_index=True) if frames["isolated"] else pd.DataFrame(columns=COL_ORDER)
    for df in (df_total, df_sector_base, df_aux):
        if list(df.columns) != COL_ORDER:
            raise RuntimeError("column order mismatch")
    derived, cov_df, dstats = build_derived_broad(df_sector_base, df_total)
    df_sector = pd.concat([df_sector_base, derived], ignore_index=True)
    man_out = root / "manifests"
    man_out.mkdir(parents=True, exist_ok=True)
    cov_df.to_csv(man_out / "ardeco_derived_coverage.csv", index=False)
    out_files = [
        ("clean", "ardeco_gdp_gva_total_nuts.parquet", df_total),
        ("clean", "ardeco_gva_sector_nuts.parquet", df_sector),
        ("auxiliary", "ardeco_gdp_gva_aggregates_extra_regio.parquet", df_aux),
    ]
    summary = {"built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "source": SOURCE, "clean_version": clean_version, "year_min": YEAR_MIN,
               "year_max": YEAR_MAX, "manifest_rows_selected": int(len(man)),
               "manifest_profile": profile, "files": {}}
    for folder, fname, df in out_files:
        if len(df):
            for c in REQUIRED:
                if df[c].isna().any():
                    raise RuntimeError("null in required column %s" % c)
            if not np.isfinite(df["value"].to_numpy()).all():
                raise RuntimeError("non-finite value")
            if not df["year"].between(YEAR_MIN, YEAR_MAX).all():
                raise RuntimeError("bad year")
            if folder == "auxiliary":
                if not df["geo_level_type"].isin(["extra_regio", "supranational"]).all():
                    raise RuntimeError("non-auxiliary row in auxiliary file")
                if df["is_derived"].any():
                    raise RuntimeError("derived row in auxiliary file")
            else:
                if not df["geo_level_type"].isin(["country", "nuts"]).all():
                    raise RuntimeError("aggregate/extra_regio leaked into clean file")
                if not ((df.loc[df["geo_level_type"] == "country", "level"] == 0).all() and
                        (df.loc[df["geo_level_type"] != "country", "level"] == -1).all()):
                    raise RuntimeError("level rule violated in " + fname)
            df = df.sort_values(["source_variable", "sector", "geo_id", "year", "unit"],
                                kind="mergesort").reset_index(drop=True)
        path = root / folder / fname
        write_parquet_atomic(df, path)
        summary["files"][folder + "/" + fname] = {
            "rows": int(len(df)), "geo_ids": int(df["geo_id"].nunique()) if len(df) else 0,
            "years": [int(df["year"].min()), int(df["year"].max())] if len(df) else [],
            "derived_rows": int(df["is_derived"].sum()) if len(df) else 0}
    summary["derived"] = {k: v for k, v in dstats.items() if k != "coverage_by_block"}
    summary["row_counts"] = {"clean_total": int(len(df_total)), "clean_sector_base": int(len(df_sector_base)),
                             "derived_I": int((df_sector["sector"] == "I").sum()) if len(df_sector) else 0,
                             "derived_S": int((df_sector["sector"] == "S").sum()) if len(df_sector) else 0,
                             "clean_sector_all": int(len(df_sector)), "auxiliary": int(len(df_aux))}
    pd.DataFrame(parse_log).to_csv(man_out / "ardeco_parse_log.csv", index=False)
    (man_out / "ardeco_build_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print("ARDECO: total=%d sector=%d aux=%d derived_I=%d derived_S=%d" % (
        len(df_total), len(df_sector), len(df_aux),
        summary["row_counts"]["derived_I"], summary["row_counts"]["derived_S"]))
    return summary


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Portable ARDECO NUTS GDP/GVA cleaner")
    ap.add_argument("--root", default=str(Path.cwd()))
    ap.add_argument("--manifest", default=None,
                    help="manifest CSV (default <root>/inputs/ardeco/manifest.csv)")
    ap.add_argument("--raw-dir", default=None,
                    help="directory containing raw CSVs listed in the manifest")
    ap.add_argument("--profile", choices=["auto", "contract", "archive"], default="auto")
    ap.add_argument("--purpose", default="clean_primary",
                    help="archive profile purpose filter (set empty to disable)")
    ap.add_argument("--clean-version", type=int, default=CLEAN_VERSION)
    ap.add_argument("--skip-sha256", action="store_true")
    args = ap.parse_args(argv)
    build_all(Path(args.root).resolve(),
              manifest_path=Path(args.manifest) if args.manifest else None,
              raw_dir=Path(args.raw_dir) if args.raw_dir else None,
              profile=args.profile, clean_version=args.clean_version,
              purpose=(args.purpose if args.purpose else None),
              verify_sha256=not args.skip_sha256)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
