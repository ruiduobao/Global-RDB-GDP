#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Portable parser for U.S. BEA CAGDP1 county/state GDP batch ZIP.

Reads CAGDP1__ALL_AREAS_<start>_<end>.csv as untrusted data only. Keeps:
- state/DC totals (level 1, GeoFIPS xx000; excludes BEA regions 91xxx-98xxx)
- county-equivalent totals (level 2, five-digit GeoFIPS not ending 000)
- current-dollar GDP and real GDP chained to the base year stated in Unit
Drops line 2 (quantity index; not an amount) and records missing markers.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import zipfile
from pathlib import Path
from typing import Iterable

import pandas as pd

LINE_MAP = {
    "1": ("chained_2017", "USD_thousand_chained_2017", "Real GDP (chained 2017 US dollars)"),
    "3": ("current", "USD_thousand_current", "Current-dollar GDP"),
}
BASE_COLS = [
    "source", "entity_key", "geo_id", "geo_name", "iso3", "level", "parent_id",
    "year", "sector", "measure", "price", "unit", "value", "status",
    "source_geo_id", "value_origin", "is_estimate", "is_quantity_index",
    "source_table", "source_vintage", "source_file", "license", "redistribution",
    "source_url", "note",
]


def sha256_file(path: Path) -> str:
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def _year_columns(header: Iterable[str]) -> list[str]:
    ys = sorted({c.strip() for c in header if re.fullmatch(r"\d{4}", str(c).strip())})
    if not ys:
        raise ValueError("no four-digit year columns")
    return ys


def parse_cagdp1_zip(zip_path: Path) -> tuple[pd.DataFrame, dict]:
    zip_path = Path(zip_path)
    with zipfile.ZipFile(zip_path) as zf:
        members = [n for n in zf.namelist() if "ALL_AREAS" in n and n.endswith(".csv")]
        if len(members) != 1:
            raise ValueError(f"expected exactly one ALL_AREAS CSV, got {members}")
        member = members[0]
        raw_bytes = zf.read(member)
    rows = list(csv.DictReader(io.StringIO(raw_bytes.decode("cp1252"))))
    rows = [x for x in rows if x.get("GeoFIPS") and x.get("LineCode")]
    if not rows:
        raise ValueError("no CAGDP1 data rows")
    years = _year_columns(rows[0].keys())
    records = []
    suppressed: dict[str, int] = {}
    county_codes: set[str] = set()
    state_codes: set[str] = set()
    for x in rows:
        line = x["LineCode"].strip()
        if line not in LINE_MAP:
            continue
        gid = x["GeoFIPS"].strip().strip('"')
        if len(gid) != 5 or gid == "00000":
            continue
        if gid.endswith("000"):
            if gid.startswith(tuple(str(k) for k in range(91, 99))):
                continue
            level, parent = 1, ""
            state_codes.add(gid)
        else:
            level, parent = 2, "US_FIPS_" + gid[:2] + "000"
            county_codes.add(gid)
        price, unit, origin = LINE_MAP[line]
        name = x.get("GeoName", "").strip()
        for year_s in years:
            raw = str(x.get(year_s, "")).strip()
            if not raw or raw in ("(NA)", "(NM)"):
                if raw:
                    suppressed[raw] = suppressed.get(raw, 0) + 1
                continue
            if not re.fullmatch(r"-?\d+(?:\.\d+)?", raw):
                suppressed["other"] = suppressed.get("other", 0) + 1
                continue
            note = ""
            if gid.startswith("09"):
                if gid in {"09001", "09003", "09005", "09007", "09009", "09011", "09013", "09015"}:
                    note = "Connecticut legacy county; series ends 2023; do not sum with 2024+ planning-region rows"
                elif gid.startswith("091"):
                    note = "Connecticut planning region; series starts 2024; do not sum with legacy-county rows"
            records.append({
                "source": "US_BEA_REGIONAL", "entity_key": "USA", "geo_id": "US_FIPS_" + gid,
                "geo_name": name.rstrip("*").strip(), "iso3": "USA", "level": level,
                "parent_id": parent, "year": int(year_s), "sector": "TOTAL", "measure": "GDP",
                "price": price, "unit": unit, "value": float(raw), "status": "official_estimate",
                "source_geo_id": gid, "value_origin": origin, "is_estimate": True,
                "is_quantity_index": False, "source_table": "CAGDP1",
                "source_vintage": "Last updated 2026-12-02; new 2025, revised 2013-2024",
                "source_file": member,
                "license": "US public domain per BEA FAQ 147; cite Source: U.S. Bureau of Economic Analysis",
                "redistribution": "public_domain_with_citation_requested",
                "source_url": "https://apps.bea.gov/regional/zip/CAGDP1.zip", "note": note,
            })
    df = pd.DataFrame(records, columns=BASE_COLS)
    if df.empty:
        raise ValueError("no rows retained")
    key = ["geo_id", "year", "price", "measure", "sector"]
    if df.duplicated(key).any():
        raise ValueError("duplicate output key")
    meta = {
        "source": "US_BEA_REGIONAL", "table": "CAGDP1", "zip_sha256": sha256_file(zip_path),
        "zip_bytes": zip_path.stat().st_size, "member": member, "rows": len(df),
        "state_entries": len(state_codes), "county_entries": len(county_codes),
        "years": [int(df.year.min()), int(df.year.max())],
        "prices": sorted(df.price.unique().tolist()), "suppressed_or_missing_cells": suppressed,
        "quantity_index_excluded": "LineCode 2 is an index, not an amount",
    }
    return df, meta


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--zip", dest="zip_path", type=Path, required=True)
    p.add_argument("--out-dir", type=Path, required=True)
    p.add_argument("--expected-sha256")
    a = p.parse_args(argv)
    if a.expected_sha256:
        if sha256_file(a.zip_path) != a.expected_sha256:
            raise SystemExit("input SHA-256 mismatch")
    df, meta = parse_cagdp1_zip(a.zip_path)
    a.out_dir.mkdir(parents=True, exist_ok=True)
    df.to_parquet(a.out_dir / "bea_cagdp1_admin_gdp_total.parquet", index=False, compression="zstd")
    df.to_csv(a.out_dir / "bea_cagdp1_admin_gdp_total.csv", index=False)
    (a.out_dir / "metadata.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(meta, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
