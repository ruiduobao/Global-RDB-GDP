#!/usr/bin/env python3
"""Download the archived-vintage WDI, Eurostat national-accounts and M49 inputs.

Real public endpoints and expected snapshot hashes are pinned below. A changed
upstream vintage fails integrity verification instead of silently changing the
clean tables. Use a fresh working directory outside the repository. No existing
file is overwritten and no downloaded payload is executed.

Usage: python -I -B download_national.py --base WORK
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

REPO = Path(__file__).resolve().parents[2]
UA = {"User-Agent": "public-gdp-code-reproduction/1.0"}
EXPECTED = [
  {
    "source_id": "EUROSTAT_nama_10_a10",
    "filename": "data.json",
    "url": "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/nama_10_a10?lang=EN",
    "bytes": 14167227,
    "sha256": "861ded979bd44986f99dbc6e91865e6068f511e10075228008ec973fcdc786d1",
    "vintage": "Eurostat API updated 2026-12-09T23:00:00+0100; dataset nama_10_a10",
    "license": "CC BY 4.0 (Eurostat reuse policy, Commission Decision 2011/833/EU)"
  },
  {
    "source_id": "EUROSTAT_nama_10_gdp",
    "filename": "data.json",
    "url": "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/nama_10_gdp?lang=EN",
    "bytes": 18639938,
    "sha256": "6f455ad6ac09c482b2cdc5d35271f546a6de050f0d6e208a71056249bc6e9022",
    "vintage": "Eurostat API updated 2026-12-09T23:00:00+0100; dataset nama_10_gdp",
    "license": "CC BY 4.0 (Eurostat reuse policy, Commission Decision 2011/833/EU)"
  },
  {
    "source_id": "REF_UNSD_M49",
    "filename": "overview.html",
    "url": "https://unstats.un.org/unsd/methodology/m49/overview/",
    "bytes": 1721575,
    "sha256": "b9048114f6e7f2abda83bf03d4263c9d7cd1bd7230e3d0461025ee7839a7a1fb",
    "vintage": "UNSD M49 overview page accessed 2026-12-15",
    "license": "UN Terms of Use (reference mapping only)"
  },
  {
    "source_id": "WDI_NV.AGR.TOTL.CN",
    "filename": "data.json",
    "url": "https://api.worldbank.org/v2/country/all/indicator/NV.AGR.TOTL.CN?format=json&date=1992:2026&per_page=20000&source=2",
    "bytes": 2255994,
    "sha256": "550572cdb7fe2f149d2da22da24b8e17db3ee2da83524b3ded91d19a50017d94",
    "vintage": "2026-11-11 (WDI API lastupdated)",
    "license": "CC BY 4.0 (World Bank WDI)"
  },
  {
    "source_id": "WDI_NV.AGR.TOTL.KD",
    "filename": "data.json",
    "url": "https://api.worldbank.org/v2/country/all/indicator/NV.AGR.TOTL.KD?format=json&date=1992:2026&per_page=20000&source=2",
    "bytes": 2355513,
    "sha256": "482de5b45650172e7a09454a415b688630b7275ba002f2e82b7fefdc9674da0f",
    "vintage": "WDI API lastupdated 2026-11-11; sourceid 2",
    "license": "CC BY 4.0 (World Bank WDI)"
  },
  {
    "source_id": "WDI_NV.IND.MANF.CN",
    "filename": "data.json",
    "url": "https://api.worldbank.org/v2/country/all/indicator/NV.IND.MANF.CN?format=json&date=1992:2026&per_page=20000&source=2",
    "bytes": 2064472,
    "sha256": "9f3d07970969d6eef9e69ed733282d46a0dae9fac827a3d28ae535e6722eb1bc",
    "vintage": "WDI API lastupdated 2026-11-11; sourceid 2",
    "license": "CC BY 4.0 (World Bank WDI)"
  },
  {
    "source_id": "WDI_NV.IND.MANF.KD",
    "filename": "data.json",
    "url": "https://api.worldbank.org/v2/country/all/indicator/NV.IND.MANF.KD?format=json&date=1992:2026&per_page=20000&source=2",
    "bytes": 2156102,
    "sha256": "e07e3ffc2b20cb82393c4be1ce32807d1c77978bd6c3112f0cc0d7728dcfb5e8",
    "vintage": "WDI API lastupdated 2026-11-11; sourceid 2",
    "license": "CC BY 4.0 (World Bank WDI)"
  },
  {
    "source_id": "WDI_NV.IND.TOTL.CN",
    "filename": "data.json",
    "url": "https://api.worldbank.org/v2/country/all/indicator/NV.IND.TOTL.CN?format=json&date=1992:2026&per_page=20000&source=2",
    "bytes": 2250466,
    "sha256": "611055349ffe65e7fe4eee066d542b1f074abeae7878d17e5eed42f5fd30a6c5",
    "vintage": "2026-11-11 (WDI API lastupdated)",
    "license": "CC BY 4.0 (World Bank WDI)"
  },
  {
    "source_id": "WDI_NV.IND.TOTL.KD",
    "filename": "data.json",
    "url": "https://api.worldbank.org/v2/country/all/indicator/NV.IND.TOTL.KD?format=json&date=1992:2026&per_page=20000&source=2",
    "bytes": 2346136,
    "sha256": "a518d4d0cb4b66f2231f9fe189dc133b80fa35d4943d88b3b0900438fe60e13a",
    "vintage": "WDI API lastupdated 2026-11-11; sourceid 2",
    "license": "CC BY 4.0 (World Bank WDI)"
  },
  {
    "source_id": "WDI_NV.SRV.TOTL.CN",
    "filename": "data.json",
    "url": "https://api.worldbank.org/v2/country/all/indicator/NV.SRV.TOTL.CN?format=json&date=1992:2026&per_page=20000&source=2",
    "bytes": 2026033,
    "sha256": "8b69671006018f31e144ff573c79e04dc6e50abb9e8efcfa9671b2e803ce5716",
    "vintage": "2026-11-11 (WDI API lastupdated)",
    "license": "CC BY 4.0 (World Bank WDI)"
  },
  {
    "source_id": "WDI_NV.SRV.TOTL.KD",
    "filename": "data.json",
    "url": "https://api.worldbank.org/v2/country/all/indicator/NV.SRV.TOTL.KD?format=json&date=1992:2026&per_page=20000&source=2",
    "bytes": 2118582,
    "sha256": "d7b086596b199e0477ff2807334aa06064c37249d20f4fb78ad620700ca51001",
    "vintage": "WDI API lastupdated 2026-11-11; sourceid 2",
    "license": "CC BY 4.0 (World Bank WDI)"
  },
  {
    "source_id": "WDI_NY.GDP.MKTP.CN",
    "filename": "data.json",
    "url": "https://api.worldbank.org/v2/country/all/indicator/NY.GDP.MKTP.CN?format=json&date=1992:2026&per_page=20000&source=2",
    "bytes": 1870386,
    "sha256": "17f4cf539fc374448526b64ea54febdb56bf386694b9282ad208b2eaeb572d21",
    "vintage": "2026-11-11 (WDI API lastupdated)",
    "license": "CC BY 4.0 (World Bank WDI)"
  },
  {
    "source_id": "WDI_NY.GDP.MKTP.KD",
    "filename": "data.json",
    "url": "https://api.worldbank.org/v2/country/all/indicator/NY.GDP.MKTP.KD?format=json&date=1992:2026&per_page=20000&source=2",
    "bytes": 1969982,
    "sha256": "d9663490083c5865ff60d15cb65f7111743bd470ecd1ee5a9f5e2eb5f434feb1",
    "vintage": "2026-11-11 (WDI API lastupdated)",
    "license": "CC BY 4.0 (World Bank WDI)"
  },
  {
    "source_id": "WDI_NY.GDP.MKTP.PP.CD",
    "filename": "data.json",
    "url": "https://api.worldbank.org/v2/country/all/indicator/NY.GDP.MKTP.PP.CD?format=json&date=1992:2026&per_page=20000&source=2",
    "bytes": 2093882,
    "sha256": "52482d08b8fb8af543615e8987bb94b8df474d2a3b062913933e3e5661fb6320",
    "vintage": "WDI API lastupdated 2026-11-11; sourceid 2",
    "license": "CC BY 4.0 (World Bank WDI)"
  },
  {
    "source_id": "WDI_NY.GDP.MKTP.PP.KD",
    "filename": "data.json",
    "url": "https://api.worldbank.org/v2/country/all/indicator/NY.GDP.MKTP.PP.KD?format=json&date=1992:2026&per_page=20000&source=2",
    "bytes": 2147737,
    "sha256": "fbdf1ceb26665051db09685217b4bcb8b79e2f25a0d31e03daedb689606858fd",
    "vintage": "2026-11-11 (WDI API lastupdated)",
    "license": "CC BY 4.0 (World Bank WDI)"
  },
  {
    "source_id": "WDI_NY.GDP.PCAP.CD",
    "filename": "data.json",
    "url": "https://api.worldbank.org/v2/country/all/indicator/NY.GDP.PCAP.CD?format=json&date=1992:2026&per_page=20000&source=2",
    "bytes": 2016941,
    "sha256": "9283fedf3c77b3ef13ff6b9d09204e47ef4102e01c7a1902c9f7c46a9f41ca36",
    "vintage": "WDI API lastupdated 2026-11-11; sourceid 2",
    "license": "CC BY 4.0 (World Bank WDI)"
  },
  {
    "source_id": "WDI_NY.GDP.PCAP.KD",
    "filename": "data.json",
    "url": "https://api.worldbank.org/v2/country/all/indicator/NY.GDP.PCAP.KD?format=json&date=1992:2026&per_page=20000&source=2",
    "bytes": 2069889,
    "sha256": "145032fed94c90158bb1b369b7ef3c1912dc9b17a5ab1093b9c02d03b9f64e43",
    "vintage": "WDI API lastupdated 2026-11-11; sourceid 2",
    "license": "CC BY 4.0 (World Bank WDI)"
  },
  {
    "source_id": "WDI_NY.GDP.PCAP.PP.CD",
    "filename": "data.json",
    "url": "https://api.worldbank.org/v2/country/all/indicator/NY.GDP.PCAP.PP.CD?format=json&date=1992:2026&per_page=20000&source=2",
    "bytes": 2193341,
    "sha256": "e3d0823f2afc1edbdfc775b169621169e67b9728ea67235e9853f6345d234d4f",
    "vintage": "WDI API lastupdated 2026-11-11; sourceid 2",
    "license": "CC BY 4.0 (World Bank WDI)"
  },
  {
    "source_id": "WDI_NY.GDP.PCAP.PP.KD",
    "filename": "data.json",
    "url": "https://api.worldbank.org/v2/country/all/indicator/NY.GDP.PCAP.PP.KD?format=json&date=1992:2026&per_page=20000&source=2",
    "bytes": 2247031,
    "sha256": "d035201713c7656ccc6d7fce705efd134003fa807afe4ed1a25a1cb0f6ea6297",
    "vintage": "WDI API lastupdated 2026-11-11; sourceid 2",
    "license": "CC BY 4.0 (World Bank WDI)"
  },
  {
    "source_id": "WDI_WBC",
    "filename": "data.json",
    "url": "https://api.worldbank.org/v2/country?format=json&per_page=400",
    "bytes": 113954,
    "sha256": "c9acf3932785191a649cbc04c3056af4cf64a236e5c3b49d49be25ddb0440bce",
    "vintage": "World Bank country directory snapshot",
    "license": "CC BY 4.0 (World Bank WDI)"
  }
]


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fetch(url: str, retries: int = 4) -> bytes:
    last = None
    for attempt in range(retries):
        try:
            response = requests.get(url, headers=UA, timeout=(30, 300))
            response.raise_for_status()
            return response.content
        except Exception as exc:
            last = exc
            if attempt + 1 < retries:
                time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"download failed: {url}: {last}")


def acquire(base: Path) -> list[dict]:
    if base == REPO or REPO in base.parents:
        raise ValueError("working directory must be outside the repository")
    records = []
    for item in EXPECTED:
        folder = base / "downloads" / item["source_id"]
        target = folder / item["filename"]
        if target.exists():
            data = target.read_bytes()
            retrieved = "existing-verified"
        else:
            sid = item["source_id"]
            if folder.exists() and any(folder.iterdir()):
                raise RuntimeError(f"refusing non-empty input directory: {sid}")
            data = fetch(item["url"])
            retrieved = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            got_hash = sha256_bytes(data)
            if len(data) != item["bytes"] or got_hash != item["sha256"]:
                raise RuntimeError(f"snapshot mismatch for {sid}: received {len(data)} bytes, sha256 {got_hash}")
            folder.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        if len(data) != item["bytes"] or sha256_bytes(data) != item["sha256"]:
            raise RuntimeError(f"snapshot verification failed: {target.name}")
        records.append({
            "source_id": item["source_id"], "filename": item["filename"], "url": item["url"],
            "retrieved_utc": retrieved, "bytes": len(data), "sha256": item["sha256"],
            "vintage": item["vintage"], "license": item["license"],
        })
    out = base / "manifests"
    out.mkdir(parents=True, exist_ok=True)
    fields = ["source_id", "filename", "url", "retrieved_utc", "bytes", "sha256", "vintage", "license"]
    with (out / "downloads.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(records)
    return records


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True, type=Path)
    args = parser.parse_args()
    records = acquire(args.base.resolve())
    print(f"verified {len(records)} archived-vintage inputs")
    return 0


if __name__ == "__main__":
    sys.exit(main())
