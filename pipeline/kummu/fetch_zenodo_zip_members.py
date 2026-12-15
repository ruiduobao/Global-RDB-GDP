#!/usr/bin/env python3
"""Fetch selected members of a remote ZIP archive using HTTP Range requests.

Only compressed member bytes are downloaded (one fresh directory per member).
No downloaded code is executed. Intended to run with `python -I`.

Usage:
  python -I fetch_zenodo_zip_members.py --record-json record.json \
      --zip-url https://zenodo.org/api/records/<id>/files/<name>/content \
      --downloads-dir <dir> --select "member1" "member2" ...
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests

EOF_SIG = b"PK\x05\x06"
CD_SIG = b"PK\x01\x02"
LOCAL_SIG = b"PK\x03\x04"


UA = {"User-Agent": "public-gdp-code-reproduction/1.0"}
REPO = Path(__file__).resolve().parents[2]


def range_get(url: str, start: int, end: int, timeout: int = 300) -> bytes:
    """Download one inclusive byte range from the public Zenodo endpoint."""
    response = requests.get(url, headers={**UA, "Range": f"bytes={start}-{end}"}, timeout=timeout)
    response.raise_for_status()
    if response.status_code != 206:
        raise RuntimeError(f"Range request did not return 206 for {start}-{end}")
    data = response.content
    if len(data) != end - start + 1:
        raise RuntimeError(f"Short range read: {len(data)} != {end - start + 1}")
    return data


def content_length(url: str) -> int:
    response = requests.head(url, headers=UA, allow_redirects=True, timeout=120)
    response.raise_for_status()
    value = response.headers.get("Content-Length")
    if value is None:
        raise RuntimeError("No content-length header returned")
    return int(value)


def fetch_central_directory(url: str, total_size: int) -> list[dict]:
    tail_n = min(100_000, total_size)
    tail = range_get(url, total_size - tail_n, total_size - 1)
    pos = tail.rfind(EOF_SIG)
    if pos < 0:
        raise RuntimeError("EOCD signature not found in ZIP tail")
    sig, disk, cd_disk, n_disk, n_total, cd_size, cd_off, clen = struct.unpack_from("<4s4H2IH", tail, pos)
    if cd_off == 0xFFFFFFFF or cd_size == 0xFFFFFFFF or n_total == 0xFFFF:
        raise RuntimeError("ZIP64 archive is not supported by this helper")
    cd = range_get(url, cd_off, cd_off + cd_size - 1)
    entries: list[dict] = []
    off = 0
    while off + 46 <= len(cd) and cd[off:off + 4] == CD_SIG:
        f = struct.unpack_from("<4s6H3I5H2I", cd, off)
        nlen, elen, clen = f[10], f[11], f[12]
        name = cd[off + 46:off + 46 + nlen].decode("utf-8", "replace")
        entries.append({
            "name": name,
            "flags": f[3],
            "compression_method": f[4],
            "crc32": f"0x{f[7]:08x}",
            "compressed_size": f[8],
            "uncompressed_size": f[9],
            "local_header_offset": f[16],
        })
        off += 46 + nlen + elen + clen
    if len(entries) != n_total:
        raise RuntimeError(f"Parsed {len(entries)} central entries, EOCD reports {n_total}")
    return entries


def safe_slug(name: str) -> str:
    return (
        name.replace("code_input_data/", "")
        .replace("/", "__")
        .replace(" ", "_")
        .replace(",", "_")
        .replace("@", "_at_")
    )


def fetch_one(url: str, entry: dict, downloads_dir: Path) -> dict:
    slug = safe_slug(entry["name"])
    out_dir = downloads_dir / f"z18429133_zip__{slug}"
    out_dir.mkdir(parents=True, exist_ok=True)
    meta_path = out_dir / "download_meta.json"
    payload_path = out_dir / "member.deflate.bin"

    if meta_path.exists() and payload_path.exists():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        h = hashlib.sha256(payload_path.read_bytes()).hexdigest()
        if h == meta.get("compressed_sha256") and payload_path.stat().st_size == entry["compressed_size"]:
            meta["reused_existing"] = True
            return meta

    # Local header: fixed 30 bytes + variable name/extra lengths.
    lh = range_get(url, entry["local_header_offset"], entry["local_header_offset"] + 4095)
    if lh[:4] != LOCAL_SIG:
        raise RuntimeError(f"Bad local header signature for {entry['name']}")
    _, _, _, _, _, _, _, _, _, nlen, elen = struct.unpack_from("<4s5H3I2H", lh, 0)
    data_start = entry["local_header_offset"] + 30 + nlen + elen
    data_end = data_start + entry["compressed_size"] - 1
    if entry["compressed_size"] == 0:
        data = b""
    else:
        data = range_get(url, data_start, data_end)
    if len(data) != entry["compressed_size"]:
        raise RuntimeError(f"Short read for {entry['name']}: {len(data)} != {entry['compressed_size']}")
    payload_path.write_bytes(data)
    meta = {
        "source_url": url,
        "zip_member": entry["name"],
        "compression_method": entry["compression_method"],
        "flags": entry["flags"],
        "crc32": entry["crc32"],
        "compressed_size": entry["compressed_size"],
        "uncompressed_size": entry["uncompressed_size"],
        "local_header_offset": entry["local_header_offset"],
        "data_start": data_start,
        "data_end": data_end,
        "compressed_sha256": hashlib.sha256(data).hexdigest(),
        "payload_file": payload_path.name,
        "fetched_at_unix": int(time.time()),
        "reused_existing": False,
    }
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return meta


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--record-json", required=True)
    ap.add_argument("--zip-url", required=True)
    ap.add_argument("--downloads-dir", required=True)
    ap.add_argument("--select", nargs="+", required=True,
                    help="Exact ZIP member names or basename suffixes to select")
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args()

    record = json.loads(Path(args.record_json).read_text(encoding="utf-8"))
    del record  # documentation: caller passed the Zenodo API record JSON
    downloads_dir = Path(args.downloads_dir).resolve()
    if downloads_dir == REPO or REPO in downloads_dir.parents:
        raise ValueError("downloads directory must be outside the repository")
    download_dir = downloads_dir / "_zip_control"
    download_dir.mkdir(parents=True, exist_ok=True)
    total_size = content_length(args.zip_url)
    entries = fetch_central_directory(args.zip_url, total_size)
    print(f"ZIP size={total_size}, central entries={len(entries)}", file=sys.stderr)

    selected: list[dict] = []
    for sel in args.select:
        matches = [e for e in entries if e["name"] == sel or e["name"].endswith("/" + sel) or e["name"].endswith(sel)]
        if not matches:
            raise SystemExit(f"No ZIP member matched selection: {sel}")
        selected.extend(matches)
    # de-duplicate, keep order
    seen = set()
    todo = []
    for e in selected:
        if e["name"] not in seen and not e["name"].startswith("__MACOSX/") and not e["name"].endswith("/"):
            seen.add(e["name"])
            todo.append(e)

    results = []
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as ex:
        futs = {ex.submit(fetch_one, args.zip_url, e, downloads_dir): e for e in todo}
        for fut in as_completed(futs):
            e = futs[fut]
            try:
                meta = fut.result()
                results.append(meta)
                print(
                    f"OK {meta['compressed_size']:>10} compressed / {meta['uncompressed_size']:>10} bytes "
                    f"sha256={meta['compressed_sha256'][:16]}... {meta['zip_member']}",
                    file=sys.stderr,
                )
            except Exception as exc:  # noqa: BLE001
                print(f"FAIL {e['name']}: {exc}", file=sys.stderr)
                raise
    print(f"Fetched {len(results)} members", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
