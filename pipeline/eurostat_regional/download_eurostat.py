# -*- coding: utf-8 -*-
"""Download the two complete Eurostat regional datasets into isolated raw folders.

Run with Python isolated mode, for example:
    python -I -B download_eurostat.py --base WORK

No project files or local code are sent anywhere. Only HTTPS GET requests to the
Eurostat dissemination API are made. Each source gets its own new, empty folder.
The 2026-12-15 archived-vintage SHA-256 digests are pinned; a changed upstream
response is rejected rather than silently changing a later rebuild.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

REPO = Path(__file__).resolve().parents[2]
BASE = None
API = "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data"
DATASETS = {
    "nama_10r_3gdp": {
        "title": "Gross domestic product (GDP) at current market prices by NUTS 3 region",
        "doi": "10.2908/NAMA_10R_3GDP",
    },
    "nama_10r_3gva": {
        "title": "Gross value added at basic prices by NUTS 3 region",
        "doi": "10.2908/NAMA_10R_3GVA",
    },
}
SNAPSHOT_SHA256 = {
    "nama_10r_3gdp": "8584b2c144ad608be5f28e2fc028517ba7c583a6245ca65bdc87238f1e1cf491",
    "nama_10r_3gva": "a01eac8bdc9fa262095e4613589969c6d4088ba31e17df35f232c70839882720",
}


def download_one(dataset: str) -> dict:
    raw_dir = BASE / "data" / "raw" / dataset
    if raw_dir.exists() and any(raw_dir.iterdir()):
        raise RuntimeError(
            f"Source directory is not empty: {raw_dir}. "
            "A fresh download must use a new empty directory."
        )
    raw_dir.mkdir(parents=True, exist_ok=True)

    url = f"{API}/{dataset}"
    params = {"format": "JSON", "lang": "EN"}
    last_error = None
    for attempt in range(1, 4):
        try:
            response = requests.get(url, params=params, timeout=(30, 300))
            response.raise_for_status()
            content = response.content
            payload = json.loads(content.decode("utf-8"))
            if payload.get("class") != "dataset" or not payload.get("value"):
                raise ValueError("Response is not a populated JSON-stat dataset")
            if payload.get("id") != ["freq", "unit", "geo", "time"] and dataset.endswith("gdp"):
                raise ValueError(f"Unexpected GDP dimensions: {payload.get('id')}")
            if payload.get("id") != ["freq", "unit", "nace_r2", "geo", "time"] and dataset.endswith("gva"):
                raise ValueError(f"Unexpected GVA dimensions: {payload.get('id')}")
            digest = hashlib.sha256(content).hexdigest()
            if digest != SNAPSHOT_SHA256[dataset]:
                raise ValueError(f"Archived snapshot SHA-256 mismatch for {dataset}: {digest}")
            data_path = raw_dir / "data.json"
            with data_path.open("xb") as handle:
                handle.write(content)
            break
        except Exception as exc:  # retry transient network/server failures
            last_error = exc
            if attempt == 3:
                raise
            time.sleep(3 * attempt)
    else:
        raise RuntimeError(f"Download failed: {last_error}")

    years = sorted(payload["dimension"]["time"]["category"]["index"])
    geos = list(payload["dimension"]["geo"]["category"]["index"])
    return {
        "source_id": dataset,
        "dataset_code": dataset,
        "title": payload.get("label", DATASETS[dataset]["title"]),
        "doi": DATASETS[dataset]["doi"],
        "endpoint": url,
        "request_url": response.url,
        "data_file": f"data/raw/{dataset}/data.json",
        "bytes": len(content),
        "sha256": hashlib.sha256(content).hexdigest(),
        "downloaded_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "http_status": response.status_code,
        "source_updated": payload.get("updated", ""),
        "api_version": payload.get("version", ""),
        "observations": len(payload["value"]),
        "n_geo": len(geos),
        "year_min": years[0] if years else "",
        "year_max": years[-1] if years else "",
        "response_etag": response.headers.get("ETag", ""),
        "last_modified": response.headers.get("Last-Modified", ""),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dataset",
        action="append",
        choices=sorted(DATASETS),
        help="Download only the named dataset (repeatable). Default: both.",
    )
    parser.add_argument("--base", required=True, type=Path)
    args = parser.parse_args()
    global BASE
    BASE = args.base.resolve()
    if BASE == REPO or REPO in BASE.parents:
        raise ValueError("Working directory must be outside the code repository")
    selected = args.dataset or list(DATASETS)

    manifest = []
    for dataset in selected:
        print(f"Downloading {dataset} ...", flush=True)
        row = download_one(dataset)
        manifest.append(row)
        print(
            f"  {row['bytes']:,} bytes, {row['observations']:,} observations, "
            f"{row['year_min']}-{row['year_max']}, sha256={row['sha256']}",
            flush=True,
        )

    metadata_dir = BASE / "metadata"
    metadata_dir.mkdir(parents=True, exist_ok=True)
    if len(manifest) == len(DATASETS):
        json_path = metadata_dir / "source_manifest.json"
        csv_path = metadata_dir / "source_manifest.csv"
        json_path.write_text(
            json.dumps({"retrieved_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        "sources": manifest}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(manifest[0]))
            writer.writeheader()
            writer.writerows(manifest)
        print(f"Wrote manifest: {json_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
