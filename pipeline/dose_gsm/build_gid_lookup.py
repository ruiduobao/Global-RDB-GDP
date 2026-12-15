#!/usr/bin/env python3
"""Extract the GADM 3.6 level-1 attribute table from the GSM-GDP RAR.

Only GID_1.dbf, GID_1.prj and GID_1.cpg are extracted, never geometry, and no
downloaded code is executed. Requires a bsdtar-compatible tar with RAR support
and the pyshp package. Usage: python -I -B build_gid_lookup.py --base WORK
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pandas as pd
import shapefile

REPO = Path(__file__).resolve().parents[2]
ARCHIVE_MD5 = "adc1c0444e6d8c866ac15b8f0e4712d5"


def md5sum(path: Path) -> str:
    digest = hashlib.md5()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def find_bsdtar() -> str:
    override = os.environ.get("TAR")
    candidates = [override] if override else []
    if os.name == "nt" and os.environ.get("SystemRoot"):
        candidates.append(str(Path(os.environ["SystemRoot"]) / "System32" / "tar.exe"))
    candidates += [shutil.which("bsdtar"), shutil.which("tar")]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    raise RuntimeError("No tar executable found; install bsdtar/libarchive or set TAR")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True, type=Path)
    args = parser.parse_args()
    base = args.base.resolve()
    if base == REPO or REPO in base.parents:
        raise ValueError("working directory must be outside the repository")
    archive_dir = base / "downloads" / "gsm_gid_shapfile_rar"
    archive = archive_dir / "GID_shapfile.rar"
    extract_dir = base / "extracted" / "gsm_gid_shapfile"
    dbf = extract_dir / "GID_shapfile" / "GID_1.dbf"
    out = base / "extracted" / "gid_lookup.csv"
    if not archive.exists():
        raise FileNotFoundError(f"Missing GID archive: {archive}")
    got_md5 = md5sum(archive)
    if got_md5 != ARCHIVE_MD5:
        raise RuntimeError(f"GID archive MD5 mismatch: {got_md5} != {ARCHIVE_MD5}")
    if not dbf.exists():
        if extract_dir.exists() and any(extract_dir.iterdir()):
            raise RuntimeError(f"Refusing to extract into non-empty directory: {extract_dir}")
        extract_dir.mkdir(parents=True, exist_ok=True)
        relative_target = Path("..") / ".." / "extracted" / "gsm_gid_shapfile"
        command = [
            find_bsdtar(), "-xf", archive.name, "-C", str(relative_target),
            "GID_shapfile/GID_1.dbf", "GID_shapfile/GID_1.prj", "GID_shapfile/GID_1.cpg",
        ]
        result = subprocess.run(command, cwd=str(archive_dir), capture_output=True, text=True)
        if result.returncode != 0:
            raise RuntimeError(f"bsdtar failed ({result.returncode}): {result.stderr[:500]}")
    reader = shapefile.Reader(dbf=str(dbf), encoding="utf-8")
    fields = [field[0] for field in reader.fields[1:]]
    table = pd.DataFrame([list(record) for record in reader.records()], columns=fields)
    for column in ["GID_0", "NAME_0", "GID_1", "NAME_1", "TYPE_1", "HASC_1"]:
        if column not in table.columns:
            table[column] = ""
        table[column] = table[column].fillna("").astype(str).str.strip()
    table = table.drop_duplicates("GID_1", keep="first").copy()
    out.parent.mkdir(parents=True, exist_ok=True)
    table.to_csv(out, index=False, encoding="utf-8-sig")
    meta = {
        "source_archive": archive.name,
        "archive_md5": ARCHIVE_MD5,
        "dbf_relpath": "GID_shapfile/GID_1.dbf",
        "unique_gid1": int(len(table)),
        "columns": list(table.columns),
        "note": "Attribute-only extraction from GSM-GDP Zenodo GID_shapfile.rar; no geometry extracted. Duplicates collapsed by GID_1.",
    }
    (out.parent / "gid_lookup_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(f"Wrote {out.name} rows={len(table)} GID_0={table['GID_0'].nunique()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
