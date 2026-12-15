#!/usr/bin/env python3
"""Download Kummu v4 tabulated GDP files with Zenodo MD5 verification.

The four CSVs are the only files needed for the main clean table. Selected
members of code_input_data.zip (GADM level-1 workbook and DOSE v2.11 auxiliary)
are fetched separately by fetch_zenodo_zip_members.py and unpacked by
extract_zenodo_zip_members.py, both of which verify archive metadata and CRC.
Usage: python -I -B download_kummu.py --base WORK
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
RECORD_URL = "https://zenodo.org/api/records/18429133"
ASSETS = [
  {
    "filename": "tabulated_adm0_gdp_perCapita.csv",
    "md5": "ff5e969ede4221b2d83beceed1e5a9b3",
    "url": "https://zenodo.org/api/records/18429133/files/tabulated_adm0_gdp_perCapita.csv/content"
  },
  {
    "filename": "tabulated_adm1_gdp_perCapita.csv",
    "md5": "8d0db1a5bba09c6a92aa62696a57d439",
    "url": "https://zenodo.org/api/records/18429133/files/tabulated_adm1_gdp_perCapita.csv/content"
  },
  {
    "filename": "tabulated_adm2_gdp_perCapita.csv",
    "md5": "6b3e546ca7d3ca2f742e50125b6fcc21",
    "url": "https://zenodo.org/api/records/18429133/files/tabulated_adm2_gdp_perCapita.csv/content"
  },
  {
    "filename": "adm1_metaData.csv",
    "md5": "029e7ca0e20036447533b5992a990ca7",
    "url": "https://zenodo.org/api/records/18429133/files/adm1_metaData.csv/content"
  }
]


def md5sum(path: Path) -> str:
    digest = hashlib.md5()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def sha256sum(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def get_bytes(url: str, retries: int = 4) -> bytes:
    last = None
    for attempt in range(retries):
        try:
            response = requests.get(url, headers=HEADERS, timeout=(30, 300))
            response.raise_for_status()
            return response.content
        except Exception as exc:
            last = exc
            if attempt + 1 < retries:
                time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"download failed: {url}: {last}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True, type=Path)
    args = parser.parse_args()
    base = args.base.resolve()
    if base == REPO or REPO in base.parents:
        raise ValueError("working directory must be outside the repository")
    downloads = base / "downloads"
    downloads.mkdir(parents=True, exist_ok=True)
    record_path = downloads / "zenodo_18429133_full.json"
    if not record_path.exists():
        record_path.write_bytes(get_bytes(RECORD_URL))
    record = json.loads(record_path.read_text(encoding="utf-8"))
    files = {entry["key"]: entry for entry in record.get("files", [])}
    records = []
    for asset in ASSETS:
        filename = asset["filename"]
        slug = "z18429133_" + filename.replace(".csv", "")
        folder = downloads / slug
        target = folder / filename
        if not target.exists():
            if folder.exists() and any(folder.iterdir()):
                raise RuntimeError(f"refusing non-empty input directory: {slug}")
            data = get_bytes(asset["url"])
            folder.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        got_md5 = md5sum(target)
        expected_md5 = asset["md5"]
        if got_md5 != expected_md5:
            raise RuntimeError(f"MD5 mismatch for {filename}: {got_md5} != {expected_md5}")
        remote = files.get(filename, {}).get("checksum", "")
        if remote and remote != "md5:" + got_md5:
            raise RuntimeError(f"Zenodo metadata checksum mismatch for {filename}")
        meta = {"source_url": asset["url"], "record_id": "18429133", "file": filename,
                "bytes": target.stat().st_size, "md5": got_md5, "expected_md5": asset["md5"],
                "sha256": sha256sum(target)}
        (folder / "download_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        records.append(meta)
    out = base / "manifests"
    out.mkdir(parents=True, exist_ok=True)
    (out / "kummu_downloads.json").write_text(json.dumps(records, indent=2), encoding="utf-8")
    print(f"verified {len(records)} Kummu v4 tables")
    return 0


if __name__ == "__main__":
    sys.exit(main())
