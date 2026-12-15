#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Coverage-table builder for the integration release long partitions.

Inputs (read-only):
  <release-dir>/long/by_source/<source_dir>/<partition>/part-*.parquet
  <release-dir>/index/file_index.csv (optional metadata)
  --catalog entity_catalog.csv (or <root>/reference/entity_catalog.csv)

Outputs: CSV tables under --out-dir only. No monetary values are exported;
all tables are coverage counts/flags.

Key rules:
- Catalog base entities form the denominator; observed OBS/extra entities are
  kept in separate "B" tables and never mixed into the base denominator/overview.
- level comes from the release final `level`; only 0/1/2/3 are counted.
- entity_key comes from the release final entity_key; no re-mapping from raw clean.
- Strict statistical/compiled amount, explicit derived, mixed, estimate/model,
  forecast, per-capita/per-worker/non-amount are separated. A strict statistical
  label does not assert row-level official verification.
- Complete three-industry group = same source/entity/level/geo_id/year/price/unit/
  sector_basis with A/I/S amount rows, respecting canonical/triplet flags.
  Complete industries are not asserted to be additive to total GDP.
- Current-year forecast is separated from actual.

Run:
  python -I -B pipeline/integration/build_coverage.py --root <panel-root> \
      --release-dir <release-dir> --catalog <entity_catalog.csv> --out-dir <out-dir>
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parent))
from paths import ensure_safe_output_dir, resolve_catalog, resolve_panel_root, resolve_release_dir

CURRENT_YEAR = 2026
YEAR_MIN = 1992
YEAR_MAX = 2026
YEARS = list(range(YEAR_MIN, YEAR_MAX + 1))
BASE_LEVELS = (0, 1, 2, 3)
REP_YEARS = [1992, 2000, 2010, 2020, 2023, 2024, 2025, 2026]

REQUIRED_COLS = [
    "source", "geo_id", "geo_name", "iso3", "level", "parent_id", "year",
    "sector", "measure", "price", "unit", "value", "status",
]

CLASS_STAT = "统计实际"
CLASS_DERIVED = "派生"
CLASS_MIXED = "混合"
CLASS_EST = "估计"
CLASS_FORECAST = "预测"
CLASS_OTHER = "其他/排除"
CLASS_AGG = "聚合/排除"
VALID_GROUP_CLASSES = (CLASS_STAT, CLASS_DERIVED, CLASS_MIXED, CLASS_EST, CLASS_FORECAST)
CLASS_BIT = {CLASS_STAT: 1, CLASS_DERIVED: 2, CLASS_MIXED: 4, CLASS_EST: 8, CLASS_FORECAST: 16}

CLASS_DESC = {
    CLASS_STAT: "状态白名单内的统计/汇编值（reported/observed/compiled/official等）；计入严格统计或汇编金额；不承诺逐行官方实测",
    CLASS_DERIVED: "来源明确派生的金额（分量求和/is_derived等）；单列支持集，可与统计实际区分；可与统计实际合并看“含可追溯派生”",
    CLASS_MIXED: "来源自身声明为混合链条（观测+估计/模型混合、逐行不可分辨）；单列支持集",
    CLASS_EST: "估计/模型/插值/外推/回推/代理/均摊/推定倍率等；单列支持集，绝不计入统计实际",
    CLASS_FORECAST: "预测或未来年外推；单列支持集，严格区分当前年(2026)预测与实际",
    CLASS_OTHER: "口径不同/低可靠第三方/不完整派生等，不计入统计实际或可追溯派生",
    CLASS_AGG: "聚合、extra-regio、域外或境外未分配，直接排除",
}

LONG90_COLS = REQUIRED_COLS + [
    "source_dir", "source_file", "entity_key", "value_kind", "measure_class",
    "price_class", "status_class", "usable_amount", "level_mapped", "level_map_status",
    "source_level_raw", "source_geo_code", "native_iso3", "native_level",
    "sector_std", "sector_method", "sector_components", "is_subset", "is_projection",
    "sector_scheme", "is_aggregate", "is_extra_regio", "is_eu27",
    "is_canonical_sector", "is_derived", "is_provisional", "is_estimated",
    "is_break", "is_definition_differs", "is_confidential", "geo_type",
    "geo_level_type", "row_role", "raw_status", "status_label",
    "status_inherited", "status_detail", "source_flag", "status_group",
    "is_estimate", "is_downscaled", "model_prediction_used", "amount_basis",
    "gsm_source_flag", "sector_basis", "sector_triplet_complete", "region",
    "unit_type", "is_forecast", "is_backcast", "flag_estimate",
    "flag_preliminary", "flag_provisional", "sector_role", "sector_group",
    "sector_bucket", "sector_code_raw", "classification_note", "city_outlier_flags",
    "redistribution", "measure_note", "sector_definition", "derivation",
    "quality_flag", "upstream_source", "license", "direct_report_ok",
    "issue_codes", "issue_class", "review_status",
]


def safe_stdout() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def s(series: pd.Series) -> pd.Series:
    try:
        return series.astype(object).where(series.notna(), "").astype(str).str.strip()
    except Exception:
        return series.astype(str).str.strip()


def col_has_values(df: pd.DataFrame, name: str) -> bool:
    if name not in df.columns:
        return False
    try:
        return bool(s(df[name]).str.len().gt(0).any())
    except Exception:
        return False


def to_bool(series: pd.Series) -> pd.Series:
    if series.dtype == bool:
        return series.fillna(False)
    vals = s(series).str.lower()
    return vals.isin(["1", "true", "t", "yes", "y"])


def to_bool_na(series: pd.Series) -> pd.Series:
    if series.dtype == bool:
        return series
    vals = s(series).str.lower()
    return vals.map({"1": True, "true": True, "t": True, "yes": True, "y": True,
                     "0": False, "false": False, "f": False, "no": False, "n": False})


def open_parquet_retry(path: Path, attempts: int = 20, wait: float = 1.5):
    last = None
    for _ in range(attempts):
        try:
            return pq.ParquetFile(path)
        except Exception as e:
            last = e
            time.sleep(wait)
    raise last


def load_catalog(path: Path) -> tuple[dict[str, dict], dict[str, str]]:
    rows = []
    with path.open(encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            rows.append(r)
    by_key: dict[str, dict] = {}
    lookup: dict[str, str] = {}
    for r in rows:
        ek = (r.get("entity_key") or "").strip()
        if not ek:
            continue
        by_key[ek] = r
        for v in (ek, r.get("iso3", ""), r.get("wb_code", "")):
            v = (v or "").strip().upper()
            if v:
                lookup[v] = ek
        un = (r.get("un_code") or "").strip()
        if un:
            lookup[un] = ek
            if un.isdigit():
                lookup[un.zfill(3)] = ek
                lookup[str(int(un))] = ek
        if ek.startswith("UN:"):
            lookup[ek.split(":", 1)[1]] = ek
    lookup.setdefault("XK", "XKX")
    lookup.setdefault("UVK", "XKX")
    lookup.setdefault("XKX", "XKX")
    lookup.setdefault("412", "XKX")
    return by_key, lookup


def map_entities(df: pd.DataFrame, lookup: dict[str, str]) -> pd.Series:
    n = len(df)
    if n == 0:
        return pd.Series([], index=df.index, dtype=object)

    def col_upper(name: str) -> pd.Series:
        if name in df.columns:
            return s(df[name]).str.upper()
        return pd.Series([""] * n, index=df.index, dtype=object)

    res = col_upper("iso3").map(lookup)
    for name in ("source_geo_code", "geo_id", "native_iso3"):
        if name in df.columns:
            cand = col_upper(name).map(lookup)
            res = res.where(res.notna(), cand)
    name_l = s(df["geo_name"]).str.lower()
    kos = res.isna() & name_l.str.startswith("kosovo")
    res = res.where(~kos, "XKX")
    missing = res.isna()
    if missing.any():
        iso = col_upper("iso3")
        native = col_upper("native_iso3")
        parent = col_upper("parent_id")
        geo = col_upper("geo_id")
        code = iso.copy()
        for cand in (native, parent, geo):
            code = code.where(code.str.len() > 0, cand)
        base = code.str.split(".").str[0]
        num = base.str.fullmatch(r"\d+").fillna(False)
        base = base.where(~num, "UN" + base.str.zfill(3))
        base = base.where(base.str.len() > 0, "UNKNOWN")
        res = res.where(~missing, "OBS:" + base)
    return res


def classify_status_value(source_dir: str, source_file: str, source: str, status: str) -> str:
    st = (status or "").strip()
    sl = st.lower()
    if source_dir == "01_national":
        if "eurostat_na" in source_file:
            mp = {"reported": CLASS_STAT, "derived": CLASS_DERIVED, "estimated": CLASS_EST}
            if sl in mp:
                return mp[sl]
        elif "imf_weo" in source_file:
            if sl == "compiled":
                return CLASS_STAT
            if sl in ("estimate", "inferred_estimate"):
                return CLASS_EST
            if sl in ("projection", "inferred_projection"):
                return CLASS_FORECAST
        elif "unsd_ama" in source_file:
            mp = {"compiled": CLASS_STAT, "derived": CLASS_DERIVED}
            if sl in mp:
                return mp[sl]
        elif "wdi" in source_file:
            if sl == "compiled":
                return CLASS_STAT
    elif source_dir == "02_dose":
        if sl == "compiled":
            return CLASS_STAT
        if sl in ("filled", "compiled_inferred_scale_correction"):
            return CLASS_EST
        if sl == "derived_sector_amount":
            return CLASS_DERIVED
    elif source_dir == "03_kummu":
        if sl.startswith("downscaled") or sl.startswith("estimated") or "estimat" in sl:
            return CLASS_EST
        if sl.startswith("reported_national") or sl == "reported_source_compilation":
            return CLASS_STAT
        if "derived" in sl:
            return CLASS_DERIVED
        return CLASS_OTHER
    elif source_dir == "04_eurostat":
        if sl in ("observed", "provisional", "break_in_time_series"):
            return CLASS_STAT
        if sl in ("derived_observed", "derived_provisional", "derived_break_in_time_series"):
            return CLASS_DERIVED
        if sl in ("estimated", "derived_estimated"):
            return CLASS_EST
        if sl in ("definition_differs", "derived_definition_differs", "confidential"):
            return CLASS_OTHER
    elif source_dir == "05_oecd":
        if sl in ("a", "p", "b"):
            return CLASS_STAT
        if sl == "e":
            return CLASS_EST
        if sl == "d":
            return CLASS_OTHER
        if sl == "derived":
            return CLASS_DERIVED
    elif source_dir == "07_china":
        if sl in ("official_yearbook", "compiled_raw", "city_yearbook", "regional_yearbook"):
            return CLASS_STAT
        if sl in ("mixed_county_targets_chain", "county_yearbook_target", "mixed_source"):
            return CLASS_MIXED
        if sl == "county_aggregate_derived":
            return CLASS_DERIVED
        if sl in ("predicted_growth", "forecast", "projection"):
            return CLASS_FORECAST
        if sl in ("interpolated", "parent_backcast", "equal_split", "proxy_ntl_pop",
                  "proxy_anchor", "estimated", "estimate"):
            return CLASS_EST
        if sl in ("third_party_series", "wiki_compiled", "definition_differs"):
            return CLASS_OTHER
        if sl in ("intl_official_aggregate", "aggregate"):
            return CLASS_AGG
        if sl == "no_data":
            return CLASS_OTHER
    elif source_dir == "09_ardeco":
        if "forecast" in sl:
            return CLASS_FORECAST
        if "backcast" in sl:
            return CLASS_EST
        if "mixed" in sl:
            return CLASS_MIXED
        if "derived" in sl:
            return CLASS_DERIVED
        if "estimate" in sl:
            return CLASS_EST
    elif source_dir == "10_latam":
        if sl == "compilation":
            return CLASS_STAT
    elif source_dir == "11_asia":
        if sl in ("reported", "provisional", "reported_break_in_series", "reported_other"):
            return CLASS_STAT
        if sl in ("compiled_estimate", "estimate_adb", "estimate_provisional"):
            return CLASS_EST
        if sl in ("forecast", "projection"):
            return CLASS_FORECAST
    if re.search(r"projection|forecast|predict", sl):
        return CLASS_FORECAST
    if re.search(r"mixed", sl):
        return CLASS_MIXED
    if re.search(r"derived", sl):
        return CLASS_DERIVED
    if re.search(r"estimat|model|filled|fill|interpolat|extrapolat|synthetic|imput|proxy|backcast|equal[_ ]?split|downscaled|nowcast", sl):
        return CLASS_EST
    if re.search(r"aggregate|extra[_ ]?regio|unallocated", sl):
        return CLASS_AGG
    if re.search(r"observed|reported|compiled|official|normal|provisional", sl):
        return CLASS_STAT
    return CLASS_OTHER


def normalize_batch(df: pd.DataFrame, source_dir: str, source_file: str,
                    lookup: dict[str, str] | None = None,
                    preserve_entity: bool = False) -> pd.DataFrame:
    df = df.copy()
    for c in REQUIRED_COLS:
        if c not in df.columns:
            df[c] = ""

    if preserve_entity and "entity_key" in df.columns:
        df["entity_key"] = s(df["entity_key"])
    else:
        df["entity_key"] = map_entities(df, lookup or {})

    def cs(name: str) -> pd.Series:
        if name in df.columns:
            return s(df[name])
        return pd.Series([""] * len(df), index=df.index, dtype=object)

    df["_source"] = s(df["source"])
    df["_status"] = s(df["status"])
    df["_status_l"] = df["_status"].str.lower()
    df["_source_l"] = df["_source"].str.lower()
    df["_sector_u"] = s(df["sector"]).str.upper()
    df["_measure_u"] = s(df["measure"]).str.upper()
    df["_measure_l"] = df["_measure_u"].str.lower()
    df["_price_s"] = s(df["price"])
    df["_price_l"] = df["_price_s"].str.lower()
    df["_unit_s"] = s(df["unit"])
    df["_unit_l"] = df["_unit_s"].str.lower()
    df["_geo_id"] = s(df["geo_id"])
    df["_geo_name"] = s(df["geo_name"])

    df["_level_num"] = pd.to_numeric(df["level"], errors="coerce")
    df["_year_num"] = pd.to_numeric(df["year"], errors="coerce")
    df["_value_num"] = pd.to_numeric(df["value"], errors="coerce")
    df["_year_ok"] = df["_year_num"].between(YEAR_MIN, YEAR_MAX) & df["_year_num"].notna()
    df["_value_ok"] = df["_value_num"].notna() & np.isfinite(
        df["_value_num"].to_numpy(dtype=float, na_value=np.nan)
    )

    p = df["_price_l"]
    pc = pd.Series("other", index=df.index, dtype=object)
    pc = pc.mask(p.str.contains(r"ppp|pps|international", regex=True), "ppp")
    pc = pc.mask((pc == "other") & p.str.contains(r"constant|const|volume|real", regex=True), "constant")
    pc = pc.mask((pc == "other") & p.str.contains(r"current|nominal", regex=True), "current")
    df["_price_class"] = pc

    m = df["_measure_u"]
    ml = df["_measure_l"]
    ul = df["_unit_l"]
    perworker = (
        m.isin(["GDP_PW"])
        | ml.str.contains(r"per[_ ]?worker|per[_ ]?employed|per[_ ]?employment", regex=True)
        | ul.str.contains(r"per[_ ]?worker|per[_ ]?employed|per[_ ]?employment", regex=True)
    )
    percap = (~perworker) & (
        m.isin(["GDP_PC", "GVA_PC", "GRP_PC"])
        | ml.str.contains(r"per[_ ]?capita|percap|per[_ ]?person|per[_ ]?head", regex=True)
        | ul.str.contains(r"per[_ ]?capita|percap|per[_ ]?person|per[_ ]?head", regex=True)
    )
    index = (~perworker) & (~percap) & (
        ml.str.contains(r"rel_eu27|index|growth|rate|share", regex=True)
        | ul.str.contains(r"pct|percent|index|ratio", regex=True)
    )
    amount = (~perworker) & (~percap) & (~index) & m.isin(["GDP", "GVA", "GRP"])
    vk = pd.Series("other", index=df.index, dtype=object)
    vk = vk.mask(perworker, "per_worker")
    vk = vk.mask(percap, "per_capita")
    vk = vk.mask(index, "index_or_rate")
    vk = vk.mask(amount, "amount")
    df["_value_kind"] = vk

    mc = pd.Series("非金额", index=df.index, dtype=object)
    mc = mc.mask(amount & m.isin(["GDP", "GRP"]) & (df["_sector_u"] == "TOTAL"), "GDP总额")
    mc = mc.mask(amount & (m == "GVA"), "GVA")
    mc = mc.mask(amount & m.isin(["GDP", "GRP"]) & (df["_sector_u"] != "TOTAL"), "GDP其他")
    # Effective GDP TOTAL statistics only count strictly positive values.
    bad_gdp = (mc == "GDP总额") & (df["_value_num"] <= 0)
    df["_nonpositive_gdp_total"] = bad_gdp
    mc = mc.mask(bad_gdp, "GDP总额非正")
    df["_measure_class"] = mc

    if source_dir == "07_china" and col_has_values(df, "sector_basis"):
        sb = s(df["sector_basis"]).str.lower()
        sb = sb.where(sb != "", "3sector")
    elif source_dir == "09_ardeco":
        ss = s(df["sector_scheme"]).str.lower() if col_has_values(df, "sector_scheme") else pd.Series("", index=df.index, dtype=object)
        sb = ss.where(ss != "", "nace2_other")
        cur_eur = (
            df["_price_l"].eq("current")
            & df["_unit_l"].eq("mio_eur")
            & df["_sector_u"].isin(["A", "I", "S"])
            & ss.isin(["nace2_10sector", "nace2_broad_derived"])
        )
        sb = sb.mask(cur_eur, "nace2_3sector_eur_current")
    elif source_dir == "04_eurostat" and col_has_values(df, "sector_scheme"):
        sb = s(df["sector_scheme"]).str.lower()
        sb = sb.where(sb != "", "3sector")
    elif source_dir == "02_dose":
        sb = pd.Series("3sector_isic", index=df.index, dtype=object)
    elif source_dir == "01_national":
        sb = pd.Series("3sector", index=df.index, dtype=object)
    elif source_dir == "04_eurostat":
        sb = pd.Series("3sector", index=df.index, dtype=object)
    elif source_dir == "05_oecd":
        sb = pd.Series("oecd_regional_gva", index=df.index, dtype=object)
    elif source_dir == "10_latam":
        sb = pd.Series("cepalstat_isic_detail_no_canonical_AIS", index=df.index, dtype=object)
    else:
        sb = pd.Series("source_default", index=df.index, dtype=object)
    df["_sector_basis"] = sb

    uniq = {st: classify_status_value(source_dir, source_file, src, st)
            for st, src in df[["_status", "_source"]].drop_duplicates().itertuples(index=False, name=None)}
    df["_status_class"] = df["_status"].map(uniq).fillna(CLASS_OTHER)

    if source_dir == "01_national" and "imf_weo" in source_file:
        if "is_projection" in df.columns:
            df.loc[to_bool(df["is_projection"]), "_status_class"] = CLASS_FORECAST
        df.loc[df["_status_l"].eq("inferred_estimate"), "_status_class"] = CLASS_EST
        df.loc[df["_status_l"].eq("inferred_projection"), "_status_class"] = CLASS_FORECAST
    if source_dir == "02_dose":
        if "is_derived" in df.columns:
            df.loc[to_bool(df["is_derived"]), "_status_class"] = CLASS_DERIVED
        if "model_prediction_used" in df.columns:
            df.loc[to_bool(df["model_prediction_used"]), "_status_class"] = CLASS_EST
        sd_l = cs("status_detail").str.lower()
        inf = df["_status_l"].eq("compiled_inferred_scale_correction") | sd_l.str.contains(
            "inferred scale correction", regex=False
        )
        df.loc[inf, "_status_class"] = CLASS_EST
        if "direct_report_ok" in df.columns:
            dro = to_bool_na(df["direct_report_ok"])
            not_ok = (dro == False).fillna(False)
            df.loc[not_ok & ~df["_status_class"].eq(CLASS_EST), "_status_class"] = CLASS_OTHER
    if source_dir == "04_eurostat":
        if "is_derived" in df.columns:
            isd = to_bool(df["is_derived"])
            df.loc[isd & (df["_status_class"] == CLASS_STAT), "_status_class"] = CLASS_DERIVED
        if "is_estimated" in df.columns:
            df.loc[to_bool(df["is_estimated"]), "_status_class"] = CLASS_EST
        if "is_definition_differs" in df.columns:
            df.loc[to_bool(df["is_definition_differs"]), "_status_class"] = CLASS_OTHER
    if source_dir == "05_oecd":
        si = cs("status_inherited").str.upper()
        df.loc[df["_status"].str.upper().eq("DERIVED") & si.eq("E"), "_status_class"] = CLASS_EST
        df.loc[df["_status"].str.upper().eq("DERIVED") & si.eq("D"), "_status_class"] = CLASS_OTHER
    if source_dir == "07_china":
        flag_txt = (cs("source_flag") + " " + cs("status_detail")).str.lower()
        partial = flag_txt.str.contains("county_agg_partial", regex=False) & df["_status_l"].eq("county_aggregate_derived")
        df.loc[partial, "_status_class"] = CLASS_OTHER
    if source_dir == "09_ardeco":
        if "is_forecast" in df.columns:
            df.loc[to_bool(df["is_forecast"]), "_status_class"] = CLASS_FORECAST
        if "is_backcast" in df.columns:
            df.loc[to_bool(df["is_backcast"]), "_status_class"] = CLASS_EST
    if source_dir == "10_latam":
        if "flag_estimate" in df.columns:
            df.loc[to_bool(df["flag_estimate"]), "_status_class"] = CLASS_EST

    agg = pd.Series(False, index=df.index)
    for c in ("is_aggregate", "is_extra_regio"):
        if c in df.columns:
            agg = agg | to_bool(df[c])
    if "geo_type" in df.columns:
        gt = s(df["geo_type"]).str.lower()
        agg = agg | gt.isin(["aggregate", "extra_regio"])
    if "geo_level_type" in df.columns:
        glt = s(df["geo_level_type"]).str.lower()
        agg = agg | glt.isin(["aggregate", "extra_regio", "supranational"])
    if source_dir == "07_china":
        agg = agg | df["_status_l"].isin(["intl_official_aggregate", "no_data"])
    geo_u = df["_geo_id"].str.upper()
    agg = agg | geo_u.isin(["EU27_2020", "EU27", "EU28", "OECD", "WORLD", "WLD"])
    df["_is_aggregate"] = agg

    if source_dir == "04_eurostat" and col_has_values(df, "is_canonical_sector"):
        df["_canonical_ok"] = to_bool(df["is_canonical_sector"])
    else:
        df["_canonical_ok"] = True
    if source_dir == "07_china" and col_has_values(df, "sector_triplet_complete"):
        tc = to_bool_na(df["sector_triplet_complete"])
        df["_triplet_ok"] = ~((tc == False).fillna(False))
    else:
        df["_triplet_ok"] = True
    df["_entity_ok"] = df["entity_key"].str.len() > 0
    return df


def new_metric() -> dict[str, Any]:
    return {
        "any_sources": set(), "any_records": 0, "amount_sources": set(),
        "stat_amount_sources": set(), "stat_gdp_sources": set(), "stat_gdp_prices": set(),
        "derived_gdp_sources": set(), "mixed_gdp_sources": set(),
        "estimated_gdp_sources": set(), "forecast_gdp_sources": set(),
        "derived_any_amount": set(), "mixed_any_amount": set(),
        "estimated_any_amount": set(), "forecast_any_amount": set(),
        "gva_sources": set(), "percap_sources": set(), "percap_only_sources": set(),
        "perworker_sources": set(), "percap_model_sources": set(),
        "gva_total_stat_sources": set(), "gva_total_support_sources": set(),
        "industry_support_sources": set(),
        "nonamount_sources": set(), "model_any_sources": set(), "stat_gdp_geo": set(),
    }


def update_metrics(df: pd.DataFrame, metrics: dict[tuple, dict]) -> None:
    if len(df) == 0:
        return
    amt = df[df["_value_kind"] == "amount"]
    if len(amt):
        g = amt.groupby(
            ["entity_key", "_level_num", "_year_num", "_source", "_status_class",
             "_measure_class", "_price_class"], observed=True
        ).size()
        for (ent, lvl, yr, src, scls, mc, pc), cnt in g.items():
            m = metrics[(ent, int(lvl), int(yr))]
            m["any_sources"].add(src)
            m["any_records"] += int(cnt)
            m["amount_sources"].add(src)
            if mc == "GDP总额非正":
                continue
            if scls == CLASS_STAT:
                m["stat_amount_sources"].add(src)
            elif scls == CLASS_DERIVED:
                m["derived_any_amount"].add(src)
            elif scls == CLASS_MIXED:
                m["mixed_any_amount"].add(src)
            elif scls == CLASS_EST:
                m["estimated_any_amount"].add(src)
            elif scls == CLASS_FORECAST:
                m["forecast_any_amount"].add(src)
            if mc == "GDP总额":
                if scls == CLASS_STAT:
                    m["stat_gdp_sources"].add(src)
                    m["stat_gdp_prices"].add(pc)
                elif scls == CLASS_DERIVED:
                    m["derived_gdp_sources"].add(src)
                elif scls == CLASS_MIXED:
                    m["mixed_gdp_sources"].add(src)
                elif scls == CLASS_EST:
                    m["estimated_gdp_sources"].add(src)
                elif scls == CLASS_FORECAST:
                    m["forecast_gdp_sources"].add(src)
            elif mc == "GVA":
                m["gva_sources"].add(src)
            if scls in (CLASS_EST, CLASS_FORECAST):
                m["model_any_sources"].add(src)

    perc = df[df["_value_kind"].isin(["per_capita", "per_worker"])]
    if len(perc):
        g = perc.groupby(["entity_key", "_level_num", "_year_num", "_source", "_value_kind", "_status_class"],
                         observed=True).size()
        for (ent, lvl, yr, src, vkind, scls), cnt in g.items():
            m = metrics[(ent, int(lvl), int(yr))]
            m["any_sources"].add(src)
            m["any_records"] += int(cnt)
            m["percap_sources"].add(src)
            if vkind == "per_capita":
                m["percap_only_sources"].add(src)
            else:
                m["perworker_sources"].add(src)
            if scls in (CLASS_EST, CLASS_FORECAST):
                m["percap_model_sources"].add(src)
                m["model_any_sources"].add(src)

    # GVA TOTAL (positive) and substantive industry GVA support (stat/derived/mixed, nonzero)
    gva_tot = amt[
        amt["_measure_u"].eq("GVA") & amt["_sector_u"].eq("TOTAL")
        & (amt["_value_num"] > 0)
        & amt["_status_class"].isin([CLASS_STAT, CLASS_DERIVED, CLASS_MIXED])
    ]
    if len(gva_tot):
        g = gva_tot.groupby(
            ["entity_key", "_level_num", "_year_num", "_source", "_status_class"], observed=True
        ).size()
        for (ent, lvl, yr, src, scls), cnt in g.items():
            m = metrics[(ent, int(lvl), int(yr))]
            m["gva_total_support_sources"].add(src)
            if scls == CLASS_STAT:
                m["gva_total_stat_sources"].add(src)
    ind = amt[
        amt["_measure_u"].eq("GVA") & ~amt["_sector_u"].eq("TOTAL")
        & (amt["_value_num"].abs() > 1e-12)
        & amt["_status_class"].isin([CLASS_STAT, CLASS_DERIVED, CLASS_MIXED])
    ]
    if len(ind):
        g = ind.groupby(["entity_key", "_level_num", "_year_num", "_source"], observed=True).size()
        for (ent, lvl, yr, src), cnt in g.items():
            m = metrics[(ent, int(lvl), int(yr))]
            m["industry_support_sources"].add(src)

    other = df[df["_value_kind"].isin(["index_or_rate", "other"])]
    if len(other):
        g = other.groupby(["entity_key", "_level_num", "_year_num", "_source", "_value_kind"],
                          observed=True).size()
        for (ent, lvl, yr, src, vk), cnt in g.items():
            m = metrics[(ent, int(lvl), int(yr))]
            m["any_sources"].add(src)
            m["any_records"] += int(cnt)
            m["nonamount_sources"].add(src)

    sg = amt[(amt["_status_class"] == CLASS_STAT) & (amt["_measure_class"] == "GDP总额")]
    if len(sg):
        g = sg.groupby(["entity_key", "_level_num", "_year_num"], observed=True)["_geo_id"].agg(
            lambda x: set(x.unique())
        )
        for (ent, lvl, yr), geoset in g.items():
            metrics[(ent, int(lvl), int(yr))]["stat_gdp_geo"].update(geoset)


def collect_group_rows(df: pd.DataFrame, file_groups: dict, file_gdp: dict) -> None:
    if len(df) == 0:
        return
    amt = df[(df["_value_kind"] == "amount") & df["_status_class"].isin(VALID_GROUP_CLASSES)]
    if len(amt) == 0:
        return
    gva = amt[
        (amt["_measure_class"] == "GVA")
        & amt["_sector_u"].isin(["A", "I", "S"])
        & amt["_canonical_ok"]
        & amt["_triplet_ok"]
    ]
    if len(gva):
        sec_idx = {"A": 0, "I": 1, "S": 2}
        rows = gva[[
            "_source", "entity_key", "_level_num", "_geo_id", "_year_num",
            "_price_l", "_unit_l", "_sector_basis", "_sector_u", "_status_class", "_value_num",
        ]].itertuples(index=False, name=None)
        for src, ent, lvl, geo, yr, pn, un, basis, sec, scls, val in rows:
            key = (src, ent, int(lvl), geo, int(yr), pn, un, basis)
            arr = file_groups.get(key)
            if arr is None:
                # [bits A/I/S, nonzero A/I/S, negative A/I/S]
                arr = [0, 0, 0, 0, 0, 0, 0, 0, 0]
                file_groups[key] = arr
            si = sec_idx[sec]
            arr[si] |= CLASS_BIT[scls]
            v = float(val)
            if abs(v) > 1e-12:
                arr[3 + si] = 1
            if v < -1e-12:
                arr[6 + si] = 1
    gdp = amt[(amt["_measure_class"] == "GDP总额") & (amt["_value_num"] > 0)]
    if len(gdp):
        rows = gdp[[
            "_source", "entity_key", "_level_num", "_geo_id", "_year_num",
            "_price_l", "_unit_l", "_status_class",
        ]].itertuples(index=False, name=None)
        for src, ent, lvl, geo, yr, pn, un, scls in rows:
            key = (src, ent, int(lvl), geo, int(yr), pn, un)
            file_gdp[key] = file_gdp.get(key, 0) | CLASS_BIT[scls]


def combine_bits(bits: int) -> str:
    if bits & CLASS_BIT[CLASS_FORECAST]:
        return CLASS_FORECAST
    if bits & CLASS_BIT[CLASS_MIXED]:
        return CLASS_MIXED
    if bits & CLASS_BIT[CLASS_EST]:
        return CLASS_EST
    if bits & CLASS_BIT[CLASS_DERIVED]:
        return CLASS_DERIVED
    if bits & CLASS_BIT[CLASS_STAT]:
        return CLASS_STAT
    return CLASS_OTHER


def finalize_file_groups_with_dir(file_groups: dict, file_gdp: dict,
                                  group_summary: dict, source_dir: str,
                                  diag: dict | None = None,
                                  extra_gdp: dict | None = None) -> None:
    for key, arr in file_groups.items():
        if len(arr) < 9:
            arrival = list(arr) + [0] * (9 - len(arr))
            arr = arrival
        bits = arr[0:3]
        nz = arr[3:6]
        neg = arr[6:9]
        if not (bits[0] and bits[1] and bits[2]):
            continue
        src, ent, lvl, geo, yr, pn, un, basis = key
        if not any(nz):
            # all three A/I/S are zero -> drop complete group (partial zero/negative still kept)
            if diag is not None:
                diag["all_zero_groups"] = diag.get("all_zero_groups", 0) + 1
                if len(diag.setdefault("all_zero_examples", [])) < 80:
                    diag["all_zero_examples"].append({
                        "检查项": "完整三行业全零组已剔除",
                        "source_dir": source_dir, "source": src, "entity_key": ent,
                        "geo_id": geo, "year": int(yr), "level": int(lvl),
                        "price": pn, "unit": un, "sector_basis": basis,
                        "说明": "A=I=S=0，不构成有效三产业完整组",
                    })
            continue
        if diag is not None:
            if any(nz) and not all(nz):
                diag["partial_zero_groups_kept"] = diag.get("partial_zero_groups_kept", 0) + 1
            if any(neg):
                diag["negative_groups_kept"] = diag.get("negative_groups_kept", 0) + 1
        comb = combine_bits(bits[0] | bits[1] | bits[2])
        if comb == CLASS_OTHER:
            continue
        gdp_key = (src, ent, lvl, geo, yr, pn, un)
        has_gdp = 1 if (file_gdp.get(gdp_key, 0) or (extra_gdp is not None and extra_gdp.get(gdp_key, 0))) else 0
        gk = (ent, int(lvl), int(yr), source_dir, src, pn, un, basis, comb)
        cell = group_summary.get(gk)
        if cell is None:
            cell = [0, 0]
            group_summary[gk] = cell
        cell[0] += 1
        cell[1] += has_gdp


def discover_90_partitions(root: Path, release_dir: Path | None = None):
    if release_dir not in (None, ""):
        rdir = Path(release_dir).resolve()
    else:
        rdir = None
        for cand in (root / "release", root / "integration_release"):
            if (cand / "long" / "by_source").is_dir():
                rdir = cand.resolve()
                break
        if rdir is None:
            rdir = resolve_release_dir(None, root)
    long_root = rdir / "long" / "by_source"
    if not long_root.is_dir():
        raise FileNotFoundError(f"release long by_source not found: {long_root}")
    index_rows = []
    idx_path = rdir / "index" / "file_index.csv"
    if idx_path.exists():
        with idx_path.open(encoding="utf-8-sig", newline="") as f:
            index_rows = list(csv.DictReader(f))
    idx_by_part = {}
    for r in index_rows:
        key = (r.get("source_dir", ""), r.get("partition_key", ""))
        d = idx_by_part.setdefault(key, {
            "source_file": r.get("source_file", ""),
            "source_file_sha256": r.get("source_file_sha256", ""),
            "license_status": r.get("license_status", ""),
            "license_note": r.get("license_note", ""),
            "indexed_rows": 0, "min_year": "", "max_year": "",
        })
        try:
            d["indexed_rows"] += int(float(r.get("rows", 0) or 0))
        except Exception:
            pass
        for k in ("min_year", "max_year"):
            if r.get(k):
                try:
                    v = int(float(r[k]))
                    if not d[k]:
                        d[k] = v
                    elif k == "min_year":
                        d[k] = min(d[k], v)
                    else:
                        d[k] = max(d[k], v)
                except Exception:
                    pass
    out = []
    for sdir in sorted(long_root.iterdir(), key=lambda p: p.name):
        if not sdir.is_dir():
            continue
        for pdir in sorted(sdir.iterdir(), key=lambda p: p.name):
            if not pdir.is_dir():
                continue
            parts = sorted(pdir.glob("*.parquet"), key=lambda p: p.name)
            if not parts:
                continue
            meta = idx_by_part.get((sdir.name, pdir.name), {})
            out.append({
                "source_dir": sdir.name, "partition_key": pdir.name,
                "partition_dir": pdir, "parts": parts,
                "source_file": meta.get("source_file", ""),
                "source_file_sha256": meta.get("source_file_sha256", ""),
                "license_status": meta.get("license_status", ""),
                "license_note": meta.get("license_note", ""),
                "indexed_rows": meta.get("indexed_rows", 0),
                "min_year": meta.get("min_year", ""),
                "max_year": meta.get("max_year", ""),
            })
    return out, rdir


def read_release_manifest(rdir: Path) -> dict:
    p = rdir / "manifest" / "release_manifest.json"
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def write_csv(path: Path, fieldnames: list[str], rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in fieldnames})


def yn(b: bool) -> str:
    return "是" if b else "否"


def fmt_years(years: set[int]) -> tuple[int, str, str]:
    if not years:
        return 0, "", ""
    return len(years), min(years), max(years)


def join_sorted(x) -> str:
    return ";".join(sorted(str(v) for v in x if str(v) != ""))


def build_outputs(root: Path, out_dir: Path, batch_size: int = 150000,
                  release_dir: Path | None = None,
                  catalog_path: Path | None = None) -> dict:
    t0 = pd.Timestamp.now()
    root = Path(root).resolve()
    try:
        out_dir = ensure_safe_output_dir(out_dir, root, existing_markers=("00_运行统计.json",))
    except ValueError as exc:
        raise SystemExit(f"OUTPUT SAFETY ERROR: {exc}")
    if catalog_path in (None, ""):
        catalog_path = resolve_catalog(None, root)
    else:
        catalog_path = Path(catalog_path).resolve()
    catalog, lookup = load_catalog(catalog_path)
    base_keys = sorted(catalog.keys())
    base_set = set(base_keys)

    partitions, rdir = discover_90_partitions(root, release_dir)
    total_part_files = sum(len(p["parts"]) for p in partitions)
    manifest90 = read_release_manifest(rdir)

    metrics: dict[tuple, dict] = defaultdict(new_metric)
    group_summary: dict[tuple, list[int]] = {}
    status_counter: Counter = Counter()
    neg1_entities: set[str] = set()
    obs_names: dict[str, str] = {}
    file_info_rows: list[dict] = []
    file_excl_rows: list[dict] = []
    level_diag: Counter = Counter()
    global_gdp_matches: dict = {}
    special: Counter = Counter()
    total_rows_all = 0
    rows_no_entity = 0
    zero_diag: dict = {"all_zero_groups": 0, "all_zero_examples": [],
                       "partial_zero_groups_kept": 0, "negative_groups_kept": 0}
    gdp_nonpos_examples: dict = {}

    for pinfo in partitions:
        source_dir = pinfo["source_dir"]
        partition_key = pinfo["partition_key"]
        source_file_meta = pinfo["source_file"] or f"{source_dir}/{partition_key}"
        pf_list = []
        for p in pinfo["parts"]:
            pf = open_parquet_retry(p)
            pf_list.append((p, pf))
        sha_input = pinfo["source_file_sha256"] or ""

        file_groups: dict = {}
        file_gdp: dict = {}
        stats = Counter()
        breakdown = Counter()
        ymin, ymax = 9999, 0
        seen_any = False

        for path, pf in pf_list:
            schema_names = set(pf.schema_arrow.names)
            cols = [c for c in LONG90_COLS if c in schema_names]
            for batch in pf.iter_batches(batch_size=batch_size, columns=cols):
                df = batch.to_pandas()
                if len(df) == 0:
                    continue
                stats["total_rows"] += len(df)
                yv = pd.to_numeric(df.get("year"), errors="coerce")
                if yv.notna().any():
                    seen_any = True
                    ymin = min(ymin, int(yv.min()))
                    ymax = max(ymax, int(yv.max()))
                df = normalize_batch(df, source_dir, source_file_meta, lookup, preserve_entity=True)

                year_bad = ~df["_year_ok"]
                value_bad = df["_year_ok"] & ~df["_value_ok"]
                level_bad = df["_year_ok"] & df["_value_ok"] & ~df["_level_num"].isin(BASE_LEVELS)
                base_ok = df["_year_ok"] & df["_value_ok"] & df["_level_num"].isin(BASE_LEVELS)
                entity_bad = base_ok & ~df["_entity_ok"]
                agg_bad = base_ok & df["_entity_ok"] & df["_is_aggregate"]
                keep = base_ok & df["_entity_ok"] & ~df["_is_aggregate"]

                stats["year_bad"] += int(year_bad.sum())
                stats["value_bad"] += int(value_bad.sum())
                stats["level_bad"] += int(level_bad.sum())
                stats["entity_bad"] += int(entity_bad.sum())
                stats["agg_bad"] += int(agg_bad.sum())
                stats["processed"] += int(keep.sum())
                rows_no_entity += int(entity_bad.sum())

                neg1 = df["_level_num"] == -1
                if neg1.any():
                    neg1_entities.update(str(x) for x in df.loc[neg1 & df["_entity_ok"], "entity_key"].dropna().unique())

                dfk = df.loc[keep].copy()
                if len(dfk) == 0:
                    continue

                obs_mask = dfk["entity_key"].str.startswith("OBS:")
                if obs_mask.any():
                    for ek, nm in dfk.loc[obs_mask, ["entity_key", "_geo_name"]].drop_duplicates().itertuples(index=False, name=None):
                        if ek not in obs_names and str(nm).strip():
                            obs_names[ek] = str(nm).strip()

                class90 = s(dfk["status_class"]) if "status_class" in dfk.columns else pd.Series([""] * len(dfk), index=dfk.index)
                dfk["_class90"] = class90
                sc = dfk.groupby(
                    ["_source", "_status", "_status_class", "_value_kind", "_class90"], observed=True
                ).size()
                for (src, st, scls, vk, c90), cnt in sc.items():
                    status_counter[(source_dir, src, st, scls, vk, c90)] += int(cnt)
                bc = dfk.groupby(["_value_kind", "_status_class"], observed=True).size()
                for (vk, scls), cnt in bc.items():
                    breakdown[(vk, scls)] += int(cnt)

                if "level_mapped" in dfk.columns:
                    lm = dfk.groupby(["_level_num", "level_mapped"], observed=True).size()
                    for (lvl, mp), cnt in lm.items():
                        level_diag[(source_dir, int(lvl), bool(to_bool(pd.Series([mp])).iloc[0]))] += int(cnt)
                else:
                    for lvl, cnt in dfk["_level_num"].value_counts().items():
                        level_diag[(source_dir, int(lvl), False)] += int(cnt)

                stat_mask = dfk["_status_class"].eq(CLASS_STAT)
                der_mask = dfk["_status_class"].eq(CLASS_DERIVED)
                if source_dir == "04_eurostat":
                    special["eurostat_rel_index_rows"] += int(dfk["_measure_l"].eq("gdp_pc_rel_eu27").sum())
                if source_dir == "05_oecd":
                    der_rows = dfk["_status"].str.upper().eq("DERIVED")
                    si_up = s(dfk["status_inherited"]).str.upper() if "status_inherited" in dfk.columns else pd.Series([""] * len(dfk), index=dfk.index)
                    special["05_DERIVED_total"] += int(der_rows.sum())
                    special["05_DERIVED_status_inherited_E"] += int((der_rows & si_up.eq("E")).sum())
                    special["05_DERIVED_status_inherited_D"] += int((der_rows & si_up.eq("D")).sum())
                    special["05_DERIVED_status_inherited_A_P_B"] += int((der_rows & si_up.isin(["A", "P", "B"])).sum())
                if source_dir == "10_latam":
                    fe = to_bool(dfk["flag_estimate"]) if "flag_estimate" in dfk.columns else pd.Series(False, index=dfk.index)
                    special["10_flag_estimate_true"] += int(fe.sum())
                    if "flag_preliminary" in dfk.columns:
                        special["10_flag_preliminary_true"] += int(to_bool(dfk["flag_preliminary"]).sum())
                    if "flag_provisional" in dfk.columns:
                        special["10_flag_provisional_true"] += int(to_bool(dfk["flag_provisional"]).sum())
                if source_dir == "02_dose":
                    special["02_inferred_scale_correction"] += int(
                        (dfk["_status_l"].eq("compiled_inferred_scale_correction") |
                         s(dfk["status_detail"]).str.lower().str.contains("inferred scale correction", regex=False)).sum()
                    )
                    special["02_DOSE_derived_rows"] += int((dfk["_source_l"].eq("dose") & der_mask).sum())
                    special["02_GSM_filled_rows"] += int((dfk["_source_l"].eq("gsm_gdp") & dfk["_status_l"].eq("filled")).sum())
                    if "direct_report_ok" in dfk.columns:
                        dro_false = (to_bool_na(dfk["direct_report_ok"]) == False).fillna(False)
                        special["02_direct_report_ok_false_total"] += int(dro_false.sum())
                        special["02_direct_report_ok_false_compiled_gdp"] += int((dro_false & dfk["_status_l"].eq("compiled")).sum())
                        special["02_direct_report_ok_false_derived_gva"] += int((dro_false & dfk["_status_l"].eq("derived_sector_amount")).sum())
                if source_dir == "03_kummu":
                    special["03_kummu_all_rows"] += int(len(dfk))
                    special["03_kummu_percap_rows"] += int(dfk["_value_kind"].eq("per_capita").sum())
                    special["03_kummu_downscaled_rows"] += int(dfk["_status_l"].str.contains("downscaled").sum())
                if source_dir == "07_china":
                    sf_txt = (s(dfk["source_flag"]) + " " + s(dfk["status_detail"])).str.lower()
                    special["07_wiki_compiled_rows"] += int(dfk["_status_l"].eq("wiki_compiled").sum())
                    special["07_county_agg_partial_rows"] += int(sf_txt.str.contains("county_agg_partial", regex=False).sum())
                    special["07_county_agg_full_rows"] += int(sf_txt.str.contains("county_agg_full", regex=False).sum())
                    special["07_mixed_county_targets_chain_rows"] += int(dfk["_status_l"].eq("mixed_county_targets_chain").sum())
                    special["07_predicted_growth_rows"] += int(dfk["_status_l"].eq("predicted_growth").sum())
                    special["07_city_yearbook_rows"] += int(dfk["_status_l"].eq("city_yearbook").sum())
                    special["07_regional_yearbook_rows"] += int(dfk["_status_l"].eq("regional_yearbook").sum())
                    special["07_official_yearbook_rows"] += int(dfk["_status_l"].eq("official_yearbook").sum())
                special["rows_with_entity_key"] += int(len(dfk))
                special["rows_base_entity"] += int(dfk["entity_key"].isin(base_set).sum())
                special["rows_obs_entity"] += int((~dfk["entity_key"].isin(base_set)).sum())

                bad_gdp = dfk[dfk["_nonpositive_gdp_total"]]
                if len(bad_gdp):
                    special["gdp_total_nonpositive_rows"] += int(len(bad_gdp))
                    special["gdp_total_zero_rows"] += int((bad_gdp["_value_num"] == 0).sum())
                    special["gdp_total_negative_rows"] += int((bad_gdp["_value_num"] < 0).sum())
                    for row in bad_gdp[["_source", "entity_key", "_geo_id", "_year_num", "_level_num",
                                        "_price_s", "_unit_s", "_value_num"]].drop_duplicates().head(30).itertuples(index=False, name=None):
                        src_x, ent_x, geo_x, yr_x, lvl_x, pr_x, un_x, val_x = row
                        k = (source_dir, src_x, ent_x, geo_x, int(yr_x), int(lvl_x), pr_x, un_x)
                        if k not in gdp_nonpos_examples:
                            gdp_nonpos_examples[k] = "GDP=0" if float(val_x) == 0 else "GDP<0"

                y26 = dfk[dfk["_year_num"].eq(CURRENT_YEAR)]
                if len(y26):
                    special["year2026_rows"] += int(len(y26))
                    special["year2026_stat_gdp_total_rows"] += int(
                        (y26["_status_class"].eq(CLASS_STAT) & y26["_measure_class"].eq("GDP总额")).sum()
                    )
                    special["year2026_forecast_rows"] += int(y26["_status_class"].eq(CLASS_FORECAST).sum())

                update_metrics(dfk, metrics)
                collect_group_rows(dfk, file_groups, file_gdp)

        finalize_file_groups_with_dir(file_groups, file_gdp, group_summary, source_dir,
                                      diag=zero_diag, extra_gdp=global_gdp_matches)
        for gk, gv in file_gdp.items():
            global_gdp_matches[gk] = global_gdp_matches.get(gk, 0) | gv
        file_groups.clear()
        file_gdp.clear()

        file_info_rows.append({
            "source_dir": source_dir, "partition_key": partition_key,
            "source_file": source_file_meta, "license_status": pinfo["license_status"],
            "总行数": stats["total_rows"],
            "年份最小": ymin if seen_any else "", "年份最大": ymax if seen_any else "",
            "分区文件数": len(pinfo["parts"]), "release索引行数": pinfo["indexed_rows"],
            "source_file_sha256": sha_input,
            "说明": "直接读取release long分区，采用release最终level/entity_key；只输出覆盖计数，不导出金额值",
        })
        def bsum(vk, cls=None):
            if cls is None:
                return sum(v for (k1, k2), v in breakdown.items() if k1 == vk)
            return breakdown.get((vk, cls), 0)
        file_excl_rows.append({
            "source_dir": source_dir, "partition_key": partition_key,
            "source_file": source_file_meta, "总行数": stats["total_rows"],
            "年份越界": stats["year_bad"], "无效数值": stats["value_bad"],
            "非0-3级(含-1)": stats["level_bad"], "无实体键": stats["entity_bad"],
            "聚合/域外/无数据": stats["agg_bad"], "进入0-3统计行数": stats["processed"],
            "其中_统计实际金额": bsum("amount", CLASS_STAT),
            "其中_明确派生金额": bsum("amount", CLASS_DERIVED),
            "其中_混合金额": bsum("amount", CLASS_MIXED),
            "其中_估计模型金额": bsum("amount", CLASS_EST),
            "其中_预测金额": bsum("amount", CLASS_FORECAST),
            "其中_其他排除金额": bsum("amount", CLASS_OTHER),
            "其中_人均劳均": bsum("per_capita"),
            "其中_指数比率": bsum("index_or_rate"),
            "其中_其他非金额": bsum("other"),
            "处理状态": "已处理",
        })
        total_rows_all += stats["total_rows"]
        print(f"[release-long] {source_dir}/{partition_key}: rows={stats['total_rows']}, kept_0_3={stats['processed']}, "
              f"no_entity={stats['entity_bad']}, lvl_not_0_3={stats['level_bad']}, agg={stats['agg_bad']}")

    def new_level_summary() -> dict:
        return {
            "record_years": set(), "all_sources": set(),
            "stat_gdp_years": set(), "stat_gdp_sources": set(),
            "stat_gdp_price_years": {k: set() for k in ("current", "constant", "ppp", "other")},
            "stat_gdp_geo_union": set(), "stat_gdp_geo_max": 0,
            "stat_amount_years": set(),
            "derived_gdp_years": set(), "mixed_gdp_years": set(),
            "estimated_gdp_years": set(), "forecast_gdp_years": set(),
            "derived_any_years": set(), "mixed_any_years": set(),
            "estimated_any_years": set(), "forecast_any_years": set(),
            "percap_years": set(), "percap_only_years": set(), "perworker_years": set(),
            "percap_model_years": set(), "percap_sources": set(),
            "perworker_sources": set(), "only_model_percap_years": set(),
            "gva_total_stat_years": set(), "gva_total_support_years": set(),
            "industry_support_years": set(),
            "nonamount_years": set(),
            "group_years_by_class": defaultdict(set),
            "group_sources_by_class": defaultdict(set),
            "group_count_by_class": defaultdict(int),
            "group_with_gdp_by_class": defaultdict(int),
            "group_all_years": set(), "group_all_sources": set(),
            "group_geo_total": 0, "group_with_gdp_total": 0,
            "current_year_forecast_years": set(), "model_years": set(),
        }

    L = defaultdict(new_level_summary)
    for (ent, lvl, yr), m in metrics.items():
        ll = L[(ent, int(lvl))]
        yr = int(yr)
        ll["record_years"].add(yr)
        ll["all_sources"].update(m["any_sources"])
        if m["stat_gdp_sources"]:
            ll["stat_gdp_years"].add(yr)
            ll["stat_gdp_sources"].update(m["stat_gdp_sources"])
            for pc in m["stat_gdp_prices"]:
                if pc in ll["stat_gdp_price_years"]:
                    ll["stat_gdp_price_years"][pc].add(yr)
                else:
                    ll["stat_gdp_price_years"]["other"].add(yr)
            ll["stat_gdp_geo_union"].update(m["stat_gdp_geo"])
            ll["stat_gdp_geo_max"] = max(ll["stat_gdp_geo_max"], len(m["stat_gdp_geo"]))
        if m["stat_amount_sources"]:
            ll["stat_amount_years"].add(yr)
        if m["derived_gdp_sources"]:
            ll["derived_gdp_years"].add(yr)
        if m["mixed_gdp_sources"]:
            ll["mixed_gdp_years"].add(yr)
        if m["estimated_gdp_sources"]:
            ll["estimated_gdp_years"].add(yr)
        if m["forecast_gdp_sources"]:
            ll["forecast_gdp_years"].add(yr)
        if m["derived_any_amount"]:
            ll["derived_any_years"].add(yr)
        if m["mixed_any_amount"]:
            ll["mixed_any_years"].add(yr)
        if m["estimated_any_amount"]:
            ll["estimated_any_years"].add(yr)
        if m["forecast_any_amount"]:
            ll["forecast_any_years"].add(yr)
        if m["gva_total_stat_sources"]:
            ll["gva_total_stat_years"].add(yr)
        if m["gva_total_support_sources"]:
            ll["gva_total_support_years"].add(yr)
        if m["industry_support_sources"]:
            ll["industry_support_years"].add(yr)
        if m["percap_sources"]:
            ll["percap_years"].add(yr)
            ll["percap_sources"].update(m["percap_sources"])
        if m["percap_only_sources"]:
            ll["percap_only_years"].add(yr)
        if m["perworker_sources"]:
            ll["perworker_years"].add(yr)
            ll["perworker_sources"].update(m["perworker_sources"])
        if m["percap_model_sources"]:
            ll["percap_model_years"].add(yr)
        if m["model_any_sources"]:
            ll["model_years"].add(yr)
        if m["nonamount_sources"]:
            ll["nonamount_years"].add(yr)
        if yr == CURRENT_YEAR and (m["forecast_gdp_sources"] or m["forecast_any_amount"]):
            ll["current_year_forecast_years"].add(yr)

    group_by_year = defaultdict(lambda: {"classes": set(), "geo": 0, "geo_gdp": 0})
    for gkey, (ng, ngdp) in group_summary.items():
        ent, lvl, yr, sdir, src, pn, un, basis, gcls = gkey
        ll = L[(ent, int(lvl))]
        yr = int(yr)
        ll["group_years_by_class"][gcls].add(yr)
        ll["group_sources_by_class"][gcls].add(src)
        ll["group_count_by_class"][gcls] += int(ng)
        ll["group_with_gdp_by_class"][gcls] += int(ngdp)
        ll["group_all_years"].add(yr)
        ll["group_all_sources"].add(src)
        ll["group_geo_total"] += int(ng)
        ll["group_with_gdp_total"] += int(ngdp)
        gy = group_by_year[(ent, int(lvl), yr)]
        gy["classes"].add(gcls)
        gy["geo"] += int(ng)
        gy["geo_gdp"] += int(ngdp)

    for (ent, lvl, yr), m in metrics.items():
        ll = L[(ent, int(lvl))]
        yr = int(yr)
        stat_group = yr in ll["group_years_by_class"].get(CLASS_STAT, set())
        der_group = yr in ll["group_years_by_class"].get(CLASS_DERIVED, set())
        mix_group = yr in ll["group_years_by_class"].get(CLASS_MIXED, set())
        no_stat = (not m["stat_gdp_sources"]) and (not stat_group)
        no_der_mix = (not m["derived_gdp_sources"]) and (not m["mixed_gdp_sources"]) and (not der_group) and (not mix_group)
        has_model_or_percap = bool(
            m["percap_sources"] or m["estimated_gdp_sources"] or m["forecast_gdp_sources"]
            or m["estimated_any_amount"] or m["forecast_any_amount"]
        )
        support_nonmodel = bool(m["gva_total_support_sources"] or m["industry_support_sources"])
        if no_stat and no_der_mix and (not support_nonmodel) and has_model_or_percap:
            ll["only_model_percap_years"].add(yr)

    # Entity-level positive-existence flags, merged across levels first; then derive "only model/percap".
    ey_flags = defaultdict(lambda: {"gdp_nonmodel": False, "group_nonmodel": False,
                                    "support_nonmodel": False, "model_percap": False})
    for (ent, _lvl, yr), m in metrics.items():
        f = ey_flags[(ent, int(yr))]
        f["gdp_nonmodel"] = f["gdp_nonmodel"] or bool(
            m["stat_gdp_sources"] or m["derived_gdp_sources"] or m["mixed_gdp_sources"]
        )
        f["support_nonmodel"] = f["support_nonmodel"] or bool(
            m["gva_total_support_sources"] or m["industry_support_sources"]
        )
        f["model_percap"] = f["model_percap"] or bool(
            m["percap_sources"] or m["estimated_any_amount"] or m["forecast_any_amount"]
        )
    for (ent, _lvl, yr), gy in group_by_year.items():
        f = ey_flags[(ent, int(yr))]
        if (CLASS_STAT in gy["classes"]) or (CLASS_DERIVED in gy["classes"]) or (CLASS_MIXED in gy["classes"]):
            f["group_nonmodel"] = True
    entity_only_model_years = defaultdict(set)
    for (ent, yr), f in ey_flags.items():
        if ((not f["gdp_nonmodel"]) and (not f["group_nonmodel"])
                and (not f["support_nonmodel"]) and f["model_percap"]):
            entity_only_model_years[ent].add(yr)

    all_obs = sorted(
        {k for k in obs_names}
        | {str(ent) for (ent, _l, _y) in metrics if str(ent) not in base_set}
        | {str(k) for k in neg1_entities if str(k) not in base_set}
    )

    def entity_meta(ek: str) -> dict:
        if ek in catalog:
            r = catalog[ek]
            return {"entity_key": ek, "iso3": r.get("iso3", ""), "wb_code": r.get("wb_code", ""),
                    "name_en": r.get("name_en", ""), "是否基础目录": "是"}
        name = obs_names.get(ek, ek.split(":", 1)[1] if ":" in ek else ek)
        code = ek.split(":", 1)[1] if ":" in ek else ek
        return {"entity_key": ek,
                "iso3": code if (len(code) == 3 and not code.startswith("UN")) else "",
                "wb_code": "", "name_en": name, "是否基础目录": "否"}

    def make_level_row(ek: str, lvl: int) -> dict:
        meta = entity_meta(ek)
        ll = L.get((ek, lvl))
        years = ll["record_years"] if ll else set()
        rec_n, rec_first, rec_last = fmt_years(years)
        stat_gdp_n, stat_gdp_first, stat_gdp_last = fmt_years(ll["stat_gdp_years"] if ll else set())
        if ll:
            geo_union_n = 1 if (lvl == 0 and stat_gdp_n) else len(ll["stat_gdp_geo_union"])
            geo_max_n = 1 if (lvl == 0 and stat_gdp_n) else ll["stat_gdp_geo_max"]
            group_stat = ll["group_years_by_class"][CLASS_STAT]
            group_der = ll["group_years_by_class"][CLASS_DERIVED]
            group_mix = ll["group_years_by_class"][CLASS_MIXED]
            group_est = ll["group_years_by_class"][CLASS_EST]
            group_fc = ll["group_years_by_class"][CLASS_FORECAST]
            group_any = ll["group_all_years"]
            gn, gfirst, glast = fmt_years(group_any)
            latest_stat_actual = max(ll["stat_amount_years"]) if ll["stat_amount_years"] else ""
            return {
                **meta, "level": lvl, "有任意0-3级记录": yn(bool(years)),
                "有记录年数": rec_n, "首记录年": rec_first, "末记录年": rec_last,
                "最新统计实际年": latest_stat_actual, "最新有记录年": rec_last,
                "统计实际金额_年数": len(ll["stat_amount_years"]),
                "统计或明确派生金额_年数": len(ll["stat_amount_years"] | ll["derived_any_years"]),
                "统计GDP总额_年数": stat_gdp_n,
                "统计GDP总额_首年": stat_gdp_first, "统计GDP总额_末年": stat_gdp_last,
                "统计GDP总额_来源": join_sorted(ll["stat_gdp_sources"]),
                "统计+明确派生GDP总额_年数": len(ll["stat_gdp_years"] | ll["derived_gdp_years"]),
                "统计GDP总额_现价年数": len(ll["stat_gdp_price_years"]["current"]),
                "统计GDP总额_不变价年数": len(ll["stat_gdp_price_years"]["constant"]),
                "统计GDP总额_PPP年数": len(ll["stat_gdp_price_years"]["ppp"]),
                "统计GDP总额_其他价格年数": len(ll["stat_gdp_price_years"]["other"]),
                "统计GDP总额_不同地区数_累计并集": geo_union_n,
                "统计GDP总额_单年最多地区数": geo_max_n,
                "派生GDP总额_年数": len(ll["derived_gdp_years"]),
                "混合GDP总额_年数": len(ll["mixed_gdp_years"]),
                "估计或模型GDP总额_年数": len(ll["estimated_gdp_years"]),
                "预测GDP总额_年数": len(ll["forecast_gdp_years"]),
                "当前年2026预测_年数": len(ll["current_year_forecast_years"]),
                "三产业完整组_统计年数": len(group_stat),
                "三产业完整组_派生年数": len(group_der),
                "三产业完整组_统计或派生年数": len(group_stat | group_der),
                "三产业完整组_混合年数": len(group_mix),
                "三产业完整组_估计或模型年数": len(group_est),
                "三产业完整组_预测年数": len(group_fc),
                "三产业完整组_任一口径年数": len(group_any),
                "三产业完整组_首年": gfirst, "三产业完整组_末年": glast,
                "三产业完整组_来源": join_sorted(ll["group_all_sources"]),
                "三产业完整组_地区组数_累计": ll["group_geo_total"],
                "三产业完整组_其中带GDP总额组数_累计": ll["group_with_gdp_total"],
                "人均或劳均记录_年数": len(ll["percap_years"]),
                "其中_人均GDP_PC年数": len(ll["percap_only_years"]),
                "其中_劳均GDP_PW年数": len(ll["perworker_years"]),
                "人均或劳均_来源": join_sorted(ll["percap_sources"]),
                "模型或估计金额_年数": len(ll["estimated_any_years"] | ll["forecast_any_years"]),
                "模型人均_年数": len(ll["percap_model_years"]),
                "仅模型或人均_年数": len(ll["only_model_percap_years"]),
                "仅非金额或指数_年数": len(ll["nonamount_years"]),
                "支持来源_全部": join_sorted(ll["all_sources"]),
                "仅-1层级有记录": yn((not years) and (ek in neg1_entities)),
                "备注": ("仅-1层级有记录（未混入0-3）" if (not years and ek in neg1_entities) else ""),
            }
        return {
            **meta, "level": lvl, "有任意0-3级记录": "否", "有记录年数": 0,
            "首记录年": "", "末记录年": "", "最新统计实际年": "", "最新有记录年": "",
            "统计实际金额_年数": 0, "统计或明确派生金额_年数": 0,
            "统计GDP总额_年数": 0, "统计GDP总额_首年": "", "统计GDP总额_末年": "",
            "统计GDP总额_来源": "", "统计+明确派生GDP总额_年数": 0,
            "统计GDP总额_现价年数": 0, "统计GDP总额_不变价年数": 0,
            "统计GDP总额_PPP年数": 0, "统计GDP总额_其他价格年数": 0,
            "统计GDP总额_不同地区数_累计并集": 0, "统计GDP总额_单年最多地区数": 0,
            "派生GDP总额_年数": 0, "混合GDP总额_年数": 0,
            "估计或模型GDP总额_年数": 0, "预测GDP总额_年数": 0, "当前年2026预测_年数": 0,
            "三产业完整组_统计年数": 0, "三产业完整组_派生年数": 0,
            "三产业完整组_统计或派生年数": 0, "三产业完整组_混合年数": 0,
            "三产业完整组_估计或模型年数": 0, "三产业完整组_预测年数": 0,
            "三产业完整组_任一口径年数": 0, "三产业完整组_首年": "",
            "三产业完整组_末年": "", "三产业完整组_来源": "",
            "三产业完整组_地区组数_累计": 0, "三产业完整组_其中带GDP总额组数_累计": 0,
            "人均或劳均记录_年数": 0, "其中_人均GDP_PC年数": 0, "其中_劳均GDP_PW年数": 0,
            "人均或劳均_来源": "", "模型或估计金额_年数": 0, "模型人均_年数": 0, "仅模型或人均_年数": 0,
            "仅非金额或指数_年数": 0, "支持来源_全部": "",
            "仅-1层级有记录": yn(ek in neg1_entities),
            "备注": ("仅-1层级有记录（未混入0-3）" if ek in neg1_entities else ""),
        }

    level_rows_base = []
    level_rows_obs = []
    for ek in base_keys:
        for lvl in BASE_LEVELS:
            level_rows_base.append(make_level_row(ek, lvl))
    for ek in all_obs:
        for lvl in BASE_LEVELS:
            level_rows_obs.append(make_level_row(ek, lvl))

    def make_concise_rows(keys: list[str]) -> list[dict]:
        out = []
        for ek in keys:
            meta = entity_meta(ek)
            rows_by_lvl = {lvl: make_level_row(ek, lvl) for lvl in BASE_LEVELS}
            lls = {lvl: L.get((ek, lvl)) for lvl in BASE_LEVELS}
            lls = {k: v for k, v in lls.items() if v is not None}

            def union_years(field):
                u = set()
                for ll in lls.values():
                    u |= ll[field]
                return u

            def union_group_years(cls=None):
                u = set()
                for ll in lls.values():
                    u |= ll["group_all_years"] if cls is None else ll["group_years_by_class"][cls]
                return u

            rec_years = union_years("record_years")
            stat_gdp_years = union_years("stat_gdp_years")
            stat_amount_years = union_years("stat_amount_years")
            group_stat_years = union_group_years(CLASS_STAT)
            group_der_years = union_group_years(CLASS_DERIVED)
            group_any_years = union_group_years()
            percap_years = union_years("percap_years")
            percap_only_years = union_years("percap_only_years")
            perworker_years = union_years("perworker_years")
            only_model_years = entity_only_model_years.get(ek, set())
            model_est_amount_years = union_years("estimated_any_years") | union_years("forecast_any_years")
            current_forecast_years = union_years("current_year_forecast_years")
            conv_ts = fmt_years(stat_gdp_years)
            conv_any = fmt_years(group_any_years)
            levels_any = [str(l) for l in BASE_LEVELS if rows_by_lvl[l]["有任意0-3级记录"] == "是"]
            levels_stat_gdp = [str(l) for l in BASE_LEVELS if rows_by_lvl[l]["统计GDP总额_年数"] > 0]
            levels_stat_or_der_gdp = [str(l) for l in BASE_LEVELS if rows_by_lvl[l]["统计+明确派生GDP总额_年数"] > 0]
            levels_group_stat_or_der = [str(l) for l in BASE_LEVELS if rows_by_lvl[l]["三产业完整组_统计或派生年数"] > 0]
            levels_group_any = [str(l) for l in BASE_LEVELS if rows_by_lvl[l]["三产业完整组_任一口径年数"] > 0]
            levels_model_percap = [str(l) for l in BASE_LEVELS if (
                rows_by_lvl[l]["人均或劳均记录_年数"] > 0 or rows_by_lvl[l]["仅模型或人均_年数"] > 0
                or rows_by_lvl[l]["模型或估计金额_年数"] > 0
            )]
            levels_subnat_amount = [str(l) for l in (1, 2, 3) if rows_by_lvl[l]["统计或明确派生金额_年数"] > 0]
            all_sources = set(); group_sources = set(); stat_gdp_sources = set()
            price_years = {k: set() for k in ("current", "constant", "ppp", "other")}
            for ll in lls.values():
                all_sources |= ll["all_sources"]
                group_sources |= ll["group_all_sources"]
                stat_gdp_sources |= ll["stat_gdp_sources"]
                for k in price_years:
                    price_years[k] |= ll["stat_gdp_price_years"][k]
            subnat_amount_years = set()
            for lvl in (1, 2, 3):
                ll = lls.get(lvl)
                if ll is not None:
                    subnat_amount_years |= ll["stat_amount_years"] | ll["derived_any_years"]
            has_any = bool(rec_years)
            only_neg1 = (not has_any) and (ek in neg1_entities)
            out.append({
                **meta,
                "有无0-3级记录": yn(has_any),
                "仅-1层级有记录": yn(only_neg1),
                "支撑层级": ";".join(levels_any),
                "有记录年数": len(rec_years),
                "首记录年": min(rec_years) if rec_years else "",
                "末记录年": max(rec_years) if rec_years else "",
                "最新有记录年": max(rec_years) if rec_years else "",
                "最新统计实际年": max(stat_amount_years) if stat_amount_years else "",
                "有统计GDP总额": yn(bool(stat_gdp_years)),
                "统计GDP总额_年数": len(stat_gdp_years),
                "统计GDP总额_首年": conv_ts[1], "统计GDP总额_末年": conv_ts[2],
                "统计GDP总额_层级": ";".join(levels_stat_gdp),
                "统计GDP总额_来源": join_sorted(stat_gdp_sources),
                "统计或明确派生GDP总额_年数": len(stat_gdp_years | union_years("derived_gdp_years")),
                "统计或明确派生GDP总额_层级": ";".join(levels_stat_or_der_gdp),
                "统计GDP总额_现价年数": len(price_years["current"]),
                "统计GDP总额_不变价年数": len(price_years["constant"]),
                "统计GDP总额_PPP年数": len(price_years["ppp"]),
                "统计GDP总额_其他价格年数": len(price_years["other"]),
                "派生GDP总额_年数": len(union_years("derived_gdp_years")),
                "混合GDP总额_年数": len(union_years("mixed_gdp_years")),
                "估计或模型GDP总额_年数": len(union_years("estimated_gdp_years")),
                "预测GDP总额_年数": len(union_years("forecast_gdp_years")),
                "当前年2026预测": yn(bool(current_forecast_years)),
                "三产业完整组_统计年数": len(group_stat_years),
                "三产业完整组_派生年数": len(group_der_years),
                "三产业完整组_统计或派生年数": len(group_stat_years | group_der_years),
                "三产业完整组_任一口径年数": len(group_any_years),
                "三产业完整组_层级": ";".join(levels_group_any),
                "三产业完整组_统计或派生层级": ";".join(levels_group_stat_or_der),
                "三产业完整组_来源": join_sorted(group_sources),
                "三产业完整组_首年": conv_any[1], "三产业完整组_末年": conv_any[2],
                "模型或人均_年数": len(percap_years | model_est_amount_years | union_years("estimated_gdp_years")),
                "人均或劳均_年数": len(percap_years),
                "其中_人均GDP_PC年数": len(percap_only_years),
                "其中_劳均GDP_PW年数": len(perworker_years),
                "仅模型或人均_年数": len(only_model_years),
                "模型或人均_层级": ";".join(levels_model_percap),
                "地区级1-3金额可用(统计或明确派生)": yn(bool(levels_subnat_amount)),
                "地区级1-3金额可用层级": ";".join(levels_subnat_amount),
                "地区级1-3金额可用年数": len(subnat_amount_years),
                "支持来源": join_sorted(all_sources),
            })
        return out

    concise_base = make_concise_rows(base_keys)
    concise_obs = make_concise_rows(all_obs)

    detail_base = []
    detail_obs = []
    gy_sources = defaultdict(set)
    for gkey in group_summary:
        gy_sources[(gkey[0], int(gkey[1]), int(gkey[2]))].add(gkey[4])
    for (ent, lvl, yr), m in sorted(metrics.items()):
        meta = entity_meta(ent)
        ll = L[(ent, int(lvl))]
        yr = int(yr)
        gy = group_by_year.get((ent, int(lvl), yr), {"classes": set(), "geo": 0, "geo_gdp": 0})
        classes = gy["classes"]
        has_stat_gdp = bool(m["stat_gdp_sources"])
        has_stat_group = CLASS_STAT in classes
        has_der_group = CLASS_DERIVED in classes
        has_mix_group = CLASS_MIXED in classes
        has_est_group = CLASS_EST in classes
        has_fc_group = CLASS_FORECAST in classes
        has_stat_or_der_gdp = has_stat_gdp or bool(m["derived_gdp_sources"])
        has_stat_or_der_group = has_stat_group or has_der_group
        only_model = yr in ll["only_model_percap_years"]
        if has_stat_gdp and has_stat_group:
            support_type = "统计GDP总额+统计三产业完整组"
        elif has_stat_gdp:
            support_type = "统计GDP总额"
        elif has_stat_group:
            support_type = "统计三产业完整组"
        elif m["stat_amount_sources"]:
            support_type = "统计金额（非GDP总额或非完整三产业组）"
        elif (m["derived_gdp_sources"] or m["mixed_gdp_sources"] or m["estimated_gdp_sources"]
              or m["forecast_gdp_sources"] or m["derived_any_amount"] or m["mixed_any_amount"]
              or m["estimated_any_amount"] or m["forecast_any_amount"] or gy["geo"] > 0):
            parts = []
            if m["derived_gdp_sources"] or m["derived_any_amount"] or has_der_group:
                parts.append("派生")
            if m["mixed_gdp_sources"] or m["mixed_any_amount"] or has_mix_group:
                parts.append("混合")
            if m["estimated_gdp_sources"] or m["estimated_any_amount"] or has_est_group:
                parts.append("估计/模型")
            if m["forecast_gdp_sources"] or m["forecast_any_amount"] or has_fc_group:
                parts.append("预测")
            support_type = "仅" + "+".join(parts) + "金额" if parts else "仅非统计金额"
        elif only_model:
            support_type = "仅模型或人均"
        elif m["nonamount_sources"]:
            support_type = "仅非金额或指数"
        else:
            support_type = "无有效金额"
        fc_any = bool(m["forecast_gdp_sources"] or m["forecast_any_amount"] or has_fc_group)
        pred_nature = ""
        if fc_any:
            pred_nature = f"当前年({CURRENT_YEAR})预测" if yr == CURRENT_YEAR else "非当前年预测(历史年份)"
        row = {
            **meta, "level": int(lvl), "year": yr,
            "有统计GDP总额": yn(has_stat_gdp),
            "统计GDP总额_来源": join_sorted(m["stat_gdp_sources"]),
            "统计GDP总额_价格": join_sorted(m["stat_gdp_prices"]),
            "统计GDP总额_不同地区数": (1 if (lvl == 0 and has_stat_gdp) else len(m["stat_gdp_geo"])),
            "有统计或明确派生GDP总额": yn(has_stat_or_der_gdp),
            "有派生GDP总额": yn(bool(m["derived_gdp_sources"])),
            "有混合GDP总额": yn(bool(m["mixed_gdp_sources"])),
            "有估计或模型GDP总额": yn(bool(m["estimated_gdp_sources"])),
            "有预测GDP总额": yn(bool(m["forecast_gdp_sources"])),
            "预测性质": pred_nature,
            "有统计三产业完整组": yn(has_stat_group),
            "有派生三产业完整组": yn(has_der_group),
            "有统计或明确派生三产业完整组": yn(has_stat_or_der_group),
            "有混合三产业完整组": yn(has_mix_group),
            "有估计或模型三产业完整组": yn(has_est_group),
            "有预测三产业完整组": yn(has_fc_group),
            "三产业完整组_来源": join_sorted(gy_sources.get((ent, int(lvl), yr), set())),
            "三产业完整组_地区组数": gy["geo"],
            "三产业完整组_带GDP总额组数": gy["geo_gdp"],
            "有人均或劳均记录": yn(bool(m["percap_sources"])),
            "人均或劳均_来源": join_sorted(m["percap_sources"]),
            "有模型或估计金额": yn(bool(m["estimated_any_amount"] or m["forecast_any_amount"])),
            "仅模型或人均": yn(only_model),
            "仅非金额或指数": yn(bool(m["nonamount_sources"]) and not (m["amount_sources"] or m["percap_sources"])),
            "支持来源_全部": join_sorted(m["any_sources"]),
            "支撑类型": support_type,
        }
        if ent in base_set:
            detail_base.append(row)
        else:
            detail_obs.append(row)

    group_rows_base = []
    group_rows_obs = []
    for gkey, (ng, ngdp) in sorted(group_summary.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2], kv[0][3], kv[0][4], kv[0][5], kv[0][6], kv[0][7], kv[0][8])):
        ent, lvl, yr, sdir, src, pn, un, basis, gcls = gkey
        meta = entity_meta(ent)
        row = {
            **meta, "level": lvl, "year": yr, "source_dir": sdir, "source": src,
            "price": pn, "unit": un, "sector_basis": basis, "组状态": gcls,
            "完整地区组数": ng, "其中带GDP总额的组数": ngdp,
            "当前年预测": yn((gcls == CLASS_FORECAST) and (yr == CURRENT_YEAR)),
            "说明": "同源/同地区/同年/同价格/同单位/同产业口径A/I/S齐全；组状态按最弱链路归类",
        }
        if ent in base_set:
            group_rows_base.append(row)
        else:
            group_rows_obs.append(row)

    status_rows = []
    for (sdir, src, st, scls, vk, c90), cnt in sorted(status_counter.items()):
        if vk == "amount":
            vlabel = "金额"; counted = (scls == CLASS_STAT)
            slot = "统计实际金额" if scls == CLASS_STAT else scls
            note = CLASS_DESC.get(scls, "")
        elif vk == "per_capita":
            vlabel = "人均(GDP_PC等)"; counted = False; slot = "人均单列"
            note = "人均值非总额；不参与GDP总额统计"
        elif vk == "per_worker":
            vlabel = "劳均(每就业者,GDP_PW等)"; counted = False; slot = "劳均单列"
            note = "劳均（每就业者）非总额，不称作人均；不参与GDP总额统计"
        elif vk == "index_or_rate":
            vlabel = "指数/比率"; counted = False; slot = "非金额/指数单列"
            note = "指数/比率非金额；不参与金额统计"
        else:
            vlabel = "其他非金额"; counted = False; slot = "非金额单列"
            note = "非金额（如人口等）；不参与金额统计"
        status_rows.append({
            "source_dir": sdir, "source": src, "status": st, "状态分类": scls,
            "值类别": vlabel, "是否计入统计实际金额": yn(counted),
            "计入或单列": slot, "说明": note, "release_status_class": c90, "记录数": cnt,
        })

    special_rows = [
        ("05_status=DERIVED_总行数", special.get("05_DERIVED_total", 0), "派生/继承口径", "OECD I/S派生组；按status_inherited细分"),
        ("05_status=DERIVED且status_inherited=E", special.get("05_DERIVED_status_inherited_E", 0), "估计/模型(非直接统计)", "继承估计(Estimated)，不计入统计实际/可追溯派生"),
        ("05_status=DERIVED且status_inherited=D", special.get("05_DERIVED_status_inherited_D", 0), "其他/排除", "继承definition differs"),
        ("05_status=DERIVED且status_inherited=A/P/B", special.get("05_DERIVED_status_inherited_A_P_B", 0), "派生", "继承正常/初步/断点状态，归可追溯派生"),
        ("10_flag_estimate=true", special.get("10_flag_estimate_true", 0), "估计/模型(非直接统计)", "来源 flag_estimate=true 的估计值不作为直接统计覆盖"),
        ("10_flag_preliminary=true", special.get("10_flag_preliminary_true", 0), "统计实际(初步)", "仅标记，不改变统计实际归类"),
        ("10_flag_provisional=true", special.get("10_flag_provisional_true", 0), "统计实际(初步)", "仅标记，不改变统计实际归类"),
        ("10_拉美细行业未构造标准A/I/S组", 0, "未计完整三行业", "来源仅有细行业/聚合标签、sector_bucket 仅为元数据时，不构造标准 A/I/S 完整组"),
        ("10_另受限views附表未并入93", 0, "未纳入", "来源另有受限 views/附表时不并入覆盖计算；仅使用 release long 主表"),
        ("02_compiled_inferred_scale_correction", special.get("02_inferred_scale_correction", 0), "估计/模型(非直接统计)", "推定倍率修正值；不属直接统计覆盖"),
        ("02_DOSE_derived_sector_amount", special.get("02_DOSE_derived_rows", 0), "派生", "DOSE GVA sector derived;不当作直接报告"),
        ("02_GSM_filled", special.get("02_GSM_filled_rows", 0), "估计/模型", "GSM模型填充人均值"),
        ("02_direct_report_ok=false_总行数", special.get("02_direct_report_ok_false_total", 0), "非直接统计", "含推定倍率20+异常残差/派生行；均不进入统计实际或可追溯派生"),
        ("02_direct_report_ok=false且status=compiled_GDP", special.get("02_direct_report_ok_false_compiled_gdp", 0), "其他/排除", "异常残差标记的compiled GDP行，不当作统计实际"),
        ("02_direct_report_ok=false且derived_sector_amount_GVA", special.get("02_direct_report_ok_false_derived_gva", 0), "其他/排除", "异常残差标记的派生GVA，不进入可追溯派生"),
        ("03_kummu_all", special.get("03_kummu_all_rows", 0), "人均/模型", "降尺度来源全部为人均时仅按模型/人均口径"),
        ("03_kummu_downscaled_estimate", special.get("03_kummu_downscaled_rows", 0), "估计/模型(人均)", "降尺度人均值"),
        ("07_wiki_compiled", special.get("07_wiki_compiled_rows", 0), "其他/排除", "低可靠第三方数据，不冒充统计额"),
        ("07_county_agg_partial", special.get("07_county_agg_partial_rows", 0), "其他/排除", "不完整下级加总，不冒充统计额也不进入可追溯派生"),
        ("07_county_agg_full", special.get("07_county_agg_full_rows", 0), "派生", "完整下级加总，明确定义派生"),
        ("07_mixed_county_targets_chain", special.get("07_mixed_county_targets_chain_rows", 0), "混合", "混合上游链，单列"),
        ("07_predicted_growth", special.get("07_predicted_growth_rows", 0), "预测", "下级外推预测，不当作实际"),
        ("07_city_yearbook", special.get("07_city_yearbook_rows", 0), "统计实际", "地方统计年鉴观测"),
        ("07_regional_yearbook", special.get("07_regional_yearbook_rows", 0), "统计实际", "区域经济统计年鉴官方"),
        ("07_official_yearbook", special.get("07_official_yearbook_rows", 0), "统计实际", "全国/省级官方年鉴"),
        ("有效GDP总额仅计正GDP=TOTAL", special.get("gdp_total_nonpositive_rows", 0), "非正GDP总额已排除", "GDP TOTAL<=0不计入统计/派生/预计/预测GDP总额；其中=0行{}，<0行{}".format(
            special.get("gdp_total_zero_rows", 0), special.get("gdp_total_negative_rows", 0))),
        ("完整三行业全零组已剔除", zero_diag.get("all_zero_groups", 0), "完整三行业口径", "A/I/S全为0的组剔除；仅个别行业为0或含负值的有效组保留"),
        ("完整三行业个别零值组保留", zero_diag.get("partial_zero_groups_kept", 0), "完整三行业口径", "仅个别A/I/S为0，仍保留为有效三项组"),
        ("完整三行业含负值组保留", zero_diag.get("negative_groups_kept", 0), "完整三行业口径", "负值保留，不作截断"),
        ("04_GDP_PC_REL_EU27指数行", special.get("eurostat_rel_index_rows", 0), "指数/比率(非人均货币量)", "04 GDP_PC_REL_EU27(pct_EU27_avg)按指数排除，不计为货币人均量"),
        ("2026_总行数(0-3非聚合)", special.get("year2026_rows", 0), "年份核查", "2026当前年"),
        ("2026_严格统计GDP总额行数", special.get("year2026_stat_gdp_total_rows", 0), "应为0", "确保未把2026预测当报告"),
        ("2026_预测行数", special.get("year2026_forecast_rows", 0), "预测", "2026年预测单独处理"),
        ("无实体键行数(0-3非聚合前)", rows_no_entity, "排除", "上游未匹配实体键，未混入基础分母"),
    ]

    base_flags = {}
    for lvl in BASE_LEVELS:
        for ek in base_keys:
            ll = L.get((ek, lvl))
            for yr in YEARS:
                m = metrics.get((ek, lvl, yr))
                gy = group_by_year.get((ek, lvl, yr))
                has_any = bool(m and m["any_sources"])
                stat_gdp = bool(m and m["stat_gdp_sources"])
                derived_gdp = bool(m and m["derived_gdp_sources"])
                mixed_gdp = bool(m and m["mixed_gdp_sources"])
                group_stat = bool(gy and CLASS_STAT in gy["classes"])
                group_der = bool(gy and CLASS_DERIVED in gy["classes"])
                group_mixed = bool(gy and CLASS_MIXED in gy["classes"])
                group_stat_der = group_stat or group_der
                gdp_nonmodel = stat_gdp or derived_gdp or mixed_gdp
                group_nonmodel = group_stat or group_der or group_mixed
                gva_total_stat = bool(m and m["gva_total_stat_sources"])
                gva_total_support = bool(m and m["gva_total_support_sources"])
                industry_support = bool(m and m["industry_support_sources"])
                support_nonmodel = gva_total_support or industry_support
                model_percap = bool(ll and (
                    yr in ll["percap_years"] or yr in ll["estimated_any_years"]
                    or yr in ll["forecast_any_years"]
                ))
                only_model = ((not gdp_nonmodel) and (not group_nonmodel)
                              and (not support_nonmodel) and model_percap)
                no_record = not has_any
                stat_gdp_only_other = stat_gdp and not group_stat_der
                base_flags[(ek, lvl, yr)] = {
                    "any": has_any, "stat_gdp": stat_gdp,
                    "group_stat": group_stat, "group_stat_der": group_stat_der,
                    "only_model": only_model, "no_record": no_record,
                    "stat_gdp_only_other": stat_gdp_only_other,
                    "derived_gdp": derived_gdp, "mixed_gdp": mixed_gdp,
                    "est_gdp": bool(m and m["estimated_gdp_sources"]),
                    "forecast_gdp": bool(m and m["forecast_gdp_sources"]),
                    "group_der": group_der, "group_mixed": group_mixed,
                    "group_nonmodel": group_nonmodel, "gdp_nonmodel": gdp_nonmodel,
                    "model_percap": model_percap,
                    "gva_total_stat": gva_total_stat,
                    "gva_total_support": gva_total_support,
                    "industry_support": industry_support,
                    "support_nonmodel": support_nonmodel,
                    "gva_total_sources": join_sorted(m["gva_total_support_sources"]) if m else "",
                    "gva_total_stat_sources": join_sorted(m["gva_total_stat_sources"]) if m else "",
                    "industry_support_sources": join_sorted(m["industry_support_sources"]) if m else "",
                }

    overview_rows = []
    level_defs = [
        ("0-国家", [0]), ("1-一级", [1]), ("2-二级", [2]),
        ("3-三级", [3]), ("任一地区级(1-3)", [1, 2, 3]),
    ]
    slices = [("总计", None)] + [(str(y), y) for y in REP_YEARS]
    for label, lvls in level_defs:
        for slice_label, year_slice in slices:
            years_list = YEARS if year_slice is None else [year_slice]
            denom_units = len(base_keys) * len(years_list)
            cnt = Counter()
            for ek in base_keys:
                for yr in years_list:
                    flags = [base_flags[(ek, l, yr)] for l in lvls]
                    # Merge positive-existence flags across levels FIRST, then derive categories.
                    any_v = any(f["any"] for f in flags)
                    stat_gdp_v = any(f["stat_gdp"] for f in flags)
                    g_stat = any(f["group_stat"] for f in flags)
                    g_sd = any(f["group_stat_der"] for f in flags)
                    gdp_nonmodel_v = any(f["gdp_nonmodel"] for f in flags)
                    group_nonmodel_v = any(f["group_nonmodel"] for f in flags)
                    support_nonmodel_v = any(f["support_nonmodel"] for f in flags)
                    model_percap_v = any(f["model_percap"] for f in flags)
                    only_model_v = ((not gdp_nonmodel_v) and (not group_nonmodel_v)
                                    and (not support_nonmodel_v) and model_percap_v)
                    no_rec = not any_v
                    stat_only_v = stat_gdp_v and not g_sd
                    if only_model_v and (stat_gdp_v or g_stat or g_sd):
                        raise AssertionError(f"cross-level overlap only_model with stat/complete: {ek} {yr} {lvls}")
                    if only_model_v and support_nonmodel_v:
                        raise AssertionError(f"cross-level overlap only_model with GVA/industry support: {ek} {yr} {lvls}")
                    if stat_only_v and g_sd:
                        raise AssertionError(f"cross-level overlap statGDP_only_other with complete group: {ek} {yr} {lvls}")
                    cnt["any"] += int(any_v)
                    cnt["stat_gdp"] += int(stat_gdp_v)
                    cnt["group_stat"] += int(g_stat)
                    cnt["group_stat_der"] += int(g_sd)
                    cnt["only_model"] += int(only_model_v)
                    cnt["no_record"] += int(no_rec)
                    cnt["stat_gdp_only_other"] += int(stat_only_v)
            overview_rows.append({
                "层级": label, "年份口径": slice_label,
                "基础分母(实体数)": len(base_keys), "统计单元分母": denom_units,
                "有任意值": cnt["any"],
                "严格统计或汇编GDP总额": cnt["stat_gdp"],
                "完整三行业_统计": cnt["group_stat"],
                "完整三行业_含可追溯派生": cnt["group_stat_der"],
                "仅模型或人均": cnt["only_model"],
                "无记录": cnt["no_record"],
                "统计GDP+仅其他核算": cnt["stat_gdp_only_other"],
            })

    # validate concise entity-level only-model years against merged base_flags
    for ek in base_keys:
        for yr in YEARS:
            f_all = [base_flags[(ek, l, yr)] for l in BASE_LEVELS]
            ent_only_expected = (
                not any(f["gdp_nonmodel"] for f in f_all)
                and not any(f["group_nonmodel"] for f in f_all)
                and not any(f["support_nonmodel"] for f in f_all)
                and any(f["model_percap"] for f in f_all)
            )
            if ent_only_expected != (yr in entity_only_model_years.get(ek, set())):
                raise AssertionError(f"concise only-model mismatch: {ek} {yr}")

    matrix_rows = []
    for ek in base_keys:
        meta = entity_meta(ek)
        for yr in YEARS:
            for lvl in BASE_LEVELS:
                f = base_flags[(ek, lvl, yr)]
                if f["only_model"] and (f["stat_gdp"] or f["group_stat"] or f["group_stat_der"]):
                    raise AssertionError(f"matrix overlap only_model: {ek} {yr} lvl{lvl}")
                if f["only_model"] and (f["gva_total_support"] or f["industry_support"]):
                    raise AssertionError(f"matrix overlap only_model with GVA/industry support: {ek} {yr} lvl{lvl}")
                if f["stat_gdp_only_other"] and f["group_stat_der"]:
                    raise AssertionError(f"matrix overlap statGDP_only_other: {ek} {yr} lvl{lvl}")
                if f["no_record"]:
                    miss = "无记录(0-3级)"
                elif f["stat_gdp"] and f["group_stat"]:
                    miss = "有统计GDP+统计完整三行业"
                elif f["stat_gdp"] and f["group_stat_der"]:
                    miss = "有统计GDP+含派生完整三行业"
                elif f["stat_gdp"]:
                    miss = "有统计GDP但无完整三行业"
                elif f["group_stat"]:
                    miss = "仅统计完整三行业"
                elif f["group_stat_der"]:
                    miss = "仅派生完整三行业"
                elif f["gva_total_stat"]:
                    miss = "有统计GVA总额但无GDP/完整三行业"
                elif f["gva_total_support"]:
                    miss = "有明确派生或混合GVA总额但无GDP/完整三行业"
                elif f["industry_support"]:
                    miss = "有行业金额支撑但无GDP/完整三行业"
                elif f["only_model"]:
                    miss = "仅模型或人均"
                elif f["any"]:
                    miss = "有其他金额/非金额"
                else:
                    miss = "无记录(0-3级)"
                matrix_rows.append({
                    "entity_key": ek, "iso3": meta["iso3"], "name_en": meta["name_en"],
                    "year": yr, "level": lvl,
                    "有任意值": yn(f["any"]),
                    "严格统计或汇编GDP总额": yn(f["stat_gdp"]),
                    "完整三行业_统计": yn(f["group_stat"]),
                    "完整三行业_含可追溯派生": yn(f["group_stat_der"]),
                    "仅模型或人均": yn(f["only_model"]),
                    "无记录": yn(f["no_record"]),
                    "统计GDP+仅其他核算": yn(f["stat_gdp_only_other"]),
                    "有派生GDP总额": yn(f["derived_gdp"]),
                    "有混合GDP总额": yn(f["mixed_gdp"]),
                    "有估计或模型GDP总额": yn(f["est_gdp"]),
                    "有预测GDP总额": yn(f["forecast_gdp"]),
                    "缺失/覆盖状态": miss,
                    "有统计GVA总额": yn(f["gva_total_stat"]),
                    "有统计或明确派生/混合GVA总额": yn(f["gva_total_support"]),
                    "有统计或明确派生/混合行业金额": yn(f["industry_support"]),
                    "GVA总额支撑来源": f["gva_total_sources"],
                    "行业金额支撑来源": f["industry_support_sources"],
                })

    out_dir.mkdir(parents=True, exist_ok=True)

    f_overview = ["层级", "年份口径", "基础分母(实体数)", "统计单元分母",
                  "有任意值", "严格统计或汇编GDP总额", "完整三行业_统计",
                  "完整三行业_含可追溯派生", "仅模型或人均", "无记录", "统计GDP+仅其他核算"]
    write_csv(out_dir / "00_精简总览.csv", f_overview, overview_rows)

    f01 = [
        "entity_key", "iso3", "wb_code", "name_en", "是否基础目录", "level",
        "有任意0-3级记录", "有记录年数", "首记录年", "末记录年", "最新统计实际年", "最新有记录年",
        "统计实际金额_年数", "统计或明确派生金额_年数",
        "统计GDP总额_年数", "统计GDP总额_首年", "统计GDP总额_末年", "统计GDP总额_来源",
        "统计+明确派生GDP总额_年数",
        "统计GDP总额_现价年数", "统计GDP总额_不变价年数", "统计GDP总额_PPP年数", "统计GDP总额_其他价格年数",
        "统计GDP总额_不同地区数_累计并集", "统计GDP总额_单年最多地区数",
        "派生GDP总额_年数", "混合GDP总额_年数", "估计或模型GDP总额_年数", "预测GDP总额_年数",
        "当前年2026预测_年数",
        "三产业完整组_统计年数", "三产业完整组_派生年数", "三产业完整组_统计或派生年数",
        "三产业完整组_混合年数", "三产业完整组_估计或模型年数", "三产业完整组_预测年数",
        "三产业完整组_任一口径年数", "三产业完整组_首年", "三产业完整组_末年", "三产业完整组_来源",
        "三产业完整组_地区组数_累计", "三产业完整组_其中带GDP总额组数_累计",
        "人均或劳均记录_年数", "其中_人均GDP_PC年数", "其中_劳均GDP_PW年数", "人均或劳均_来源", "模型或估计金额_年数", "模型人均_年数",
        "仅模型或人均_年数", "仅非金额或指数_年数",
        "支持来源_全部", "仅-1层级有记录", "备注",
    ]
    write_csv(out_dir / "01_经济体层级汇总_1992_2026.csv", f01, level_rows_base)
    write_csv(out_dir / "01B_OBS实体层级汇总.csv", f01, level_rows_obs)

    f02 = [
        "entity_key", "iso3", "wb_code", "name_en", "是否基础目录",
        "有无0-3级记录", "仅-1层级有记录", "支撑层级",
        "有记录年数", "首记录年", "末记录年", "最新有记录年", "最新统计实际年",
        "有统计GDP总额", "统计GDP总额_年数", "统计GDP总额_首年", "统计GDP总额_末年",
        "统计GDP总额_层级", "统计GDP总额_来源",
        "统计或明确派生GDP总额_年数", "统计或明确派生GDP总额_层级",
        "统计GDP总额_现价年数", "统计GDP总额_不变价年数", "统计GDP总额_PPP年数", "统计GDP总额_其他价格年数",
        "派生GDP总额_年数", "混合GDP总额_年数", "估计或模型GDP总额_年数", "预测GDP总额_年数",
        "当前年2026预测",
        "三产业完整组_统计年数", "三产业完整组_派生年数", "三产业完整组_统计或派生年数",
        "三产业完整组_任一口径年数", "三产业完整组_层级", "三产业完整组_统计或派生层级",
        "三产业完整组_来源", "三产业完整组_首年", "三产业完整组_末年",
        "模型或人均_年数", "人均或劳均_年数", "其中_人均GDP_PC年数", "其中_劳均GDP_PW年数", "仅模型或人均_年数", "模型或人均_层级",
        "地区级1-3金额可用(统计或明确派生)", "地区级1-3金额可用层级", "地区级1-3金额可用年数",
        "支持来源",
    ]
    write_csv(out_dir / "02_每实体简明表.csv", f02, concise_base)
    write_csv(out_dir / "02B_OBS实体简明表.csv", f02, concise_obs)

    f03 = [
        "entity_key", "iso3", "name_en", "是否基础目录", "level", "year",
        "有统计GDP总额", "统计GDP总额_来源", "统计GDP总额_价格", "统计GDP总额_不同地区数",
        "有统计或明确派生GDP总额", "有派生GDP总额", "有混合GDP总额", "有估计或模型GDP总额",
        "有预测GDP总额", "预测性质",
        "有统计三产业完整组", "有派生三产业完整组", "有统计或明确派生三产业完整组",
        "有混合三产业完整组", "有估计或模型三产业完整组", "有预测三产业完整组",
        "三产业完整组_来源", "三产业完整组_地区组数", "三产业完整组_带GDP总额组数",
        "有人均或劳均记录", "人均或劳均_来源", "有模型或估计金额",
        "仅模型或人均", "仅非金额或指数", "支持来源_全部", "支撑类型",
    ]
    write_csv(out_dir / "03_经济体年度层级支撑明细.csv", f03, detail_base)
    write_csv(out_dir / "03B_OBS实体年度层级支撑明细.csv", f03, detail_obs)

    f04 = [
        "entity_key", "iso3", "name_en", "是否基础目录", "level", "year",
        "source_dir", "source", "price", "unit", "sector_basis", "组状态",
        "完整地区组数", "其中带GDP总额的组数", "当前年预测", "说明",
    ]
    write_csv(out_dir / "04_三产业完整组汇总.csv", f04, group_rows_base)
    write_csv(out_dir / "04B_OBS_三产业完整组汇总.csv", f04, group_rows_obs)

    f05 = ["source_dir", "source", "status", "状态分类", "值类别",
           "是否计入统计实际金额", "计入或单列", "说明", "release_status_class", "记录数"]
    write_csv(out_dir / "05_状态白名单分类.csv", f05, status_rows)

    f06 = [
        "source_dir", "partition_key", "source_file", "总行数", "年份越界", "无效数值",
        "非0-3级(含-1)", "无实体键", "聚合/域外/无数据", "进入0-3统计行数",
        "其中_统计实际金额", "其中_明确派生金额", "其中_混合金额",
        "其中_估计模型金额", "其中_预测金额", "其中_其他排除金额",
        "其中_人均劳均", "其中_指数比率", "其中_其他非金额", "处理状态",
    ]
    write_csv(out_dir / "06_排除记录汇总.csv", f06, file_excl_rows)

    f07 = ["source_dir", "partition_key", "source_file", "license_status", "总行数",
           "年份最小", "年份最大", "分区文件数", "release索引行数", "source_file_sha256", "说明"]
    write_csv(out_dir / "07_输入文件清单.csv", f07, file_info_rows)

    f08 = ["entity_key", "iso3", "name_en", "year", "level",
           "有任意值", "严格统计或汇编GDP总额", "完整三行业_统计",
           "完整三行业_含可追溯派生", "仅模型或人均", "无记录",
           "统计GDP+仅其他核算", "有派生GDP总额", "有混合GDP总额",
           "有估计或模型GDP总额", "有预测GDP总额", "缺失/覆盖状态",
           "有统计GVA总额", "有统计或明确派生/混合GVA总额",
           "有统计或明确派生/混合行业金额", "GVA总额支撑来源", "行业金额支撑来源"]
    write_csv(out_dir / "08_基础223实体_年度层级缺报矩阵.csv", f08, matrix_rows)

    diag = [
        ("release_path", str(rdir)),
        ("release_manifest_build_id", manifest90.get("build_id", "")),
        ("release_built_at_utc", manifest90.get("built_at_utc", "")),
        ("release_long_rows_manifest", manifest90.get("counts", {}).get("long_rows", "")),
        ("release_partitions_found", len(partitions)),
        ("release_part_files_found", sum(len(p["parts"]) for p in partitions)),
        ("input_rows_read", total_rows_all),
        ("base_entities", len(base_keys)),
        ("obs_entities", len(all_obs)),
        ("rows_no_entity_key", rows_no_entity),
        ("rows_base_entity_0_3", special.get("rows_base_entity", 0)),
        ("rows_obs_entity_0_3", special.get("rows_obs_entity", 0)),
        ("rows_2026_total", special.get("year2026_rows", 0)),
        ("rows_2026_strict_stat_gdp_total", special.get("year2026_stat_gdp_total_rows", 0)),
        ("rows_2026_forecast", special.get("year2026_forecast_rows", 0)),
        ("overview_rows", len(overview_rows)),
        ("missing_matrix_rows", len(matrix_rows)),
        ("missing_matrix_expected", len(base_keys) * len(YEARS) * len(BASE_LEVELS)),
        ("detail_base_rows", len(detail_base)),
        ("detail_obs_rows", len(detail_obs)),
        ("group_base_rows", len(group_rows_base)),
        ("group_obs_rows", len(group_rows_obs)),
    ]
    write_csv(out_dir / "09_release对齐诊断.csv", ["指标", "值"], [{"指标": k, "值": v} for k, v in diag])

    lvl_rows = []
    for (sdir, lvl, mapped), cnt in sorted(level_diag.items()):
        lvl_rows.append({"source_dir": sdir, "最终level": lvl,
                         "level_mapped": "是" if mapped else "否", "记录数(0-3非聚合)": cnt})
    write_csv(out_dir / "10_release层级映射汇总.csv",
              ["source_dir", "最终level", "level_mapped", "记录数(0-3非聚合)"], lvl_rows)

    cross_rows = []
    for (sdir, src, st, scls, vk, c90), cnt in sorted(status_counter.items()):
        cross_rows.append({"source_dir": sdir, "source": src, "status": st,
                           "我方状态分类": scls, "值类别": vk,
                           "release_status_class": c90, "记录数": cnt})
    write_csv(out_dir / "11_release_status_class交叉表.csv",
              ["source_dir", "source", "status", "我方状态分类", "值类别", "release_status_class", "记录数"], cross_rows)

    write_csv(out_dir / "12_release特殊状态核查.csv",
              ["核查项", "记录数", "我方口径", "说明"],
              [{"核查项": a, "记录数": b, "我方口径": c, "说明": d} for a, b, c, d in special_rows])

    example_rows = list(zero_diag.get("all_zero_examples", []))
    for (sdir_x, src_x, ent_x, geo_x, yr_x, lvl_x, pr_x, un_x), cat in sorted(gdp_nonpos_examples.items())[:120]:
        example_rows.append({
            "检查项": "非正GDP总额已排除(" + cat + ")",
            "source_dir": sdir_x, "source": src_x, "entity_key": ent_x,
            "geo_id": geo_x, "year": yr_x, "level": lvl_x,
            "price": pr_x, "unit": un_x, "sector_basis": "",
            "说明": "GDP TOTAL<=0，不计入有效GDP总额统计",
        })
    write_csv(out_dir / "13_零值负值核查示例.csv",
              ["检查项", "source_dir", "source", "entity_key", "geo_id", "year",
               "level", "price", "unit", "sector_basis", "说明"], example_rows)

    notes = [
        ("输入来源", "直接读取 release long 分区（long/by_source）与 index/file_index.csv；采用 release 最终 level 和 entity_key；不重新从原始 clean 表映射实体"),
        ("输出范围", "覆盖表只输出计数/标志，不导出任何金额值；受限来源仅计入内部覆盖统计"),
        ("时间范围", f"{YEAR_MIN}-{YEAR_MAX}；当前年{CURRENT_YEAR}；代表年{REP_YEARS}；总计为实体-年合计（基础实体数×35）"),
        ("层级规则", "只统计 release final level=0/1/2/3；level=-1 统计区/未定层级全部排除；层级映射由上游 release 提供，本层不再改级"),
        ("基础分母", "以 --catalog 提供的基础实体目录为分母；目录外/OBS 实体（entity_key 以 OBS: 开头或不在目录）另列在 01B/02B/03B/04B，不混入基础分母与精简总览"),
        ("精简总览口径", "按层级 0/1/2/3 与任一地区级分行；年份口径=总计+代表年；单年分母=基础实体数，总计分母=基础实体数×35；单层行按该层直接判定"),
        ("输入数量区分", "release long 的逻辑输入分区数（每张源表一个分区目录）与实际 Parquet 分片文件数分别列示于 00_总览统计.csv；07_输入文件清单按逻辑输入分区列示"),
        ("跨级合并口径(任一地区级1-3)", "同一实体年先合并 1/2/3 级正向存在标志再派生分类：仅模型或人均=所有地区级均无统计/派生/混合 GDP 总额、无统计/派生/混合完整三项、无正的统计/派生/混合 GVA 总额、无实质统计/可追溯派生/混合行业金额，但有模型/估计/预测或人均/劳均记录；统计GDP+仅其他核算=任级有统计 GDP 总额且所有地区级均无统计或派生完整三项；无记录=所有层级均无 0-3 记录；禁止逐层 OR 标志；全表断言这些类别无交集"),
        ("统计/汇编", "状态白名单内的统计/汇编状态计入严格统计或汇编 GDP 总额；不承诺逐行官方实测；不因来源目录名或上游粗分类升级模型值"),
        ("严格统计与明确派生", "严格统计（统计实际）与明确派生分列可区分；派生仅用于来源明确 derived/is_derived/分量求和/完整县级加总等；另提供“含可追溯派生”=统计+派生；派生 GVA sector amount 不当作直接报告"),
        ("混合/估计/预测", "来源自身声明为混合链条、估计/模型/插值/代理/回推、状态继承估计、来源 estimate 标志等归估计/模型；projection/forecast/predicted_growth 等归预测；严格与统计实际和当前年预测分开"),
        ("特殊排除/支持集", "低可靠第三方、不完整县级加总等不冒充统计额，归其他/排除；继承估计的派生行归估计；推定倍率/估计标志归估计；纯人均降尺度来源按人均/模型口径；历史前身/OBS 另列"),
        ("三产业完整组", "同 source+entity+level+geo_id+year+price+unit+sector_basis 的 A/I/S 金额齐全，且尊重 is_canonical_sector/sector_triplet_complete（仅当该列在对应来源有非空值时生效；上游统一 schema 空列不判 False）；特定区域账户来源仅在明确匹配当前 EUR 口径下识别同套三行业并保留混合/回推/预测属性；仅有细行业/元数据 bucket 的来源不构造标准 A/I/S 完整组；不跨来源拼接；完整三行业金额与 GDP 总额不保证可加；组状态按最弱链路归类；另列同键同价格同单位是否有 GDP 总额"),
        ("仅模型或人均", "严格口径：该实体-年-层级没有任何统计实际/派生/混合 GDP 总额、没有统计/派生/混合完整三产业组、没有正的统计/派生/混合 GVA 总额、也没有实质统计/可追溯派生/混合行业金额（含原始细分；全零等无支撑例外保留），但有估计/模型/预测或人均/劳均记录；精简总览、缺报矩阵按层级（任一地区级先合并 1-3 级正向支撑）统计；简明表按实体-年跨层级汇总；08 矩阵在原字段后追加有统计 GVA 总额、有统计或明确派生/混合 GVA 总额、有统计或明确派生/混合行业金额及支撑来源"),
        ("人均/劳均区分", "GDP_PC/GVA_PC 等人均与 GDP_PW 等每就业者劳均分开；二者均非总额、不参与统计金额；相对指数（如 pct 或 rel 指标）按指数/比率排除，不计为货币人均量"),
        ("直接报告标志", "direct_report_ok=false 的金额不归类为统计实际；推定倍率归估计，其余异常残差/派生行归其他/排除，不进入可追溯派生"),
        ("统计GDP+仅其他核算", "定义：该实体-年-层级有严格统计 GDP 总额，但无统计或可追溯派生完整三行业金额；仅表示存在其他口径核算/其他记录，不表示三行业完整或可加"),
        ("当前年预测", "当前年预测单独标记为“当前年(预测)”，不计入统计实际；诊断表核查当前年严格统计 GDP 总额行数应为 0"),
        ("正GDP与全零三行业", "有效 GDP 总额仅计严格正值的 GDP TOTAL（GDP<=0 的行不进入统计/派生/估计/预测 GDP 总额，仅保留在任意记录/排除诊断）；完整三产业组若 A/I/S 三项全为 0 则剔除，仅个别行业为 0 或含负值的有效三项组保留；原文件不修改"),
        ("GDP与GVA支撑区分", "缺报矩阵区分无 GDP 总额/无完整三行业但有统计 GVA 总额或有统计/派生/混合细行业金额的实体年；这些不标记为仅模型或人均，且 GVA 总额不计作 GDP 总额、细行业不计作完整三行业，无重复计数"),
        ("全覆盖警示", "一条金额只代表该来源在该地区/层级/年份/价格/单位有记录；不跨来源相加或平均，不代表全年全区全覆盖；不同历史统计口径不合并成国家数"),
        ("未并入附表", "若某来源另有未纳入 release long 的受限 views/附表，不并入本覆盖计算；本流程只使用 release long 主表"),
        ("快照", f"release build_id={manifest90.get('build_id','')}; built_at={manifest90.get('built_at_utc','')}; 输入分区 sha256 见 07_输入文件清单.csv"),
    ]
    write_csv(out_dir / "00_口径说明.csv", ["项目", "说明"], [{"项目": a, "说明": b} for a, b in notes])

    base_any = sum(1 for r in concise_base if r["有无0-3级记录"] == "是")
    obs_any = sum(1 for r in concise_obs if r["有无0-3级记录"] == "是")
    overview_stats = [
        ("release_build_id", manifest90.get("build_id", "")),
        ("release_built_at_utc", manifest90.get("built_at_utc", "")),
        ("逻辑输入分区数(release long；每张源表一个分区)", len(partitions)),
        ("release_long_parquet分区文件数(实际分片文件数)", total_part_files),
        ("输入行数(release long读取)", total_rows_all),
        ("基础实体数", len(base_keys)),
        ("基础实体中有0-3级记录", base_any),
        ("额外OBS实体数", len(all_obs)),
        ("额外OBS实体中有0-3级记录", obs_any),
        ("基础实体有统计GDP总额", sum(1 for r in concise_base if r["有统计GDP总额"] == "是")),
        ("基础实体有统计三产业完整组", sum(1 for r in concise_base if int(r["三产业完整组_统计年数"]) > 0)),
        ("基础实体有统计或明确派生三产业完整组", sum(1 for r in concise_base if int(r["三产业完整组_统计或派生年数"]) > 0)),
        ("基础实体有地区级1-3金额可用(统计或明确派生)", sum(1 for r in concise_base if r["地区级1-3金额可用(统计或明确派生)"] == "是")),
        ("基础实体仅-1层级有记录", sum(1 for r in concise_base if r["仅-1层级有记录"] == "是")),
        ("缺报矩阵行数", len(matrix_rows)),
        ("缺报矩阵期望行数", len(base_keys) * len(YEARS) * len(BASE_LEVELS)),
        ("精简总览行数", len(overview_rows)),
        ("基础明细行数(03)", len(detail_base)),
        ("OBS明细行数(03B)", len(detail_obs)),
        ("基础完整组汇总行数(04)", len(group_rows_base)),
        ("OBS完整组汇总行数(04B)", len(group_rows_obs)),
        ("2026严格统计GDP总额行数", special.get("year2026_stat_gdp_total_rows", 0)),
    ]
    write_csv(out_dir / "00_总览统计.csv", ["指标", "数值"], [{"指标": k, "数值": v} for k, v in overview_stats])

    summary_json = {
        "build_started": str(t0), "build_finished": str(pd.Timestamp.now()),
        "root": str(root), "release_dir": str(rdir),
        "release_build_id": manifest90.get("build_id", ""),
        "release_built_at_utc": manifest90.get("built_at_utc", ""),
        "out_dir": str(out_dir), "batch_size": batch_size,
        "overview": {k: v for k, v in overview_stats},
    }
    (out_dir / "00_运行统计.json").write_text(json.dumps(summary_json, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary_json


def main() -> None:
    safe_stdout()
    default_out = Path.cwd() / "integration_coverage"
    default_root = resolve_panel_root(None)
    ap = argparse.ArgumentParser(description="Build integration coverage tables from release long partitions")
    ap.add_argument("--root", default=str(default_root), help="Panel root containing source directories")
    ap.add_argument("--out-dir", default=str(default_out), help="Coverage output directory")
    ap.add_argument("--release-dir", default=None, help="Release output directory (default <root>/release or env)")
    ap.add_argument("--catalog", default=None, help="Entity catalog CSV (required unless found by path resolver)")
    ap.add_argument("--batch-size", type=int, default=150000)
    args = ap.parse_args()
    rdir = Path(args.release_dir) if args.release_dir else None
    cat = Path(args.catalog) if args.catalog else None
    res = build_outputs(Path(args.root), Path(args.out_dir), args.batch_size, rdir, cat)
    print("[done]", json.dumps(res["overview"], ensure_ascii=False))


if __name__ == "__main__":
    main()
