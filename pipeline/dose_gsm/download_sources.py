#!/usr/bin/env python3
"""Fetch the public DOSE v2.18 and GSM-GDP v1.0 inputs with size/MD5 checks.

Only the two upstream data files, their Zenodo metadata and the GID attribute
archive are downloaded. No model code, PDFs or earlier versions are fetched,
and no downloaded bytes are imported or executed. Each item gets its own
fresh directory under WORK/downloads; verified existing files are reused.
Usage: python -I -B download_sources.py --base WORK
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

import requests

REPO = Path(__file__).resolve().parents[2]
HEADERS = {"User-Agent": "public-gdp-code-reproduction/1.0"}
ITEMS = [
  {
    "slug": "dose_zenodo_24525752",
    "url": "https://zenodo.org/api/records/24525752",
    "filename": "record.json",
    "kind": "metadata"
  },
  {
    "slug": "dose_v2.18_csv",
    "url": "https://zenodo.org/api/records/24525752/files/DOSE_V2.18.csv/content",
    "filename": "DOSE_V2.18.csv",
    "kind": "data",
    "bytes": 21617656,
    "md5": "92a9d8bd5f5a4c077a92b04dfdca5004"
  },
  {
    "slug": "gsm_zenodo_25039427",
    "url": "https://zenodo.org/api/records/25039427",
    "filename": "record.json",
    "kind": "metadata"
  },
  {
    "slug": "gsm_v1.0_xlsx",
    "url": "https://zenodo.org/api/records/25039427/files/GSM_GDP_2001_2025.xlsx/content",
    "filename": "GSM_GDP_2001_2025.xlsx",
    "kind": "data",
    "bytes": 37078958,
    "md5": "1e1ee957e4ffbde8fc3a726092c683aa"
  },
  {
    "slug": "gsm_gid_shapfile_rar",
    "url": "https://zenodo.org/api/records/25039427/files/GID_shapfile.rar/content",
    "filename": "GID_shapfile.rar",
    "kind": "geometry_names",
    "bytes": 434250587,
    "md5": "adc1c0444e6d8c866ac15b8f0e4712d5"
  }
]


def digest(path: Path, name: str) -> str:
    h = hashlib.new(name)
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def verify(path: Path, item: dict) -> dict:
    slug = item["slug"]
    size = path.stat().st_size
    if item.get("bytes") is not None and size != item["bytes"]:
        raise RuntimeError(f"size mismatch for {slug}")
    md5 = digest(path, "md5")
    expected_md5 = item.get("md5")
    if expected_md5 is not None and md5 != expected_md5:
        raise RuntimeError(f"MD5 mismatch for {slug}")
    if item.get("kind") == "metadata":
        json.loads(path.read_text(encoding="utf-8"))
    return {"slug": slug, "filename": item["filename"], "bytes": size,
            "md5": md5, "sha256": digest(path, "sha256")}


def download_one(base: Path, item: dict) -> dict:
    slug = item["slug"]
    dest = base / "downloads" / slug
    target = dest / item["filename"]
    if target.exists():
        return verify(target, item)
    if dest.exists() and any(dest.iterdir()):
        raise RuntimeError(f"refusing non-empty download directory: {slug}")
    dest.mkdir(parents=True, exist_ok=True)
    part = dest / (item["filename"] + ".part")
    last = None
    for attempt in range(4):
        try:
            with requests.get(item["url"], headers=HEADERS, stream=True, timeout=(30, 180)) as response:
                response.raise_for_status()
                with part.open("wb") as handle:
                    for chunk in response.iter_content(1024 * 1024):
                        if chunk:
                            handle.write(chunk)
                meta = {"url": item["url"], "final_url": response.url, "http_status": response.status_code}
            last = None
            break
        except Exception as exc:
            last = exc
            if part.exists():
                part.unlink()
            if attempt < 3:
                time.sleep(3 * (attempt + 1))
    if last is not None:
        raise last
    checked = verify(part, item)
    part.replace(target)
    (dest / "download.json").write_text(
        json.dumps({**item, **checked, **meta}, ensure_ascii=False, indent=2), encoding="utf-8")
    return checked


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True, type=Path)
    args = parser.parse_args()
    base = args.base.resolve()
    if base == REPO or REPO in base.parents:
        raise ValueError("working directory must be outside the repository")
    records = [download_one(base, item) for item in ITEMS]
    out = base / "manifests"
    out.mkdir(parents=True, exist_ok=True)
    (out / "downloads.json").write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"verified {len(records)} DOSE/GSM inputs")
    return 0


if __name__ == "__main__":
    sys.exit(main())
