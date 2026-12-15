#!/usr/bin/env python3
"""Decompress already-downloaded ZIP members, verify CRC32/size, write to extracted/.

Run with `python -I`. Reads only the compressed payload files produced by
fetch_zenodo_zip_members.py; never imports or executes their content.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import zlib
from pathlib import Path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads-dir", required=True)
    ap.add_argument("--extracted-dir", required=True)
    args = ap.parse_args()

    downloads = Path(args.downloads_dir).resolve()
    extracted = Path(args.extracted_dir).resolve()
    repo = Path(__file__).resolve().parents[2]
    for folder in (downloads, extracted):
        if folder == repo or repo in folder.parents:
            raise ValueError("working directories must be outside the repository")
    metas = sorted(downloads.glob("z18429133_zip__*/download_meta.json"))
    if not metas:
        raise SystemExit("No member download metadata found")
    n_ok = 0
    for meta_path in metas:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        payload = meta_path.parent / meta["payload_file"]
        raw_comp = payload.read_bytes()
        if len(raw_comp) != meta["compressed_size"]:
            raise RuntimeError(f"Compressed size mismatch: {meta['zip_member']}")
        if hashlib.sha256(raw_comp).hexdigest() != meta["compressed_sha256"]:
            raise RuntimeError(f"Compressed sha256 mismatch: {meta['zip_member']}")
        method = meta["compression_method"]
        if method == 8:
            data = zlib.decompress(raw_comp, -15)
        elif method == 0:
            data = raw_comp
        else:
            raise RuntimeError(f"Unsupported compression method {method}: {meta['zip_member']}")
        if len(data) != meta["uncompressed_size"]:
            raise RuntimeError(f"Uncompressed size mismatch: {meta['zip_member']}")
        crc = zlib.crc32(data) & 0xFFFFFFFF
        expected = int(meta["crc32"], 16)
        if crc != expected:
            raise RuntimeError(f"CRC32 mismatch: {meta['zip_member']} got {crc:08x} expected {expected:08x}")
        parts = meta["zip_member"].split("/")
        if any(part in ("", ".", "..") for part in parts) or "\\" in meta["zip_member"]:
            raise RuntimeError(f"Unsafe ZIP member path: {meta['zip_member']}")
        member_path = Path(*parts)
        out = extracted / member_path
        if extracted not in out.parents:
            raise RuntimeError(f"ZIP member escapes extracted directory: {meta['zip_member']}")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
        meta["uncompressed_sha256"] = hashlib.sha256(data).hexdigest()
        meta["crc32_verified"] = True
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"OK {len(data):>10} sha256={meta['uncompressed_sha256'][:16]}... {out}")
        n_ok += 1
    print(f"Extracted and verified {n_ok} members")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
