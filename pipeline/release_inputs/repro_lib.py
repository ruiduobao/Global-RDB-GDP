#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Helpers for offline, archive-verified reproduction of four distribution tables.

The helpers deliberately do not import or execute anything from restored or
extracted data. They only read JSON/Parquet/CSV data using trusted repository
code, and validate every archive member path/size/SHA against metadata/members.csv.
"""
from __future__ import annotations

import csv
import hashlib
import html
import json
import os
import shutil
import stat
import tempfile
import zipfile
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
DEFAULT_DISTRIBUTION = REPO / "metadata" / "distribution.csv"
DEFAULT_MEMBERS = REPO / "metadata" / "members.csv"

KEY_COLS = ["source", "geo_id", "year", "sector", "measure", "price", "unit"]
TARGET_ASSETS = [
    "wdi.parquet",
    "eurostat_na.parquet",
    "eurostat_regional_gdp.parquet",
    "eurostat_regional_gva.parquet",
]
TARGET_SOURCE_IDS = {
    "WDI": "wdi.parquet",
    "EUROSTAT_NA": "eurostat_na.parquet",
    "EUROSTAT_nama_10r_3gdp": "eurostat_regional_gdp.parquet",
    "EUROSTAT_nama_10r_3gva": "eurostat_regional_gva.parquet",
}
ROLE_SIGNATURES = {
    "wdi": ["01_national/downloads/WDI_WBC/data.json"],
    "eurostat_na": [
        "01_national/downloads/EUROSTAT_nama_10_a10/data.json",
        "01_national/downloads/EUROSTAT_nama_10_gdp/data.json",
    ],
    "eurostat_regional": [
        "04_eurostat/data/raw/nama_10r_3gdp/data.json",
        "04_eurostat/data/raw/nama_10r_3gva/data.json",
    ],
}


class ReproError(RuntimeError):
    """Raised when input, manifest, archive, builder, or comparison checks fail."""


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    path = Path(path)
    if not path.is_file():
        raise ReproError(f"manifest/members CSV not found: {path}")
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        fields = reader.fieldnames or []
        rows = [dict(r) for r in reader]
    if not rows:
        raise ReproError(f"CSV has no rows: {path}")
    if any(None in r for r in rows):
        raise ReproError(f"CSV row has extra columns: {path}")
    return fields, rows


def _safe_relpath(value: str) -> str:
    s = (value or "").replace("\\", "/")
    if not s or s.startswith("/") or (len(s) > 1 and s[1] == ":"):
        raise ReproError(f"unsafe path: {value!r}")
    parts = s.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise ReproError(f"unsafe path: {value!r}")
    if any("\x00" in p for p in parts):
        raise ReproError(f"unsafe path: {value!r}")
    return s


def _inside(base: Path, rel: str) -> Path:
    rel = _safe_relpath(rel)
    base = Path(base).resolve()
    target = (base / rel).resolve()
    try:
        target.relative_to(base)
    except ValueError as exc:
        raise ReproError(f"path escapes base: {rel!r}") from exc
    if target == base:
        raise ReproError(f"path equals base: {rel!r}")
    return target


def load_metadata(
    distribution_csv: Path = DEFAULT_DISTRIBUTION,
    members_csv: Path = DEFAULT_MEMBERS,
) -> tuple[dict[str, dict[str, Any]], dict[str, list[dict[str, str]]]]:
    """Load and cross-validate distribution.csv and members.csv.

    Returns (dist_by_asset, members_by_asset). Distribution rows for the same
    archive are checked for consistency; members must be registered, match raw
    archive ownership, exact path sets, and the distribution member_count.
    """
    dfields, drows = _read_csv(Path(distribution_csv))
    mfields, mrows = _read_csv(Path(members_csv))
    need_d = {"asset", "kind", "bytes", "sha256", "relative_path", "source_id"}
    need_m = {"asset", "member_path", "member_bytes", "member_sha256", "source_id"}
    if not need_d.issubset(set(dfields)):
        raise ReproError(f"distribution.csv missing columns: {sorted(need_d - set(dfields))}")
    if not need_m.issubset(set(mfields)):
        raise ReproError(f"members.csv missing columns: {sorted(need_m - set(mfields))}")

    dist: dict[str, dict[str, Any]] = {}
    clean_by_sid: dict[str, str] = {}
    for row in drows:
        asset = row["asset"].strip()
        if not asset or asset in (".", "..") or "/" in asset or "\\" in asset:
            raise ReproError(f"unsafe distribution asset name: {asset!r}")
        kind = row["kind"].strip()
        try:
            size = int(row["bytes"])
            member_count = int(row.get("member_count") or 0)
        except ValueError as exc:
            raise ReproError(f"invalid integer field for asset {asset}") from exc
        sha = row["sha256"].strip().lower()
        if len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
            raise ReproError(f"invalid SHA256 for distribution asset {asset}")
        rel = _safe_relpath(row["relative_path"])
        if kind not in {"raw", "clean"}:
            raise ReproError(f"unknown distribution kind for {asset}: {kind}")
        info = dist.get(asset)
        if info is None:
            info = {
                "asset": asset,
                "kind": kind,
                "bytes": size,
                "sha256": sha,
                "member_count": member_count,
                "relative_path": rel,
                "source_id": row["source_id"].strip(),
                "source_ids": set(),
                "relative_paths": set(),
                "rows": [row],
            }
            dist[asset] = info
        else:
            checks = [("kind", kind), ("bytes", size), ("sha256", sha),
                      ("member_count", member_count)]
            if kind == "clean":
                checks.append(("relative_path", rel))
            for k, v in checks:
                if info[k] != v:
                    raise ReproError(f"inconsistent distribution rows for {asset}: {k}")
        info["source_ids"].add(row["source_id"].strip())
        info["relative_paths"].add(rel)
        info["rows"].append(row)
        sid = row["source_id"].strip()
        if kind == "clean" and sid in TARGET_SOURCE_IDS and asset in TARGET_ASSETS:
            prev = clean_by_sid.get(sid)
            if prev is not None and prev != asset:
                raise ReproError(f"multiple clean assets for target source_id {sid}: {prev}, {asset}")
            clean_by_sid[sid] = asset

    members: dict[str, list[dict[str, str]]] = {}
    seen_paths: set[tuple[str, str]] = set()
    for row in mrows:
        asset = row["asset"].strip()
        if asset not in dist:
            raise ReproError(f"member asset not registered in distribution.csv: {asset!r}")
        if dist[asset]["kind"] != "raw":
            raise ReproError(f"members.csv references non-raw distribution asset: {asset!r}")
        rel = _safe_relpath(row["member_path"])
        key = (asset, rel)
        if key in seen_paths:
            raise ReproError(f"duplicate member path in members.csv: {asset}:{rel}")
        seen_paths.add(key)
        try:
            size = int(row["member_bytes"])
        except ValueError as exc:
            raise ReproError(f"invalid member_bytes for {asset}:{rel}") from exc
        sha = row["member_sha256"].strip().lower()
        if len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
            raise ReproError(f"invalid member SHA256 for {asset}:{rel}")
        if size < 0:
            raise ReproError(f"negative member size for {asset}:{rel}")
        normalized = {
            **row,
            "asset": asset,
            "member_path": rel,
            "member_bytes": str(size),
            "member_sha256": sha,
            "source_id": row["source_id"].strip(),
        }
        members.setdefault(asset, []).append(normalized)

    for asset, info in dist.items():
        if info["kind"] == "raw":
            m = members.get(asset, [])
            if info["member_count"] != len(m):
                raise ReproError(
                    f"member_count mismatch for {asset}: distribution={info['member_count']} members={len(m)}"
                )
            if not m:
                raise ReproError(f"raw archive has no members: {asset}")
            mpaths = {r["member_path"] for r in m}
            if mpaths != info["relative_paths"]:
                raise ReproError(
                    f"raw relative_path set differs from members_path for {asset}: "
                    f"only_dist={sorted(info['relative_paths'] - mpaths)[:3]} "
                    f"only_members={sorted(mpaths - info['relative_paths'])[:3]}"
                )
            # Every member must have the archive's raw relative path and vice versa.
            for r in m:
                drow = next(x for x in info["rows"] if x["relative_path"] == r["member_path"])
                try:
                    orig_size = int(drow.get("original_bytes") or drow.get("bytes"))
                    orig_sha = (drow.get("original_sha256") or drow.get("sha256")).strip().lower()
                except ValueError as exc:
                    raise ReproError(f"invalid original metadata for {asset}:{r['member_path']}") from exc
                if orig_size != int(r["member_bytes"]) or orig_sha != r["member_sha256"]:
                    raise ReproError(
                        f"member metadata differs from distribution for {asset}:{r['member_path']}"
                    )
        else:
            # A clean distribution row should not be a member archive.
            if asset in members:
                raise ReproError(f"clean distribution asset listed in members.csv: {asset}")

    for sid, expected_asset in TARGET_SOURCE_IDS.items():
        if sid not in clean_by_sid:
            raise ReproError(f"distribution.csv missing clean target source_id: {sid}")
        if clean_by_sid[sid] != expected_asset:
            raise ReproError(
                f"target source_id {sid} resolves to {clean_by_sid[sid]}, expected {expected_asset}"
            )
    return dist, members


def select_required_archives(dist: dict[str, dict[str, Any]],
                             members: dict[str, list[dict[str, str]]]) -> dict[str, str]:
    """Resolve the unique raw archive for each of the three required roles."""
    role_asset: dict[str, str] = {}
    for role, sigs in ROLE_SIGNATURES.items():
        candidates = []
        for asset, rows in members.items():
            if dist[asset]["kind"] != "raw":
                continue
            paths = {r["member_path"] for r in rows}
            if all(s in paths for s in sigs):
                candidates.append(asset)
        if len(candidates) != 1:
            raise ReproError(f"expected exactly one raw archive for role {role}, found {candidates}")
        role_asset[role] = candidates[0]
    if len(set(role_asset.values())) != 3:
        raise ReproError(f"roles resolved to overlapping archives: {role_asset}")
    return role_asset


def _zip_member_is_symlink(info: zipfile.ZipInfo) -> bool:
    mode = (info.external_attr >> 16) & 0xFFFF
    return stat.S_ISLNK(mode)


def verify_archive_and_extract(archive: Path, dest: Path, asset: str,
                               dist: dict[str, dict[str, Any]],
                               members: dict[str, list[dict[str, str]]]) -> dict[str, Any]:
    """Verify outer ZIP bytes/SHA and every member path/size/SHA, then extract
    into a new/empty isolated directory. No member is ever executed."""
    archive = Path(archive)
    dest = Path(dest)
    if asset not in dist or dist[asset]["kind"] != "raw":
        raise ReproError(f"archive not registered as raw distribution asset: {asset}")
    if asset not in members or not members[asset]:
        raise ReproError(f"archive has no registered members: {asset}")
    if archive.is_symlink() or not archive.is_file():
        raise ReproError(f"archive is missing or not a regular file: {archive}")
    info = dist[asset]
    actual_size = archive.stat().st_size
    if actual_size != info["bytes"]:
        raise ReproError(
            f"outer size mismatch for {asset}: expected {info['bytes']} got {actual_size}"
        )
    actual_sha = sha256_file(archive)
    if actual_sha != info["sha256"]:
        raise ReproError(
            f"outer SHA256 mismatch for {asset}: expected {info['sha256']} got {actual_sha}"
        )
    expected = {r["member_path"]: (int(r["member_bytes"]), r["member_sha256"])
                for r in members[asset]}
    if len(expected) != len(members[asset]):
        raise ReproError(f"duplicate member paths for {asset}")
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        raise ReproError(f"extraction destination must be absent or an empty directory: {dest}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="extract_", dir=str(dest.parent)))
    extracted: list[dict[str, Any]] = []
    try:
        try:
            zf = zipfile.ZipFile(archive, "r")
        except zipfile.BadZipFile as exc:
            raise ReproError(f"not a valid ZIP archive: {asset}") from exc
        with zf:
            infos = zf.infolist()
            names = [i.filename for i in infos]
            if len(names) != len(set(names)) or len(set(n.casefold() for n in names)) != len(names):
                raise ReproError(f"duplicate/case-colliding member names in {asset}")
            actual_names = set()
            for zi in infos:
                if zi.is_dir():
                    raise ReproError(f"directory entry in archive is not registered: {asset}:{zi.filename}")
                rel = _safe_relpath(zi.filename)
                if rel in actual_names:
                    raise ReproError(f"duplicate normalized member path: {asset}:{rel}")
                actual_names.add(rel)
                if zi.flag_bits & 0x1:
                    raise ReproError(f"encrypted member not allowed: {asset}:{rel}")
                if _zip_member_is_symlink(zi):
                    raise ReproError(f"symlink member not allowed: {asset}:{rel}")
            if actual_names != set(expected):
                missing = sorted(set(expected) - actual_names)
                extra = sorted(actual_names - set(expected))
                raise ReproError(
                    f"member list mismatch for {asset}: missing={missing[:5]} extra={extra[:5]}"
                )
            for zi in infos:
                rel = _safe_relpath(zi.filename)
                exp_size, exp_sha = expected[rel]
                target = _inside(tmp, rel)
                target.parent.mkdir(parents=True, exist_ok=True)
                h = hashlib.sha256()
                written = 0
                try:
                    with zf.open(zi, "r") as src, target.open("wb") as out:
                        while True:
                            chunk = src.read(1 << 20)
                            if not chunk:
                                break
                            written += len(chunk)
                            if written > exp_size:
                                raise ReproError(f"member larger than registered size: {asset}:{rel}")
                            h.update(chunk)
                            out.write(chunk)
                except ReproError:
                    raise
                except Exception as exc:
                    raise ReproError(f"failed extracting member {asset}:{rel}: {exc}") from exc
                if written != exp_size:
                    raise ReproError(
                        f"member size mismatch for {asset}:{rel}: expected {exp_size} got {written}"
                    )
                got_sha = h.hexdigest()
                if got_sha != exp_sha:
                    raise ReproError(
                        f"member SHA256 mismatch for {asset}:{rel}: expected {exp_sha} got {got_sha}"
                    )
                extracted.append({"member_path": rel, "bytes": written, "sha256": got_sha})
        if dest.exists():
            dest.rmdir()
        os.replace(tmp, dest)
        tmp = None
    finally:
        if tmp is not None and tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)
    return {
        "asset": asset,
        "outer_bytes": actual_size,
        "outer_sha256": actual_sha,
        "members_verified": len(extracted),
        "members": sorted(extracted, key=lambda r: r["member_path"]),
        "extracted_dir": str(dest),
    }


def verify_restored_dir(root: Path, asset: str,
                        dist: dict[str, dict[str, Any]],
                        members: dict[str, list[dict[str, str]]]) -> dict[str, Any]:
    """Verify an already-restored archive directory (for example produced by
    tools/restore.py). Extra/missing files, symlinks, and modified bytes fail."""
    root = Path(root)
    if asset not in dist or dist[asset]["kind"] != "raw":
        raise ReproError(f"restored directory asset not registered raw: {asset}")
    if asset not in members or not members[asset]:
        raise ReproError(f"restored directory has no registered members: {asset}")
    if root.is_symlink() or not root.is_dir():
        raise ReproError(f"restored directory missing or symlink: {root}")
    expected = {r["member_path"]: (int(r["member_bytes"]), r["member_sha256"])
                for r in members[asset]}
    actual_files: set[str] = set()
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dp = Path(dirpath)
        for d in dirnames:
            p = dp / d
            if p.is_symlink():
                raise ReproError(f"symlink directory not allowed in restored input: {p}")
        for fn in filenames:
            p = dp / fn
            if p.is_symlink() or not p.is_file():
                raise ReproError(f"symlink/non-regular file not allowed in restored input: {p}")
            rel = p.relative_to(root).as_posix()
            rel = _safe_relpath(rel)
            actual_files.add(rel)
    if actual_files != set(expected):
        missing = sorted(set(expected) - actual_files)
        extra = sorted(actual_files - set(expected))
        raise ReproError(
            f"restored directory member set mismatch for {asset}: missing={missing[:5]} extra={extra[:5]}"
        )
    verified = []
    for rel in sorted(expected):
        p = root / rel
        exp_size, exp_sha = expected[rel]
        actual_size = p.stat().st_size
        if actual_size != exp_size:
            raise ReproError(
                f"restored member size mismatch for {asset}:{rel}: expected {exp_size} got {actual_size}"
            )
        actual_sha = sha256_file(p)
        if actual_sha != exp_sha:
            raise ReproError(
                f"restored member SHA256 mismatch for {asset}:{rel}: expected {exp_sha} got {actual_sha}"
            )
        verified.append({"member_path": rel, "bytes": actual_size, "sha256": actual_sha})
    return {
        "asset": asset,
        "restored_dir": str(root),
        "members_verified": len(verified),
        "members": verified,
    }


def generate_m49_html(dest: Path) -> dict[str, Any]:
    """Generate a minimal ISO2/ISO3 lookup HTML from pycountry only.

    No UN M49 table is copied. The original builder's existing explicit
    overrides handle EL->GRC, XK->blank and official TWN membership.
    """
    import pycountry

    dest = Path(dest)
    rows = []
    seen_a3: set[str] = set()
    for c in sorted(pycountry.countries, key=lambda x: x.alpha_2 or ""):
        a2 = getattr(c, "alpha_2", None) or ""
        a3 = getattr(c, "alpha_3", None) or ""
        name = getattr(c, "name", "") or ""
        if not a2 or not a3 or a3 in seen_a3:
            continue
        seen_a3.add(a3)
        rows.append((a2, a3, name))
    if not rows:
        raise ReproError("pycountry returned no country mappings")
    dest.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "<!doctype html>",
        '<html lang="en"><head><meta charset="utf-8">',
        "<title>Synthetic ISO2/ISO3 lookup generated from pycountry (not UN M49)</title>",
        "</head><body>",
        "<!-- Generated offline from pycountry only; no UN M49 table copied. -->",
        "<table>",
        "<thead><tr><th>M49 Code</th><th>ISO-alpha2 Code</th>"
        "<th>ISO-alpha3 Code</th><th>Country or Area</th></tr></thead>",
        "<tbody>",
    ]
    for idx, (a2, a3, name) in enumerate(rows, start=1):
        # The original loader keys official ISO3 membership through this column.
        # A unique synthetic placeholder is emitted; it is NOT an UN M49 code and
        # UNSD rows are not part of this reproduction.
        placeholder = f"{idx:03d}"
        lines.append(
            "<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
                placeholder, html.escape(a2), html.escape(a3), html.escape(name)
            )
        )
    lines += ["</tbody>", "</table>", "</body></html>", ""]
    dest.write_text("\n".join(lines), encoding="utf-8")
    try:
        import importlib.metadata as md
        version = md.version("pycountry")
    except Exception:
        version = getattr(pycountry, "__version__", "unknown")
    return {
        "path": str(dest),
        "rows": len(rows),
        "pycountry_version": str(version),
        "sha256": sha256_file(dest),
        "note": "Generated from pycountry; no UN M49 table copied. Builder applies EL->GRC, XK->blank, TWN.",
    }


def generate_regional_manifest(dest: Path, asset: str,
                               member_rows: list[dict[str, str]]) -> dict[str, Any]:
    """Create the minimal metadata/source_manifest.json required by
    eurostat_regional/build_clean.py from verified members.csv rows only."""
    dest = Path(dest)
    sources = []
    for r in member_rows:
        mpath = _safe_relpath(r["member_path"])
        if not mpath.startswith("04_eurostat/data/raw/"):
            raise ReproError(f"unexpected regional member path: {mpath}")
        # The builder keys its manifest by dataset directory name (nama_10r_3gdp/gva),
        # while members.csv uses the full source label (EUROSTAT_nama_10r_3gdp/gva).
        dataset = mpath.split("/")[-2]
        if dataset not in {"nama_10r_3gdp", "nama_10r_3gva"}:
            raise ReproError(f"unexpected regional dataset directory: {dataset}")
        sources.append({
            "source_id": dataset,
            "members_source_id": r["source_id"],
            "sha256": r["member_sha256"],
            "bytes": int(r["member_bytes"]),
            "relative_path": mpath,
            "asset": asset,
            "version": r.get("version", ""),
            "license": r.get("license", ""),
            "source_url": r.get("source_url", ""),
        })
    sources.sort(key=lambda x: x["source_id"])
    if {s["source_id"] for s in sources} != {"nama_10r_3gdp", "nama_10r_3gva"}:
        raise ReproError("regional manifest does not contain exactly the two required sources")
    payload = {
        "generated_by": "pipeline/release_inputs/rebuild_from_archives.py",
        "generated_from": "metadata/members.csv",
        "note": "Minimal offline provenance signature generated from verified archive members; no raw-data copy.",
        "sources": sources,
    }
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"path": str(dest), "sha256": sha256_file(dest), "sources": sources}


def copy_verified_member(src_root: Path, rel: str, dst: Path, expected_sha: str) -> dict[str, Any]:
    src = _inside(src_root, rel)
    dst = Path(dst)
    if src.is_symlink() or not src.is_file():
        raise ReproError(f"source member missing or symlink: {src}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)
    got = sha256_file(dst)
    if got != expected_sha:
        raise ReproError(f"staged copy SHA mismatch: {rel}: expected {expected_sha} got {got}")
    return {"source": rel, "target": str(dst), "bytes": dst.stat().st_size, "sha256": got}


def validate_work_not_inside_inputs(work: Path, input_dirs: list[Path]) -> None:
    """Reject a work/output path that is equal to or nested inside any input dir."""
    work = Path(work).expanduser().resolve()
    for raw in input_dirs:
        if raw is None:
            continue
        inp = Path(raw).expanduser().resolve()
        try:
            work.relative_to(inp)
        except ValueError:
            continue
        raise ReproError(f"work/output path must not be inside input directory: work={work} input={inp}")


def ensure_new_external_work_dir(work: Path, repo: Path = REPO) -> Path:
    """Require a new/empty work directory outside the code repository and outside
    any directory containing metadata/members.csv (i.e. source tree roots)."""
    work = Path(work).expanduser().resolve()
    repo = Path(repo).expanduser().resolve()
    try:
        work.relative_to(repo)
        raise ReproError(f"work directory must be outside the repository: {work}")
    except ValueError:
        pass
    # Also refuse work inside a panel source tree that happens to sit alongside R.
    parent = work.parent
    if (parent / "metadata" / "members.csv").exists() and parent.resolve() != repo:
        raise ReproError(f"work directory must not be inside a source tree: {work}")
    if work.exists():
        if not work.is_dir() or work.is_symlink() or any(work.iterdir()):
            raise ReproError(f"work directory must be new or empty: {work}")
    else:
        work.mkdir(parents=True, exist_ok=False)
    return work


def special_iso_mapping_checks(national_base: Path, m49_path: Path) -> dict[str, Any]:
    """Focused verification of EL->GRC, XK->blank, TWN and pycountry-vs-original
    working-code behavior on the rebuilt national tables and generated lookup."""
    import pandas as pd

    base = Path(national_base)
    m49_path = Path(m49_path)
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, **detail: Any) -> None:
        checks.append({"check": name, "status": "PASS" if ok else "FAIL", **detail})

    def series_vals(df: "pd.DataFrame", geo: str, col: str) -> list[str]:
        if col not in df.columns:
            return []
        d = df[df["geo_id"].astype(str) == geo]
        if not len(d):
            return []
        return sorted({str(x) for x in d[col].fillna("").astype(str).unique()})

    try:
        import pycountry
        a2_map = {}
        for c in pycountry.countries:
            a2 = getattr(c, "alpha_2", "") or ""
            a3 = getattr(c, "alpha_3", "") or ""
            if a2 and a3:
                a2_map[a2] = a3
        a3_set = set(a2_map.values())
        add("pycountry_TW_to_TWN", a2_map.get("TW") == "TWN",
            observed=a2_map.get("TW"), expected="TWN")
        add("pycountry_lacks_EL", "EL" not in a2_map, observed="EL" in a2_map, expected=False)
        add("pycountry_lacks_XK", "XK" not in a2_map, observed="XK" in a2_map, expected=False)
        add("pycountry_lacks_XKX", "XKX" not in a3_set, observed="XKX" in a3_set, expected=False)
        add("pycountry_lacks_CHI", "CHI" not in a3_set, observed="CHI" in a3_set, expected=False)
    except Exception as exc:
        add("pycountry_import", False, error=f"{type(exc).__name__}: {exc}")

    if not m49_path.is_file():
        add("generated_m49_lookup_exists", False, path=str(m49_path))
    else:
        try:
            t = pd.read_html(m49_path)[0]
            lookup = {}
            for _, r in t.iterrows():
                a2 = str(r["ISO-alpha2 Code"]).strip()
                a3 = str(r["ISO-alpha3 Code"]).strip()
                if a2 and a3 and a2 != "nan" and a3 != "nan":
                    lookup[a2] = a3
            add("generated_lookup_TW_to_TWN", lookup.get("TW") == "TWN" and "TWN" in lookup.values(),
                observed=lookup.get("TW"), expected="TWN")
            add("generated_lookup_lacks_EL_XK", "EL" not in lookup and "XK" not in lookup,
                observed_EL="EL" in lookup, observed_XK="XK" in lookup, expected=False)
            add("generated_lookup_synthetic_placeholder_unique",
                t["M49 Code"].astype(str).str.replace(r"\.0$", "", regex=True).nunique() == len(t),
                rows=int(len(t)))
        except Exception as exc:
            add("generated_m49_lookup_parse", False, error=f"{type(exc).__name__}: {exc}")

    wdi = pd.read_parquet(base / "clean" / "wdi.parquet")
    na = pd.read_parquet(base / "clean" / "eurostat_na.parquet")

    # Eurostat NA: EL -> GRC (pycountry has no EL); XK -> blank (pycountry has no XK).
    el_iso = series_vals(na, "EL", "iso3")
    el_work = series_vals(na, "EL", "iso3_working")
    el_rows = int((na["geo_id"].astype(str) == "EL").sum())
    add("eurostat_EL_to_GRC", el_rows > 0 and el_iso == ["GRC"] and el_work == [""],
        rows=el_rows, observed={"iso3": el_iso, "iso3_working": el_work},
        expected={"iso3": ["GRC"], "iso3_working": [""]})

    xk_iso = series_vals(na, "XK", "iso3")
    xk_work = series_vals(na, "XK", "iso3_working")
    xk_note = series_vals(na, "XK", "source_note")
    xk_rows = int((na["geo_id"].astype(str) == "XK").sum())
    xk_note_ok = bool(xk_note) and all("XK" in v for v in xk_note)
    add("eurostat_XK_to_blank_working_note", xk_rows > 0 and xk_iso == [""] and xk_work == ["XKX"] and xk_note_ok,
        rows=xk_rows, observed={"iso3": xk_iso, "iso3_working": xk_work, "source_note": xk_note},
        expected={"iso3": [""], "iso3_working": ["XKX"], "source_note_contains": "XK"})

    # WDI working codes XKX/CHI must remain blank iso3 rather than being invented.
    for code in ("XKX", "CHI"):
        iso = series_vals(wdi, code, "iso3")
        work = series_vals(wdi, code, "iso3_working")
        rows = int((wdi["geo_id"].astype(str) == code).sum())
        add(f"wdi_{code}_to_blank_working_code", rows > 0 and iso == [""] and work == [code],
            rows=rows, observed={"iso3": iso, "iso3_working": work},
            expected={"iso3": [""], "iso3_working": [code]})

    # TWN: present in pycountry and generated lookup; assert actual rows if present.
    twd_iso = series_vals(wdi, "TWN", "iso3")
    tw_rows = int((wdi["geo_id"].astype(str) == "TWN").sum())
    if tw_rows:
        add("wdi_TWN_iso3", twd_iso == ["TWN"], rows=tw_rows,
            observed={"iso3": twd_iso}, expected={"iso3": ["TWN"]})
    else:
        add("wdi_TWN_iso3", True, rows=0, observed={"iso3": []}, expected={"iso3": ["TWN"]},
            note="No TWN rows in current WDI snapshot; TWN verified via generated lookup and pycountry TW->TWN")

    status = "PASS" if all(c["status"] == "PASS" for c in checks) else "FAIL"
    try:
        import importlib.metadata as md
        pc_version = md.version("pycountry")
    except Exception:
        try:
            import pycountry
            pc_version = getattr(pycountry, "__version__", "unknown")
        except Exception:
            pc_version = "unknown"
    return {
        "status": status,
        "pycountry_version": str(pc_version),
        "m49_lookup": str(m49_path),
        "m49_sha256": sha256_file(m49_path) if m49_path.is_file() else None,
        "checks": checks,
        "note": "Focused checks for pycountry vs original builder handling: EL->GRC, XK->blank/XKX, WDI XKX/CHI blank, TWN lookup; full comparison still checks all values/keys/SHA.",
    }


def compare_parquet_to_reference(rebuilt: Path, reference: Path,
                                 asset: str, expected_sha: str) -> dict[str, Any]:
    """Compare rebuilt vs attached Parquet by SHA, columns/schema, seven keys,
    and every value. Returns a JSON-serializable report."""
    import pandas as pd
    import pyarrow.parquet as pq

    rebuilt = Path(rebuilt)
    reference = Path(reference)
    out: dict[str, Any] = {
        "asset": asset,
        "rebuilt_path": str(rebuilt),
        "reference_path": str(reference),
        "expected_distribution_sha256": expected_sha,
        "status": "FAIL",
        "errors": [],
    }
    if not rebuilt.is_file():
        raise ReproError(f"rebuilt output missing: {rebuilt}")
    if not reference.is_file():
        raise ReproError(f"reference attachment missing: {reference}")
    rebuilt_sha = sha256_file(rebuilt)
    reference_sha = sha256_file(reference)
    out.update({
        "rebuilt_bytes": rebuilt.stat().st_size,
        "reference_bytes": reference.stat().st_size,
        "rebuilt_sha256": rebuilt_sha,
        "reference_sha256": reference_sha,
        "sha_match": rebuilt_sha == reference_sha,
        "rebuilt_matches_distribution_sha": rebuilt_sha == expected_sha,
        "reference_matches_distribution_sha": reference_sha == expected_sha,
    })
    if reference_sha != expected_sha:
        out["errors"].append("reference attachment SHA differs from distribution.csv")
    if rebuilt_sha != expected_sha:
        out["errors"].append("rebuilt SHA differs from distribution.csv")

    try:
        rdf = pd.read_parquet(rebuilt)
        fdf = pd.read_parquet(reference)
        rschema = pq.read_schema(rebuilt)
        fschema = pq.read_schema(reference)
    except Exception as exc:
        out["errors"].append(f"parquet read error: {type(exc).__name__}: {exc}")
        return out

    out["rebuilt_rows"] = int(len(rdf))
    out["reference_rows"] = int(len(fdf))
    out["row_count_match"] = len(rdf) == len(fdf)
    out["rebuilt_columns"] = list(rdf.columns)
    out["reference_columns"] = list(fdf.columns)
    out["columns_match"] = list(rdf.columns) == list(fdf.columns)
    out["schema_match"] = rschema.equals(fschema)
    out["rebuilt_schema"] = [f"{f.name}:{f.type}" for f in rschema]
    out["reference_schema"] = [f"{f.name}:{f.type}" for f in fschema]
    if not out["columns_match"]:
        out["errors"].append("column names/order differ")
    if not out["schema_match"]:
        out["errors"].append("arrow schema/dtypes differ")

    missing_keys = [c for c in KEY_COLS if c not in rdf.columns or c not in fdf.columns]
    if missing_keys:
        out["errors"].append(f"missing seven-key columns: {missing_keys}")
        return out

    out["key_columns"] = KEY_COLS
    rdup = int(rdf.duplicated(subset=KEY_COLS, keep=False).sum())
    fdup = int(fdf.duplicated(subset=KEY_COLS, keep=False).sum())
    out["rebuilt_duplicate_key_rows"] = rdup
    out["reference_duplicate_key_rows"] = fdup
    if rdup or fdup:
        out["errors"].append(f"duplicate seven-key rows: rebuilt={rdup} reference={fdup}")

    if out["columns_match"] and out["reference_rows"] == out["rebuilt_rows"]:
        rs = rdf.sort_values(KEY_COLS, kind="mergesort").reset_index(drop=True)
        fs = fdf.sort_values(KEY_COLS, kind="mergesort").reset_index(drop=True)
        # Compare the seven keys exactly (as normalized strings for stable NA handling)
        rk = rs[KEY_COLS].astype("string").fillna("<NA>")
        fk = fs[KEY_COLS].astype("string").fillna("<NA>")
        keys_equal = rk.equals(fk)
        out["seven_keys_match"] = bool(keys_equal)
        if not keys_equal:
            out["errors"].append("seven-key sets/order differ after sort")
            out["key_mismatch_rows"] = int((rk != fk).any(axis=1).sum())
        else:
            out["seven_keys_match"] = True
        mismatches: dict[str, int] = {}
        sample: list[dict[str, Any]] = []
        for col in rdf.columns:
            a = rs[col]
            b = fs[col]
            try:
                same = (a.eq(b)) | (a.isna() & b.isna())
                bad_mask = ~same.fillna(False)
                bad = int(bad_mask.sum())
            except Exception:
                a_obj = a.astype(object).where(a.notna(), None)
                b_obj = b.astype(object).where(b.notna(), None)
                bad_mask = a_obj.ne(b_obj)
                bad = int(bad_mask.sum())
            if bad:
                mismatches[col] = bad
                if len(sample) < 5:
                    for idx in list(bad_mask[bad_mask].index)[: 5 - len(sample)]:
                        row = {k: rs.at[idx, k] for k in KEY_COLS}
                        row["column"] = col
                        row["rebuilt"] = rs.at[idx, col]
                        row["reference"] = fs.at[idx, col]
                        sample.append(row)
        out["mismatching_columns"] = mismatches
        out["mismatch_samples"] = sample
        out["all_columns_values_match"] = len(mismatches) == 0
        out["all_values_match"] = len(mismatches) == 0 and bool(out.get("seven_keys_match"))
        if mismatches:
            parts = [f"{k}:{v}" for k, v in sorted(mismatches.items())]
            out["errors"].append("value mismatches: " + ", ".join(parts[:8]))
        if not out.get("seven_keys_match"):
            out["errors"].append("seven keys mismatch")
    else:
        out["seven_keys_match"] = False
        out["all_columns_values_match"] = False
        out["all_values_match"] = False
        out["mismatching_columns"] = {}
        out["mismatch_samples"] = []
        if not out["row_count_match"]:
            out["errors"].append(f"row count differs: rebuilt={len(rdf)} reference={len(fdf)}")

    out["status"] = "PASS" if not out["errors"] and out["sha_match"] and out.get("all_values_match") else "FAIL"
    return out
