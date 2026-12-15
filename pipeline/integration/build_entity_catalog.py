#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build the fixed economy denominator catalog for the GDP panel release.

Base denominator = World Bank 217-economy directory (non-aggregate rows)
                 + UN 2024 roster entities (numeric M49/UN codes)
                 + a small explicitly marked known-economy supplement (TWN).

The catalog is an input reference for build_release.py. It does not invent
values; it only defines the entity universe for missingness accounting.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
import unicodedata
from pathlib import Path

# Allow running with `python -I script.py`
sys.path.insert(0, str(Path(__file__).resolve().parent))


def sha256_file(path: Path, chunk_size: int = 8 * 1024 * 1024) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            b = f.read(chunk_size)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def norm_name(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()
    return s


def build_catalog(wb_path: Path, un_path: Path, out_csv: Path, meta_json: Path) -> None:
    wb_raw = json.loads(wb_path.read_text(encoding="utf-8"))
    wb_rows = wb_raw[1] if isinstance(wb_raw, list) and len(wb_raw) > 1 else wb_raw
    wb_econ = [r for r in wb_rows if (r.get("region") or {}).get("id") != "NA"]
    if len(wb_econ) != 217:
        raise RuntimeError(f"World Bank non-aggregate directory is {len(wb_econ)}, expected 217")

    # iso3 -> entity dict
    entities: dict[str, dict] = {}
    by_iso3: dict[str, str] = {}
    non_iso_source_codes = {"CHI", "XKX"}
    for r in wb_econ:
        code = str(r["id"]).strip().upper()
        ek = code
        is_iso = code not in non_iso_source_codes
        note = ("World Bank API country directory; region.id != NA" if is_iso else
                f"World Bank source-specific code {code}; not an official ISO3 assignment; retained searchable in entity_key and wb_code, iso3 left blank")
        if code == "TZA":
            note += "; WB whole-country Tanzania support; UN:835 (mainland) and UN:836 (Zanzibar) are separate statistical-scope entities, not directly additive/mergeable with TZA"
        entities[ek] = {
            "entity_key": ek,
            "iso3": code if is_iso else "",
            "wb_code": code,
            "un_code": "",
            "name_en": str(r.get("name", "")).strip(),
            "in_wb217": 1,
            "in_un_roster": 0,
            "entity_origin": "world_bank_217",
            "note": note,
        }
        by_iso3[code] = ek

    un_rows = list(csv.DictReader(un_path.open(encoding="utf-8-sig")))
    if len(un_rows) != 212:
        # Keep going but record the actual number in metadata.
        print(f"WARNING: UN roster has {len(un_rows)} rows (expected 212 in 2024 roster extract)", file=sys.stderr)

    try:
        import pycountry  # type: ignore
    except Exception:
        pycountry = None

    manual_iso = {"412": "XKX"}  # Kosovo WB-specific code (not an official ISO3 claim)
    un_only = 0
    # UN roster entries whose coverage differs from the World Bank whole-country
    # TZA support: keep explicit and separate, never silently merge into TZA.
    un_separate = {
        "835": ("UN:835", "Support note: UN roster lists U.R. of Tanzania: Mainland; "
                          "this differs from World Bank whole-country TZA support. Kept as a separate explicit entity to avoid silent merging/double counting."),
        "836": ("UN:836", "UN roster lists Zanzibar; separate from mainland/UN:835 and WB TZA; kept explicit to avoid double counting."),
    }
    for r in un_rows:
        code = str(r.get("CountryID", "")).strip().zfill(3)
        un_name = str(r.get("Country", "")).strip()
        if code in un_separate:
            ek, note = un_separate[code]
            entities[ek] = {
                "entity_key": ek,
                "iso3": "",
                "wb_code": "",
                "un_code": code,
                "name_en": un_name or ek,
                "in_wb217": 0,
                "in_un_roster": 1,
                "entity_origin": "un_roster_only",
                "note": note,
            }
            un_only += 1
            continue
        iso = manual_iso.get(code)
        if not iso and pycountry is not None:
            c = pycountry.countries.get(numeric=code)
            if c is not None:
                iso = getattr(c, "alpha_3", None)
        if not iso:
            raise RuntimeError(f"Cannot map UN CountryID {code} ({un_name}) to ISO3")
        if iso in by_iso3:
            entities[by_iso3[iso]]["in_un_roster"] = 1
            entities[by_iso3[iso]]["un_code"] = code
        else:
            ek = iso
            entities[ek] = {
                "entity_key": ek,
                "iso3": iso,
                "wb_code": "",
                "un_code": code,
                "name_en": un_name,
                "in_wb217": 0,
                "in_un_roster": 1,
                "entity_origin": "un_roster_only",
                "note": "UN roster entity not present in World Bank 217 directory extract",
            }
            by_iso3[iso] = ek
            un_only += 1

    # Explicit known-economy supplement (Taiwan is a common GDP economy but is
    # absent from the WB API country directory and from the UN member roster).
    # `by_iso3` currently includes non-ISO source codes too; check catalog keys.
    if "TWN" not in entities:
        entities["TWN"] = {
            "entity_key": "TWN",
            "iso3": "TWN",
            "wb_code": "",
            "un_code": "",
            "name_en": "Taiwan",
            "in_wb217": 0,
            "in_un_roster": 0,
            "entity_origin": "known_supplement",
            "note": "Known economy supplement; not in WB 217 API directory or UN roster; kept explicit for rework review",
        }

    rows = sorted(entities.values(), key=lambda x: x["entity_key"])
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    with out_csv.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    meta = {
        "source_files": [
            {"path": str(wb_path), "sha256": sha256_file(wb_path), "bytes": wb_path.stat().st_size},
            {"path": str(un_path), "sha256": sha256_file(un_path), "bytes": un_path.stat().st_size},
        ],
        "non_iso_world_bank_source_codes": ["CHI", "XKX"],
        "un_roster_support_note": "UN:835 (mainland Tanzania) and UN:836 (Zanzibar) kept explicitly separate; not silently merged into World Bank whole-country TZA.",
        "counts": {
            "world_bank_non_aggregate_217": len(wb_econ),
            "un_roster_rows": len(un_rows),
            "un_only_entities": un_only,
            "known_supplements": 1 if "TWN" in entities else 0,
            "total_denominator_entities": len(rows),
        },
        "output": {"path": str(out_csv), "sha256": sha256_file(out_csv), "bytes": out_csv.stat().st_size},
        "rule": "Union of WB217 economies, UN 2024 roster entities (mapped by UN numeric code), and explicit known-economy supplement TWN.",
    }
    meta_json.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(meta["counts"], ensure_ascii=False))


def main() -> int:
    here = Path(__file__).resolve()
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--wb-json", required=True,
                    help="User-obtained World Bank country directory JSON (not bundled)")
    ap.add_argument("--un-roster", required=True,
                    help="User-obtained UN roster CSV with CountryID/Country columns (not bundled)")
    ap.add_argument("--out", default=str(Path.cwd() / "entity_catalog.csv"))
    ap.add_argument("--meta", default=str(Path.cwd() / "entity_catalog_sources.json"))
    args = ap.parse_args()
    build_catalog(Path(args.wb_json), Path(args.un_roster), Path(args.out), Path(args.meta))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
