# -*- coding: utf-8 -*-
"""Build standardized Eurostat regional GDP/GVA long tables and full audit tables.

Input: raw JSON-stat snapshots downloaded by download_eurostat.py.
Output:
  clean/eurostat_gdp_long.parquet        all GDP units, sector TOTAL, finite values
  clean/eurostat_gva_long.parquet        all GVA units, native NACE + derived A/I/S
  clean/eurostat_gdp_gva_long.parquet    preferred-measure canonical panel
  clean/eurostat_confidential_long.parquet status-only confidential cells (value null)
  audit/<dataset>_full.parquet           every source cell represented in the API payload
  metadata/*.json|csv                    manifests, coverage, build summary

Run in isolated mode:
    python -I build_clean.py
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

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

REPO = Path(__file__).resolve().parents[2]

def configure_base(base):
    global RAW, CLEAN, AUX, AUDIT, META
    base = base.resolve()
    if base == REPO or REPO in base.parents:
        raise ValueError("Working directory must be outside the code repository")
    RAW = base / "data" / "raw"
    CLEAN = base / "clean"
    AUX = base / "auxiliary"
    AUDIT = base / "audit"
    META = base / "metadata"

SOURCES = ["nama_10r_3gdp", "nama_10r_3gva"]

REQUIRED = [
    "source", "geo_id", "geo_name", "iso3", "level", "parent_id", "year",
    "sector", "measure", "price", "unit", "value", "status",
]
EXTRA = [
    "native_level", "geo_type", "geo_classification", "geo_version",
    "sector_name", "native_sector_code", "sector_scheme", "row_role", "is_canonical_sector",
    "is_preferred", "is_aggregate", "is_extra_regio", "is_eu27",
    "source_unit", "derivation", "components", "component_status",
    "n_components", "raw_status", "has_value",
    "is_provisional", "is_estimated", "is_break", "is_definition_differs",
    "is_confidential", "is_derived",
]
COLUMNS = REQUIRED + EXTRA

EU27 = {
    "AT", "BE", "BG", "CY", "CZ", "DE", "DK", "EE", "EL", "ES", "FI", "FR",
    "HR", "HU", "IE", "IT", "LT", "LU", "LV", "MT", "NL", "PL", "PT", "RO",
    "SE", "SI", "SK",
}
ISO3 = {
    "AT": "AUT", "BE": "BEL", "BG": "BGR", "CY": "CYP", "CZ": "CZE",
    "DE": "DEU", "DK": "DNK", "EE": "EST", "EL": "GRC", "ES": "ESP",
    "FI": "FIN", "FR": "FRA", "HR": "HRV", "HU": "HUN", "IE": "IRL",
    "IT": "ITA", "LT": "LTU", "LU": "LUX", "LV": "LVA", "MT": "MLT",
    "NL": "NLD", "PL": "POL", "PT": "PRT", "RO": "ROU", "SE": "SWE",
    "SI": "SVN", "SK": "SVK",
    "AL": "ALB", "CH": "CHE", "ME": "MNE", "MK": "MKD", "NO": "NOR",
    "RS": "SRB", "TR": "TUR", "XK": "XKX",
}

# source unit -> (measure, price, standardized unit, is_preferred)
UNIT_MAP = {
    "MIO_EUR": ("GDP", "current", "EUR_million", True),
    "EUR_HAB": ("GDP_PC", "current", "EUR_per_person", True),
    "MIO_NAC": ("GDP", "current", "NAC_million", False),
    "MIO_PPS_EU27_2020": ("GDP", "current_pps", "PPS_million_EU27_2020", False),
    "PPS_EU27_2020_HAB": ("GDP_PC", "current_pps", "PPS_per_person_EU27_2020", False),
    "EUR_HAB_EU27_2020": ("GDP_PC_REL_EU27", "current", "pct_EU27_avg", False),
    "PPS_HAB_EU27_2020": ("GDP_PC_REL_EU27", "current_pps", "pct_EU27_avg", False),
    "CP_MEUR": ("GVA", "current", "EUR_million", True),
    "PYP_MEUR": ("GVA", "previous_year_prices", "EUR_million", True),
    "CP_MNAC": ("GVA", "current", "NAC_million", False),
    "PYP_MNAC": ("GVA", "previous_year_prices", "NAC_million", False),
}

SECTOR_LABEL = {
    "TOTAL": "Total - all NACE activities",
    "A": "Agriculture, forestry and fishing",
    "B-E": "Industry (except construction)",
    "C": "Manufacturing",
    "F": "Construction",
    "G-J": "Wholesale and retail trade; transport; accommodation and food service activities; information and communication",
    "G-I": "Wholesale and retail trade, transport, accommodation and food service activities",
    "J": "Information and communication",
    "K-N": "Financial and insurance activities; real estate activities; professional, scientific and technical activities; administrative and support service activities",
    "K": "Financial and insurance activities",
    "L": "Real estate activities",
    "M_N": "Professional, scientific and technical activities; administrative and support service activities",
    "O-U": "Public administration and defence; compulsory social security; education; human health and social work activities; arts, entertainment and recreation, repair of household goods and other services",
    "O-Q": "Public administration, defence, education, human health and social work activities",
    "R-U": "Arts, entertainment and recreation; other service activities; activities of household and extra-territorial organizations and bodies",
}
DERIVED_SECTORS = {
    "I": {
        "name": "Industry (B-E + F)",
        "derivation": "sum(B-E,F)",
        "components": ["B-E", "F"],
    },
    "S": {
        "name": "Services (G-J + K-N + O-U)",
        "derivation": "sum(G-J,K-N,O-U)",
        "components": ["G-J", "K-N", "O-U"],
    },
}

STATUS_MAP = {
    "b": "break_in_time_series",
    "p": "provisional",
    "e": "estimated",
    "d": "definition_differs",
    "|C": "confidential",
    "c": "confidential",
    "C": "confidential",
}
FLAG_ORDER = [
    ("is_break", "break_in_time_series"),
    ("is_definition_differs", "definition_differs"),
    ("is_estimated", "estimated"),
    ("is_provisional", "provisional"),
    ("is_confidential", "confidential"),
]


def status_tokens(raw: str) -> list[str]:
    raw = "" if raw is None else str(raw).strip()
    if not raw:
        return []
    if raw in STATUS_MAP:
        return [STATUS_MAP[raw]]
    norm = raw.replace("|C", ";C;")
    out = []
    for token in norm.replace("|", ";").split(";"):
        token = token.strip()
        if not token:
            continue
        out.append(STATUS_MAP.get(token, f"unknown:{token}"))
    return out


def combine_status(tokens: list[str]) -> str:
    unique = sorted(set(tokens))
    return "+".join(unique) if unique else "observed"


def flag_values(tokens: list[str]) -> dict:
    s = set(tokens)
    return {
        "is_provisional": "provisional" in s,
        "is_estimated": "estimated" in s,
        "is_break": "break_in_time_series" in s,
        "is_definition_differs": "definition_differs" in s,
        "is_confidential": "confidential" in s,
    }


def classify_geo(code: str, label: str) -> dict:
    if code == "EU27_2020":
        return {
            "geo_id": code, "geo_name": label, "iso3": "", "level": -1,
            "parent_id": "", "native_level": "AGGREGATE", "geo_type": "aggregate",
            "geo_classification": "EU27_2020_AGGREGATE", "geo_version": "",
            "is_aggregate": True, "is_extra_regio": False, "is_eu27": False,
        }
    if len(code) == 2:
        if code not in ISO3:
            raise ValueError(f"Unknown country code: {code}")
        return {
            "geo_id": code, "geo_name": label, "iso3": ISO3[code], "level": 0,
            "parent_id": "", "native_level": "COUNTRY", "geo_type": "country",
            "geo_classification": "COUNTRY", "geo_version": "",
            "is_aggregate": False, "is_extra_regio": False, "is_eu27": code in EU27,
        }
    if len(code) in (3, 4, 5):
        country = code[:2]
        if country not in ISO3:
            raise ValueError(f"Unknown country prefix in geo code: {code}")
        nuts_level = len(code) - 2
        is_extra = label.lower().startswith("extra-regio")
        expected_suffix = {1: "Z", 2: "ZZ", 3: "ZZZ"}[nuts_level]
        if is_extra != code.endswith(expected_suffix):
            raise ValueError(f"Inconsistent extra-regio code/label: {code} / {label}")
        is_eu = country in EU27
        prefix = "NUTS" if is_eu else "SR"
        classification = "NUTS_2024" if is_eu else "STATISTICAL_REGIONS_2024"
        native_level = (
            f"{prefix}{nuts_level}_EXTRA_REGIO" if is_extra else f"{prefix}{nuts_level}"
        )
        parent = country if nuts_level == 1 else code[:-1]
        return {
            "geo_id": code, "geo_name": label, "iso3": ISO3[country], "level": -1,
            "parent_id": parent, "native_level": native_level,
            "geo_type": "extra_regio" if is_extra else (
                "nuts_region" if is_eu else "statistical_region"
            ),
            "geo_classification": classification,
            "geo_version": "2024",
            "is_aggregate": False, "is_extra_regio": is_extra, "is_eu27": is_eu,
        }
    raise ValueError(f"Unsupported geographic code: {code}")


def geo_table_from(payload: dict) -> pd.DataFrame:
    indexes = payload["dimension"]["geo"]["category"]["index"]
    labels = payload["dimension"]["geo"]["category"]["label"]
    rows = [classify_geo(code, labels[code]) for code in indexes]
    table = pd.DataFrame(rows)
    if table["geo_id"].duplicated().any():
        raise ValueError("Duplicate geo codes")
    return table


def unit_table(source: str) -> pd.DataFrame:
    rows = []
    for code, (measure, price, unit, preferred) in UNIT_MAP.items():
        rows.append({
            "source_unit": code, "measure": measure, "price": price,
            "unit": unit, "is_preferred": preferred,
        })
    return pd.DataFrame(rows)


def parse_jsonstat(payload: dict, dataset: str) -> tuple[pd.DataFrame, dict]:
    dims = payload["id"]
    shape = payload["size"]
    expected_dims = ["freq", "unit", "geo", "time"] if dataset.endswith("gdp") else [
        "freq", "unit", "nace_r2", "geo", "time"
    ]
    if dims != expected_dims:
        raise ValueError(f"Unexpected dimensions for {dataset}: {dims}")
    if len(shape) != len(dims):
        raise ValueError("Dimension/size mismatch")

    categories = {}
    for dim in dims:
        idx = payload["dimension"][dim]["category"]["index"]
        by_pos = {pos: code for code, pos in idx.items()}
        categories[dim] = [by_pos[i] for i in range(len(by_pos))]
    if categories["freq"] != ["A"]:
        raise ValueError(f"Expected annual frequency only: {categories['freq']}")

    values = payload["value"]
    status = payload.get("status", {})
    value_keys = list(values.keys())
    status_only = [key for key in status if key not in values]
    all_keys = value_keys + status_only
    keys_arr = np.asarray([int(k) for k in all_keys], dtype=np.int64)
    positions = np.unravel_index(keys_arr, tuple(shape))

    data = {}
    for i, dim in enumerate(dims):
        cat = categories[dim]
        data[dim] = pd.Categorical.from_codes(positions[i], categories=cat)

    raw_vals = [float(values[k]) for k in value_keys] + [np.nan] * len(status_only)
    raw_status = [str(status.get(k, "")) for k in value_keys] + [
        str(status[k]) for k in status_only
    ]
    data["value"] = np.asarray(raw_vals, dtype=np.float64)
    data["raw_status"] = raw_status
    data["has_value"] = np.asarray(
        [True] * len(value_keys) + [False] * len(status_only), dtype=bool
    )
    frame = pd.DataFrame(data)
    frame["year"] = frame["time"].astype(str).astype(np.int16)
    if "nace_r2" in frame.columns:
        frame["sector"] = frame["nace_r2"].astype(str)
    else:
        frame["sector"] = "TOTAL"
    frame["source_unit"] = frame["unit"].astype(str)
    frame["geo_id"] = frame["geo"].astype(str)
    frame = frame.drop(columns=["unit", "geo", "time", "nace_r2"], errors="ignore")
    if not frame["value"].dropna().map(np.isfinite).all():
        raise ValueError("Non-finite numeric values in source payload")
    info = {
        "dimensions": dims,
        "shape": shape,
        "theoretical_cells": int(np.prod(shape)),
        "value_cells": len(value_keys),
        "status_only_cells": len(status_only),
        "accounted_cells": len(all_keys),
        "absent_cells": int(np.prod(shape)) - len(all_keys),
        "status_only_codes": dict(
            pd.Series([str(status[k]) for k in status_only]).value_counts()
        ) if status_only else {},
        "source_updated": payload.get("updated", ""),
        "source_label": payload.get("label", ""),
    }
    return frame, info


def build_standard(frame: pd.DataFrame, dataset: str, geo: pd.DataFrame) -> pd.DataFrame:
    unit = unit_table(dataset)
    out = frame.merge(geo, on="geo_id", how="left", validate="many_to_one")
    if out["geo_name"].isna().any():
        raise ValueError("Unmapped geo codes after geo table merge")
    out = out.merge(unit, on="source_unit", how="left", validate="many_to_one")
    if out["measure"].isna().any():
        raise ValueError("Unmapped source unit: " + str(
            out.loc[out["measure"].isna(), "source_unit"].unique().tolist()
        ))
    out["source"] = dataset

    token_lists = out["raw_status"].map(status_tokens)
    out["status"] = token_lists.map(combine_status)
    flags = pd.DataFrame(token_lists.map(flag_values).tolist(), index=out.index)
    for col in flags:
        out[col] = flags[col].astype(bool)
    # A value-less cell is retained only when its raw status is explicit.
    out["is_confidential"] = out["is_confidential"] | (~out["has_value"])
    out["status"] = np.where(
        ~out["has_value"] & (out["status"] == "observed"), "confidential", out["status"]
    )
    out["is_derived"] = False
    out["n_components"] = np.int8(1)
    out["derivation"] = "source"
    out["component_status"] = ""

    if dataset == "nama_10r_3gdp":
        out["sector"] = "TOTAL"
        out["sector_name"] = "Total (GDP)"
        out["native_sector_code"] = "TOTAL"
        out["sector_scheme"] = "gdp_total"
        out["components"] = "TOTAL"
        out["row_role"] = "total"
        out["is_canonical_sector"] = True
    else:
        out["native_sector_code"] = out["sector"]
        out["sector_name"] = out["sector"].map(SECTOR_LABEL)
        if out["sector_name"].isna().any():
            raise ValueError("Unknown NACE code: " + str(
                out.loc[out["sector_name"].isna(), "sector"].unique().tolist()
            ))
        out["sector_scheme"] = np.where(
            out["sector"].isin(["TOTAL", "A"]), "3sector", "nace_r2_detail"
        )
        out["components"] = out["sector"]
        out["row_role"] = np.select(
            [out["sector"] == "TOTAL", out["sector"] == "A"],
            ["total", "canonical_sector"], default="nace_detail",
        )
        out["is_canonical_sector"] = out["sector"].isin(["TOTAL", "A"])

    for col in [
        "level", "year", "n_components",
    ]:
        out[col] = out[col].astype("int16" if col == "year" else "int8")
    for col in [
        "is_canonical_sector", "is_preferred", "is_aggregate", "is_extra_regio",
        "is_eu27", "has_value", "is_provisional", "is_estimated", "is_break",
        "is_definition_differs", "is_confidential", "is_derived",
    ]:
        out[col] = out[col].astype(bool)
    return out


def build_derived_sectors(native: pd.DataFrame) -> pd.DataFrame:
    """Sum exhaustive NACE components into I and S for each unit/geo/year."""
    base = native[native["has_value"]].copy()
    outputs = []
    for sector, spec in DERIVED_SECTORS.items():
        comps = spec["components"]
        sub = base[base["sector"].isin(comps)].copy()
        if sub.empty:
            continue
        idx = ["source_unit", "geo_id", "year"]
        if sub.duplicated(idx + ["sector"]).any():
            raise ValueError("Duplicate component rows before sector aggregation")
        values = sub.pivot(index=idx, columns="sector", values="value")
        for comp in comps:
            if comp not in values.columns:
                values[comp] = np.nan
        complete = values[comps].notna().all(axis=1)
        values = values.loc[complete, comps]

        statuses = sub.pivot(index=idx, columns="sector", values="status")
        for comp in comps:
            if comp not in statuses.columns:
                statuses[comp] = ""
        statuses = statuses.loc[complete, comps]
        comp_status = statuses.agg("|".join, axis=1)

        flag_piv = {}
        for flag_col, _ in FLAG_ORDER:
            fp = sub.pivot(index=idx, columns="sector", values=flag_col)
            for comp in comps:
                if comp not in fp.columns:
                    fp[comp] = False
            flag_piv[flag_col] = fp.loc[complete, comps].any(axis=1).astype(bool)

        attrs = native.drop_duplicates("geo_id").set_index("geo_id")
        unit_attrs = native.drop_duplicates("source_unit").set_index("source_unit")
        out = pd.DataFrame({
            "source_unit": values.index.get_level_values("source_unit"),
            "geo_id": values.index.get_level_values("geo_id"),
            "year": values.index.get_level_values("year").astype(np.int16),
            "value": values.sum(axis=1).to_numpy(dtype=np.float64),
            "component_status": comp_status.to_numpy(),
        })
        for flag_col, flag in flag_piv.items():
            out[flag_col] = flag.to_numpy(dtype=bool)

        def derived_status(component_status: str) -> str:
            parts = set()
            for token in component_status.split("|"):
                if not token or token == "observed":
                    continue
                parts.update(piece for piece in token.split("+") if piece)
            return "derived_" + "+".join(sorted(parts)) if parts else "derived_observed"

        out["status"] = out["component_status"].map(derived_status)
        # Fill per-unit and per-geo attributes.
        for col in ["measure", "price", "unit", "is_preferred"]:
            out[col] = out["source_unit"].map(unit_attrs[col])
        for col in [
            "geo_name", "iso3", "level", "parent_id", "native_level", "geo_type",
            "geo_classification", "geo_version", "is_aggregate", "is_extra_regio",
            "is_eu27",
        ]:
            out[col] = out["geo_id"].map(attrs[col])
        out["source"] = "nama_10r_3gva"
        out["sector"] = sector
        out["sector_name"] = spec["name"]
        out["native_sector_code"] = ""
        out["sector_scheme"] = "3sector"
        out["row_role"] = "canonical_sector_derived"
        out["is_canonical_sector"] = True
        out["derivation"] = spec["derivation"]
        out["components"] = "|".join(comps)
        out["n_components"] = np.int8(len(comps))
        out["raw_status"] = ""
        out["has_value"] = True
        out["is_confidential"] = False
        out["is_derived"] = True
        outputs.append(out)
    if not outputs:
        return pd.DataFrame(columns=COLUMNS)
    return pd.concat(outputs, ignore_index=True)


def finalize(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    for col in [
        "source", "geo_id", "geo_name", "iso3", "parent_id", "sector", "measure",
        "price", "unit", "status", "native_level", "geo_type", "geo_classification",
        "geo_version", "sector_name", "native_sector_code", "sector_scheme",
        "row_role", "source_unit", "derivation", "components", "component_status",
        "raw_status",
    ]:
        df[col] = df[col].fillna("").astype(str)
    for col in ["level", "year", "n_components"]:
        df[col] = df[col].astype("int16" if col == "year" else "int8")
    for col in [
        "is_canonical_sector", "is_preferred", "is_aggregate", "is_extra_regio",
        "is_eu27", "has_value", "is_provisional", "is_estimated", "is_break",
        "is_definition_differs", "is_confidential", "is_derived",
    ]:
        df[col] = df[col].astype(bool)
    df["value"] = pd.to_numeric(df["value"], errors="coerce").astype("float64")
    df = df[COLUMNS]
    order = {"TOTAL": 0, "A": 1, "I": 2, "S": 3}
    df["_so"] = df["sector"].map(order).fillna(9).astype("int8")
    df = df.sort_values(
        ["source", "source_unit", "geo_id", "year", "_so", "sector", "row_role"],
        kind="mergesort",
    ).drop(columns="_so").reset_index(drop=True)
    return df


def jsonable(value):
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, (np.bool_,)):
        return bool(value)
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]
    return value


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def coverage_tables(tables: dict[str, pd.DataFrame]) -> None:
    rows = []
    for table_name, df in tables.items():
        grouped = df.groupby(
            ["source", "source_unit", "measure", "price", "unit"], dropna=False
        )
        for keys, part in grouped:
            rows.append({
                "table": table_name,
                "source": keys[0],
                "source_unit": keys[1],
                "measure": keys[2],
                "price": keys[3],
                "unit": keys[4],
                "rows": len(part),
                "geos": part["geo_id"].nunique(),
                "year_min": int(part["year"].min()),
                "year_max": int(part["year"].max()),
                "n_years": int(part["year"].nunique()),
                "derived_rows": int(part["is_derived"].sum()),
                "confidential_rows": int(part["is_confidential"].sum()),
            })
    pd.DataFrame(rows).to_csv(
        META / "coverage_by_source_unit.csv", index=False, encoding="utf-8-sig"
    )

    rows = []
    for table_name, df in tables.items():
        for year, part in df.groupby("year"):
            lvl_geo = part.groupby("native_level")["geo_id"].nunique().to_dict()
            rows.append({
                "table": table_name,
                "source": part["source"].iloc[0] if part["source"].nunique() == 1 else "mixed",
                "year": int(year),
                "rows": len(part),
                "geos": part["geo_id"].nunique(),
                "geos_country": int(lvl_geo.get("COUNTRY", 0)),
                "geos_nuts1": int(lvl_geo.get("NUTS1", 0)),
                "geos_nuts2": int(lvl_geo.get("NUTS2", 0)),
                "geos_nuts3": int(lvl_geo.get("NUTS3", 0)),
                "geos_sr1": int(lvl_geo.get("SR1", 0)),
                "geos_sr2": int(lvl_geo.get("SR2", 0)),
                "geos_sr3": int(lvl_geo.get("SR3", 0)),
                "geos_extra_regio": int(part.loc[part["is_extra_regio"], "geo_id"].nunique()),
                "geos_aggregates": int(part.loc[part["is_aggregate"], "geo_id"].nunique()),
                "rows_country": int((part["native_level"] == "COUNTRY").sum()),
                "rows_nuts1": int((part["native_level"] == "NUTS1").sum()),
                "rows_nuts2": int((part["native_level"] == "NUTS2").sum()),
                "rows_nuts3": int((part["native_level"] == "NUTS3").sum()),
                "rows_sr1": int((part["native_level"] == "SR1").sum()),
                "rows_sr2": int((part["native_level"] == "SR2").sum()),
                "rows_sr3": int((part["native_level"] == "SR3").sum()),
                "rows_derived": int(part["is_derived"].sum()),
                "rows_provisional": int(part["is_provisional"].sum()),
                "rows_estimated": int(part["is_estimated"].sum()),
                "rows_break": int(part["is_break"].sum()),
                "rows_definition_differs": int(part["is_definition_differs"].sum()),
                "rows_confidential": int(part["is_confidential"].sum()),
            })
    pd.DataFrame(rows).to_csv(
        META / "coverage_by_year.csv", index=False, encoding="utf-8-sig"
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", required=True, type=Path)
    configure_base(parser.parse_args().base)
    CLEAN.mkdir(parents=True, exist_ok=True)
    AUX.mkdir(parents=True, exist_ok=True)
    AUDIT.mkdir(parents=True, exist_ok=True)
    META.mkdir(parents=True, exist_ok=True)

    manifest_path = META / "source_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest_by_source = {row["source_id"]: row for row in manifest["sources"]}

    raw_frames = {}
    parse_info = {}
    geo_tables = {}
    for dataset in SOURCES:
        path = RAW / dataset / "data.json"
        raw_bytes = path.read_bytes()
        actual_hash = hashlib.sha256(raw_bytes).hexdigest()
        expected_hash = manifest_by_source[dataset]["sha256"]
        if actual_hash != expected_hash:
            raise ValueError(f"SHA256 mismatch for {dataset}: {actual_hash} != {expected_hash}")
        payload = json.loads(raw_bytes.decode("utf-8"))
        frame, info = parse_jsonstat(payload, dataset)
        raw_frames[dataset] = frame
        parse_info[dataset] = info
        geo_tables[dataset] = geo_table_from(payload)

    gdp_raw = raw_frames["nama_10r_3gdp"]
    gva_raw = raw_frames["nama_10r_3gva"]
    gdp_std = build_standard(gdp_raw, "nama_10r_3gdp", geo_tables["nama_10r_3gdp"])
    gva_std = build_standard(gva_raw, "nama_10r_3gva", geo_tables["nama_10r_3gva"])

    # Audit: all represented source cells (value-bearing and explicit status-only).
    audit_gdp = finalize(gdp_std)
    audit_gva = finalize(gva_std)
    audit_gdp.to_parquet(AUDIT / "nama_10r_3gdp_full.parquet", index=False, engine="pyarrow",
                         compression="zstd")
    audit_gva.to_parquet(AUDIT / "nama_10r_3gva_full.parquet", index=False, engine="pyarrow",
                         compression="zstd")

    # Clean GDP: all units, sector TOTAL, finite values only.
    gdp_clean = gdp_std[gdp_std["has_value"]].copy()

    # Clean GVA: all units, native NACE rows plus derived mutual-exclusive I and S.
    gva_native_clean = gva_std[gva_std["has_value"]].copy()
    gva_derived = build_derived_sectors(gva_std)
    gva_clean = finalize(pd.concat([gva_native_clean, gva_derived], ignore_index=True))

    gdp_clean = finalize(gdp_clean)

    # Combined preferred canonical panel.
    gdp_panel = gdp_clean[
        gdp_clean["is_preferred"] & gdp_clean["is_canonical_sector"]
    ].copy()
    gva_panel = gva_clean[
        gva_clean["is_preferred"] & gva_clean["is_canonical_sector"]
    ].copy()
    panel = finalize(pd.concat([gdp_panel, gva_panel], ignore_index=True))

    # Explicit confidential cells, value null, same schema as clean.
    conf = pd.concat(
        [
            gdp_std[~gdp_std["has_value"]].assign(row_role="confidential"),
            gva_std[~gva_std["has_value"]].assign(row_role="confidential"),
        ],
        ignore_index=True,
    )
    conf = finalize(conf)

    # Clean/ contains only non-duplicated, value-bearing standard tables.
    clean_tables = {
        "eurostat_gdp_long": gdp_clean,
        "eurostat_gva_long": gva_clean,
    }
    # Auxiliary views are intentionally outside clean/: they must not be appended
    # as additional economic observations alongside the clean tables.
    aux_tables = {
        "eurostat_gdp_gva_long": panel,
        "eurostat_confidential_long": conf,
    }
    audit_tables = {
        "nama_10r_3gdp_full": audit_gdp,
        "nama_10r_3gva_full": audit_gva,
    }
    for name, df in clean_tables.items():
        path = CLEAN / f"{name}.parquet"
        df.to_parquet(path, index=False, engine="pyarrow", compression="zstd")
        print(f"Wrote clean/{path.name}: {len(df):,} rows, {path.stat().st_size/1024/1024:.1f} MiB")
    for name, df in aux_tables.items():
        path = AUX / f"{name}.parquet"
        df.to_parquet(path, index=False, engine="pyarrow", compression="zstd")
        print(f"Wrote auxiliary/{path.name}: {len(df):,} rows, {path.stat().st_size/1024/1024:.1f} MiB")

    # Output manifest with hashes and sizes.
    out_rows = []
    for role, folder, table_map in [
        ("clean", CLEAN, clean_tables),
        ("auxiliary", AUX, aux_tables),
        ("audit", AUDIT, audit_tables),
    ]:
        for path in sorted(folder.glob("*.parquet")):
            df_out = table_map.get(path.stem)
            out_rows.append({
                "role": role,
                "file": f"{folder.name}/{path.name}",
                "rows": len(df_out) if df_out is not None else "",
                "bytes": path.stat().st_size,
                "sha256": sha256_file(path),
                "columns": len(df_out.columns) if df_out is not None else "",
            })
    pd.DataFrame(out_rows).to_csv(META / "output_manifest.csv", index=False,
                                  encoding="utf-8-sig")
    (META / "output_manifest.json").write_text(
        json.dumps(out_rows, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    coverage_tables(clean_tables)

    # Build summary.
    geo_summary = {}
    for dataset, table in geo_tables.items():
        geo_summary[dataset] = {
            "n_geo": len(table),
            "countries": int((table["geo_type"] == "country").sum()),
            "nuts_regions": int((table["geo_type"] == "nuts_region").sum()),
            "statistical_regions": int((table["geo_type"] == "statistical_region").sum()),
            "extra_regio": int(table["is_extra_regio"].sum()),
            "aggregates": int(table["is_aggregate"].sum()),
            "by_native_level": table["native_level"].value_counts().to_dict(),
            "by_geo_classification": table["geo_classification"].value_counts().to_dict(),
        }

    # Additivity diagnostics on the canonical GVA sectors.
    add = []
    key = ["source", "source_unit", "geo_id", "year"]
    canon = gva_clean[gva_clean["sector"].isin(["TOTAL", "A", "I", "S"])]
    piv = canon.pivot(index=key, columns="sector", values="value")
    for sec in ["TOTAL", "A", "I", "S"]:
        if sec not in piv:
            piv[sec] = np.nan
    complete = piv[["TOTAL", "A", "I", "S"]].notna().all(axis=1)
    c = piv.loc[complete]
    sum3 = c[["A", "I", "S"]].sum(axis=1)
    gap_abs = (sum3 - c["TOTAL"]).abs()
    denom = c["TOTAL"].abs().where(c["TOTAL"].abs() > 0, np.nan)
    gap_pct = 100.0 * gap_abs / denom
    zero_total = c["TOTAL"].abs() == 0
    add.append({
        "source_unit": None,
        "groups_total_present": int(piv["TOTAL"].notna().sum()),
        "groups_all_4_present": int(complete.sum()),
        "groups_all_4_absent": int((~piv[["TOTAL", "A", "I", "S"]].notna().all(axis=1)).sum()),
        "groups_nonzero_total": int((~zero_total).sum()),
        "zero_total_groups": int(zero_total.sum()),
        "zero_total_gap_abs_max": float(gap_abs[zero_total].max()) if zero_total.any() else None,
        "gap_pct_median": float(gap_pct.median()) if len(gap_pct.dropna()) else None,
        "gap_pct_p95": float(gap_pct.quantile(0.95)) if len(gap_pct.dropna()) else None,
        "gap_pct_max": float(gap_pct.max()) if len(gap_pct.dropna()) else None,
        "within_1pct": int((gap_pct <= 1).sum()),
        "within_2pct": int((gap_pct <= 2).sum()),
        "gt_2pct": int((gap_pct > 2).sum()),
        "gt_5pct": int((gap_pct > 5).sum()),
    })
    add_by_unit = []
    for unit, part in piv.groupby(level="source_unit"):
        comp = part[["TOTAL", "A", "I", "S"]].notna().all(axis=1)
        cc = part.loc[comp]
        s3 = cc[["A", "I", "S"]].sum(axis=1)
        ga = (s3 - cc["TOTAL"]).abs()
        gp = 100.0 * ga / cc["TOTAL"].abs().replace(0, np.nan)
        zt = cc["TOTAL"].abs() == 0
        add_by_unit.append({
            "source_unit": unit,
            "groups_total_present": int(part["TOTAL"].notna().sum()),
            "groups_all_4_present": int(comp.sum()),
            "groups_nonzero_total": int((~zt).sum()),
            "zero_total_groups": int(zt.sum()),
            "zero_total_gap_abs_max": float(ga[zt].max()) if zt.any() else None,
            "gap_pct_median": float(gp.median()) if len(gp.dropna()) else None,
            "gap_pct_p95": float(gp.quantile(0.95)) if len(gp.dropna()) else None,
            "gap_pct_max": float(gp.max()) if len(gp.dropna()) else None,
            "within_1pct": int((gp <= 1).sum()),
            "within_2pct": int((gp <= 2).sum()),
            "gt_2pct": int((gp > 2).sum()),
            "gt_5pct": int((gp > 5).sum()),
        })

    summary = {
        "built_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "sources": manifest,
        "parse_info": parse_info,
        "geo_summary": geo_summary,
        "row_counts": {
            **{f"clean/{name}": len(df) for name, df in clean_tables.items()},
            **{f"auxiliary/{name}": len(df) for name, df in aux_tables.items()},
            **{f"audit/{name}": len(df) for name, df in audit_tables.items()},
        },
        "derived_gva_rows": int(gva_derived.shape[0]),
        "status_counts": {
            **{f"clean/{name}": df["status"].value_counts().to_dict()
               for name, df in clean_tables.items()},
            **{f"auxiliary/{name}": df["status"].value_counts().to_dict()
               for name, df in aux_tables.items()},
        },
        "additivity_gva_canonical": add,
        "additivity_gva_canonical_by_unit": add_by_unit,
    }
    (META / "build_summary.json").write_text(
        json.dumps(jsonable(summary), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(jsonable({
        "row_counts": summary["row_counts"],
        "derived_gva_rows": summary["derived_gva_rows"],
        "geo_summary": geo_summary,
        "additivity_gva_canonical": add,
        "additivity_gva_canonical_by_unit": add_by_unit,
    }), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
