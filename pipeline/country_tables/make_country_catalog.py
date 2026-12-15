#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Derive a reproducible WDI entity catalog from shareable inputs.

Two supported external workflows:
  1. WDI cleaned table + one of the two WDI wide tables (CSV or Parquet).
  2. Pure entity coverage table (identity columns only) + WDI country directory
     (World Bank API WBC JSON or CSV).

Only identity columns (entity_key, iso3, name_en, optional wb_code/un_code) are
projected from wide/coverage tables; monetary value columns are never read.
WDI clean input is also read with identity columns only (source geographic code,
name and iso3), never value columns.  Output contains de-duplicated entity
attributes and confirmed World Bank code mappings; entities whose WB code cannot
be confirmed remain in the grid with a blank wb_code and therefore never join
any source row.

Run with:
  python -I -B pipeline/country_tables/make_country_catalog.py \
      --wdi-clean WORK/wdi.parquet --wide WORK/wdi_current_lcu.parquet \
      --out WORK/entity_catalog_wdi.csv
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import zipfile
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import country_common as cc  # noqa: E402

IDENTITY_COLUMNS = ["entity_key", "iso3", "wb_code", "un_code", "name_en"]

# Project-authored fallback labels for scenario B (English coverage flags CSV has
# no name_en/iso3 columns).  Provenance: the distinct identity metadata
# (entity_key, iso3, name_en) for exactly these six keys, which is identical in
# the approved wdi_current_lcu and wdi_2021_constant_ppp wide tables.  These are
# project statistical display labels, NOT values supplied by the World Bank
# directory.  Exact snapshot display names are kept verbatim: TWN is displayed
# as "Taiwan" (ISO English short name is "Taiwan, Province of China"), and
# UN:835 / UN:836 are statistical-scope labels with blank ISO3.  No monetary
# fields are read or stored here.
APPROVED_STATISTICAL_LABELS = {
    "AIA": {"iso3": "AIA", "name_en": "Anguilla"},
    "COK": {"iso3": "COK", "name_en": "Cook Islands"},
    "MSR": {"iso3": "MSR", "name_en": "Montserrat"},
    "TWN": {"iso3": "TWN", "name_en": "Taiwan"},
    "UN:835": {"iso3": "", "name_en": "U.R. of Tanzania: Mainland"},
    "UN:836": {"iso3": "", "name_en": "Zanzibar"},
}


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wide", nargs="+", type=Path, default=[],
                        help="one or both distributed WDI wide tables (Parquet/CSV)")
    parser.add_argument("--coverage", nargs="+", type=Path, default=[],
                        help="pure entity coverage table(s) with entity_key/iso3/name_en")
    parser.add_argument("--wdi-clean", type=Path, default=None,
                        help="shareable cleaned WDI parquet (identity columns only are read)")
    parser.add_argument("--wdi-directory", type=Path, default=None,
                        help="WDI country directory: WBC data.json, zip containing WDI_WBC/data.json, or CSV")
    parser.add_argument(
        "--fill-statistical-labels", "--augment-statistical-labels",
        "--fill-approved-labels", dest="fill_statistical_labels",
        action="store_true",
        help="optional: fill only missing name_en/iso3 for the six approved "
             "project statistical-label keys from the self-authored constant map")
    parser.add_argument("--out", type=Path, required=True,
                        help="output entity catalog CSV outside the code repository")
    return parser.parse_args(argv)


def _columns_of(path: Path) -> list[str]:
    if not path.is_file():
        raise FileNotFoundError(f"input not found: {path}")
    if path.suffix.lower() == ".parquet":
        return list(pq.ParquetFile(path).schema_arrow.names)
    return list(pd.read_csv(path, nrows=0, encoding="utf-8-sig").columns)


def _read_projected(path: Path, wanted: list[str]) -> pd.DataFrame:
    """Read only the requested identity columns; never project value columns."""
    available = _columns_of(path)
    selected = [c for c in wanted if c in available]
    if not selected:
        raise ValueError(f"{path.name} has none of the required columns {wanted}")
    if path.suffix.lower() == ".parquet":
        return pq.read_table(path, columns=selected).to_pandas()
    return pd.read_csv(path, usecols=selected, dtype=str, keep_default_na=False,
                       encoding="utf-8-sig")


def read_identity_source(path: Path) -> pd.DataFrame:
    available = _columns_of(path)
    if "entity_key" not in available:
        raise ValueError(
            f"{path.name} must contain entity_key (wide/coverage identity column)")
    identity = ["entity_key", "iso3", "name_en", "wb_code", "un_code"]
    df = _read_projected(path, identity)
    for col in identity:
        if col not in df.columns:
            df[col] = ""
    df = df[identity].copy()
    for col in identity:
        df[col] = df[col].fillna("").astype(str).str.strip()
    if df["entity_key"].eq("").any():
        raise ValueError(f"{path.name} contains an empty entity_key")
    return df


def read_wdi_clean_identity(path: Path) -> tuple[set[str], dict[str, dict]]:
    available = _columns_of(path)
    for required in ["source_geo_code", "source_geo_name"]:
        if required not in available:
            raise ValueError(f"WDI clean table missing {required}")
    wanted = ["source", "source_geo_code", "source_geo_name", "iso3"]
    df = _read_projected(path, wanted)
    if "source" in df.columns:
        src = df["source"].fillna("").astype(str).str.strip()
        if src.ne("").any():
            df = df[src.eq("") | src.eq("WDI")].copy()
    for col in wanted:
        if col not in df.columns:
            df[col] = ""
    codes: set[str] = set()
    info: dict[str, dict] = {}
    for code_raw, name_raw, iso_raw in zip(
            df["source_geo_code"], df["source_geo_name"], df["iso3"]):
        code = cc.norm_code(code_raw)
        if not code:
            continue
        codes.add(code)
        info.setdefault(code, {
            "name": str(name_raw).strip() if not pd.isna(name_raw) else "",
            "iso3": str(iso_raw).strip() if not pd.isna(iso_raw) else "",
        })
    return codes, info


def _iso2_to_iso3(iso2: str) -> str:
    """Map a two-letter code using the repository's existing pycountry dependency."""
    value = str(iso2 or "").strip().upper()
    if not value:
        return ""
    try:
        import pycountry  # existing requirements.txt dependency
    except Exception:
        return ""
    try:
        country = pycountry.countries.get(alpha_2=value)
        return str(country.alpha_3) if country is not None else ""
    except Exception:
        return ""


def _read_directory_entries(path: Path) -> list[dict]:
    suffix = path.suffix.lower()
    if suffix == ".zip":
        with zipfile.ZipFile(path) as zf:
            candidates = [
                n for n in zf.namelist()
                if n.replace("\\", "/").endswith("WDI_WBC/data.json")
            ]
            if not candidates:
                raise ValueError(
                    f"zip does not contain WDI_WBC/data.json: {path.name}")
            member = sorted(candidates)[0]
            raw = json.loads(zf.read(member).decode("utf-8-sig"))
    elif suffix == ".json":
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    elif suffix in {".csv", ".tsv"}:
        sep = "\t" if suffix == ".tsv" else ","
        with path.open(encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f, delimiter=sep))
    else:
        raise ValueError(f"unsupported WDI directory format: {path.suffix}")
    if isinstance(raw, list) and len(raw) >= 2 and isinstance(raw[1], list):
        return [x for x in raw[1] if isinstance(x, dict)]
    if isinstance(raw, list):
        return [x for x in raw if isinstance(x, dict)]
    if isinstance(raw, dict):
        inner = raw.get("country") or raw.get("countries") or raw.get("data") or []
        return [x for x in inner if isinstance(x, dict)]
    raise ValueError(f"unsupported WDI directory JSON structure: {path.name}")


def read_wdi_directory(path: Path) -> dict[str, dict]:
    """Read a WDI country directory (API WBC JSON, zipped WBC JSON, or CSV)."""
    if not path.is_file():
        raise FileNotFoundError(f"WDI directory not found: {path}")
    entries = _read_directory_entries(path)

    out: dict[str, dict] = {}
    for item in entries:
        region = item.get("region")
        if isinstance(region, dict):
            if str(region.get("id", "")).strip().upper() == "NA":
                continue
        elif str(region or "").strip().upper() == "NA":
            continue
        code = ""
        for key in ("id", "wb_code", "code", "wb_id"):
            if str(item.get(key, "")).strip():
                code = str(item.get(key)).strip()
                break
        if not code:
            continue
        name = ""
        for key in ("name", "name_en", "country", "country_name"):
            if str(item.get(key, "")).strip():
                name = str(item.get(key)).strip()
                break
        iso3 = ""
        for key in ("iso3", "iso3_code", "iso_alpha3"):
            if str(item.get(key, "")).strip():
                iso3 = str(item.get(key)).strip()
                break
        iso2 = ""
        for key in ("iso2Code", "iso2", "iso2_code", "iso2code"):
            if str(item.get(key, "")).strip():
                iso2 = str(item.get(key)).strip()
                break
        if not iso3 and iso2:
            iso3 = _iso2_to_iso3(iso2)
        out[code] = {"name": name, "iso3": iso3}
    if not out:
        raise ValueError(f"no country entries found in WDI directory {path.name}")
    return out


def dedupe_entities(df: pd.DataFrame) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for _, row in df.iterrows():
        key = str(row["entity_key"]).strip()
        rec = out.setdefault(key, {c: "" for c in IDENTITY_COLUMNS[1:]})
        for col in IDENTITY_COLUMNS[1:]:
            value = str(row[col]).strip()
            if not value:
                continue
            if rec[col] and rec[col] != value:
                raise ValueError(
                    f"conflicting {col} for entity_key {key!r}: {rec[col]!r} vs {value!r}")
            rec[col] = value
    return out


def build_catalog(args: argparse.Namespace) -> pd.DataFrame:
    inputs = list(args.wide) + list(args.coverage)
    if args.wdi_clean is not None:
        inputs.append(args.wdi_clean)
    if args.wdi_directory is not None:
        inputs.append(args.wdi_directory)
    if not (args.wide or args.coverage):
        raise ValueError("provide at least one --wide or --coverage table")
    for p in inputs:
        if not Path(p).is_file():
            raise FileNotFoundError(f"input not found: {p}")

    frames = [read_identity_source(Path(p)) for p in list(args.wide) + list(args.coverage)]
    combined = pd.concat(frames, ignore_index=True)
    entities = dedupe_entities(combined)

    clean_codes: set[str] = set()
    clean_info: dict[str, dict] = {}
    if args.wdi_clean is not None:
        clean_codes, clean_info = read_wdi_clean_identity(args.wdi_clean)
    directory: dict[str, dict] = {}
    if args.wdi_directory is not None:
        directory = read_wdi_directory(args.wdi_directory)

    known_codes = set(clean_codes) | set(directory.keys())
    iso3_to_codes: dict[str, set[str]] = {}
    for code in known_codes:
        iso = ""
        if code in clean_info:
            iso = clean_info[code].get("iso3", "")
        if not iso and code in directory:
            iso = directory[code].get("iso3", "")
        if iso:
            iso3_to_codes.setdefault(iso.upper(), set()).add(code)

    for key, rec in entities.items():
        wb = rec["wb_code"]
        if not wb:
            if key in known_codes:
                wb = key
            elif rec["iso3"]:
                candidates = iso3_to_codes.get(rec["iso3"].upper(), set())
                if len(candidates) == 1:
                    wb = next(iter(candidates))
        rec["wb_code"] = wb
        if wb and wb in clean_info:
            if not rec["iso3"]:
                rec["iso3"] = clean_info[wb].get("iso3", "")
            if not rec["name_en"]:
                rec["name_en"] = clean_info[wb].get("name", "")
        if wb and wb in directory:
            if not rec["iso3"] and directory[wb].get("iso3"):
                rec["iso3"] = directory[wb]["iso3"]
            if not rec["name_en"]:
                rec["name_en"] = directory[wb].get("name", "")

    label_fills = {"name_en": 0, "iso3": 0, "preserved_nonempty": 0}
    if getattr(args, "fill_statistical_labels", False):
        for key, labels in APPROVED_STATISTICAL_LABELS.items():
            rec = entities.get(key)
            if rec is None:
                continue
            for field in ("iso3", "name_en"):
                value = labels.get(field, "")
                if not value:
                    continue
                existing = str(rec.get(field, "") or "").strip()
                if existing:
                    # Never overwrite an existing non-empty label, even if it differs.
                    if existing != value:
                        label_fills["preserved_nonempty"] += 1
                    continue
                rec[field] = value
                label_fills[field] += 1

    catalog = pd.DataFrame([
        {"entity_key": key, **rec} for key, rec in sorted(entities.items())
    ], columns=IDENTITY_COLUMNS)
    if len(catalog) == 0:
        raise ValueError("no entities extracted")
    if catalog["entity_key"].duplicated().any():
        raise ValueError("internal dedupe error: duplicate entity_key")
    catalog.attrs["label_fills"] = label_fills
    return catalog


def main(argv=None) -> int:
    args = parse_args(argv)
    try:
        out_path = cc.validate_report_path(args.out)
        inputs = [Path(p).expanduser().resolve()
                  for p in list(args.wide) + list(args.coverage)
                  + ([args.wdi_clean] if args.wdi_clean else [])
                  + ([args.wdi_directory] if args.wdi_directory else [])]
        for p in inputs:
            if out_path == p:
                raise ValueError(f"output path equals input path: {out_path}")
        if out_path.exists() and out_path.is_dir():
            raise ValueError(f"output path is a directory: {out_path}")
        catalog = build_catalog(args)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        catalog.to_csv(out_path, index=False, encoding="utf-8-sig")
        mapped = int(catalog["wb_code"].astype(str).str.strip().ne("").sum())
        print(
            f"catalog built: entities={len(catalog)} wb_code_mapped={mapped} "
            f"entities_without_wb_code={len(catalog) - mapped}")
        if args.fill_statistical_labels:
            fills = catalog.attrs.get("label_fills", {})
            print(
                "statistical labels filled: "
                f"name_en={fills.get('name_en', 0)} iso3={fills.get('iso3', 0)} "
                f"preserved_nonempty={fills.get('preserved_nonempty', 0)}")
        return 0
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
