#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Synthetic, data-free tests for the offline archive reproduction helpers."""
from __future__ import annotations

import csv
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve()
REPO = HERE.parents[2]
RELEASE_INPUTS = REPO / "pipeline" / "release_inputs"
sys.path.insert(0, str(RELEASE_INPUTS))
import repro_lib as rl  # noqa: E402

CLI = RELEASE_INPUTS / "rebuild_from_archives.py"
DIST_FIELDS = [
    "asset", "kind", "bytes", "sha256", "relative_path", "original_bytes",
    "original_sha256", "source_id", "scope", "license", "license_url",
    "source_url", "attribution", "version", "cleaning_changes", "member_count",
]
MEMBER_FIELDS = [
    "asset", "member_path", "member_bytes", "member_sha256", "source_id", "scope",
    "license", "license_url", "source_url", "attribution", "version",
]


def sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def make_zip(path: Path, files: dict[str, bytes]) -> None:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in files.items():
            zf.writestr(name, data)


def write_metadata(base: Path, raw_asset: str, member_path: str, member_bytes: bytes,
                   zip_bytes: bytes | None = None,
                   extra_members: dict[str, bytes] | None = None,
                   include_targets: bool = True) -> tuple[Path, Path]:
    dist_path = base / "distribution.csv"
    members_path = base / "members.csv"
    base.mkdir(parents=True, exist_ok=True)
    if zip_bytes is None:
        zip_bytes = (base / raw_asset).read_bytes()
    rows_d = []
    rows_m = []
    pairs = [(member_path, member_bytes)] + list((extra_members or {}).items())
    for mp, mb in pairs:
        msha = sha_bytes(mb)
        rows_d.append({
            "asset": raw_asset, "kind": "raw", "bytes": str(len(zip_bytes)),
            "sha256": sha_bytes(zip_bytes), "relative_path": mp,
            "original_bytes": str(len(mb)), "original_sha256": msha,
            "source_id": "TEST_SRC", "scope": "raw", "license": "test",
            "license_url": "", "source_url": "", "attribution": "", "version": "test",
            "cleaning_changes": "", "member_count": str(len(pairs)),
        })
        rows_m.append({
            "asset": raw_asset, "member_path": mp, "member_bytes": str(len(mb)),
            "member_sha256": msha, "source_id": "TEST_SRC", "scope": "raw",
            "license": "test", "license_url": "", "source_url": "",
            "attribution": "", "version": "test",
        })
    if include_targets:
        for sid, asset in rl.TARGET_SOURCE_IDS.items():
            rows_d.append({
                "asset": asset, "kind": "clean", "bytes": "0",
                "sha256": sha_bytes(b""), "relative_path": f"clean/{asset}",
                "original_bytes": "0", "original_sha256": sha_bytes(b""),
                "source_id": sid, "scope": "clean", "license": "test",
                "license_url": "", "source_url": "", "attribution": "", "version": "test",
                "cleaning_changes": "", "member_count": "1",
            })
    with dist_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=DIST_FIELDS)
        w.writeheader()
        w.writerows(rows_d)
    with members_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=MEMBER_FIELDS)
        w.writeheader()
        w.writerows(rows_m)
    return dist_path, members_path


class ArchiveVerificationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="release_inputs_test_"))
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))

    def test_verified_extract_and_rejections(self):
        member = "01_national/downloads/WDI_WBC/data.json"
        content = b'{"ok": true}\n'
        archive = self.tmp / "raw_TEST.zip"
        make_zip(archive, {member: content})
        dist_path, members_path = write_metadata(self.tmp, archive.name, member, content)
        dist, members = rl.load_metadata(dist_path, members_path)
        dest = self.tmp / "extract_ok"
        prov = rl.verify_archive_and_extract(archive, dest, archive.name, dist, members)
        self.assertEqual(prov["members_verified"], 1)
        self.assertEqual((dest / member).read_bytes(), content)
        self.assertEqual(prov["outer_sha256"], sha_bytes(archive.read_bytes()))

        # Same-size/tampered outer archive is rejected via outer SHA/size.
        tampered = self.tmp / "tampered.zip"
        data = archive.read_bytes()
        tampered.write_bytes(data + b"x")
        dist_copy = dict(dist)
        with self.assertRaises(rl.ReproError):
            rl.verify_archive_and_extract(tampered, self.tmp / "extract_bad_outer",
                                          archive.name, dist, members)

        # Extra unregistered member in archive: metadata still describes 1 member,
        # outer metadata matches actual 2-member archive, but member-list check fails.
        two = self.tmp / "two.zip"
        make_zip(two, {member: content, "extra/unregistered.txt": b"x"})
        d2, m2 = write_metadata(self.tmp / "two_meta", two.name, member, content,
                                zip_bytes=two.read_bytes(), extra_members=None)
        # write_metadata only writes one row; update raw manifest to match outer zip.
        d2_meta, m2_meta = rl.load_metadata(d2, m2)
        with self.assertRaises(rl.ReproError) as ctx:
            rl.verify_archive_and_extract(two, self.tmp / "extract_two", two.name,
                                          d2_meta, m2_meta)
        self.assertIn("member list mismatch", str(ctx.exception))

        # Modified member content with matching outer metadata is rejected by member SHA.
        bad_content = content.replace(b"true", b"fals")
        self.assertEqual(len(bad_content), len(content))
        badzip = self.tmp / "badzip.zip"
        make_zip(badzip, {member: bad_content})
        d3, m3 = write_metadata(self.tmp / "badmeta", badzip.name, member, content,
                                zip_bytes=badzip.read_bytes())
        d3_meta, m3_meta = rl.load_metadata(d3, m3)
        with self.assertRaises(rl.ReproError) as ctx:
            rl.verify_archive_and_extract(badzip, self.tmp / "extract_bad_member",
                                          badzip.name, d3_meta, m3_meta)
        self.assertIn("SHA256 mismatch", str(ctx.exception))

    def test_restored_dir_verify_and_rejections(self):
        member = "04_eurostat/data/raw/nama_10r_3gdp/data.json"
        content = b'{"value": 1}\n'
        archive = self.tmp / "raw_TEST.zip"
        make_zip(archive, {member: content})
        dist_path, members_path = write_metadata(self.tmp, archive.name, member, content)
        dist, members = rl.load_metadata(dist_path, members_path)
        root = self.tmp / "restored"
        target = root / member
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        prov = rl.verify_restored_dir(root, archive.name, dist, members)
        self.assertEqual(prov["members_verified"], 1)

        target.write_bytes(b'{"value": 2}\n')
        with self.assertRaises(rl.ReproError):
            rl.verify_restored_dir(root, archive.name, dist, members)
        target.write_bytes(content)
        (root / "extra.txt").write_text("x", encoding="utf-8")
        with self.assertRaises(rl.ReproError):
            rl.verify_restored_dir(root, archive.name, dist, members)
        (root / "extra.txt").unlink()
        target.unlink()
        with self.assertRaises(rl.ReproError):
            rl.verify_restored_dir(root, archive.name, dist, members)

    def test_archive_missing_and_replaced_member_rejected(self):
        m1 = "01_national/downloads/WDI_WBC/data.json"
        m2 = "01_national/downloads/WDI_NY.GDP.MKTP.CN/data.json"
        c1 = b'{"a":1}\n'
        c2 = b'{"b":2}\n'
        full = self.tmp / "full.zip"
        make_zip(full, {m1: c1, m2: c2})
        # Missing member in archive (metadata describes both registered members).
        missing = self.tmp / "missing.zip"
        make_zip(missing, {m1: c1})
        d, mm = write_metadata(self.tmp / "missing_meta", missing.name, m1, c1,
                               zip_bytes=missing.read_bytes(), extra_members={m2: c2})
        dm, mm_meta = rl.load_metadata(d, mm)
        with self.assertRaises(rl.ReproError) as ctx:
            rl.verify_archive_and_extract(missing, self.tmp / "extract_missing",
                                          missing.name, dm, mm_meta)
        self.assertIn("member list mismatch", str(ctx.exception))

        # Replace one member with another registered member's content (same size
        # here, so only per-member SHA catches it).
        replaced = self.tmp / "replaced.zip"
        make_zip(replaced, {m1: c1, m2: c1})
        d2, m2meta = write_metadata(self.tmp / "replaced_meta", replaced.name, m1, c1,
                                    zip_bytes=replaced.read_bytes(), extra_members={m2: c2})
        dm2, mm2 = rl.load_metadata(d2, m2meta)
        with self.assertRaises(rl.ReproError) as ctx:
            rl.verify_archive_and_extract(replaced, self.tmp / "extract_replaced",
                                          replaced.name, dm2, mm2)
        self.assertIn("SHA256 mismatch", str(ctx.exception))

    def test_restored_dir_missing_and_replaced_member_rejected(self):
        m1 = "04_eurostat/data/raw/nama_10r_3gdp/data.json"
        m2 = "04_eurostat/data/raw/nama_10r_3gva/data.json"
        c1 = b'{"a":1}\n'
        c2 = b'{"b":2}\n'
        archive = self.tmp / "raw_TWO.zip"
        make_zip(archive, {m1: c1, m2: c2})
        d, mm = write_metadata(self.tmp / "two_members", archive.name, m1, c1,
                               zip_bytes=archive.read_bytes(), extra_members={m2: c2})
        dm, mm_meta = rl.load_metadata(d, mm)
        root = self.tmp / "restored_two"
        for p, c in ((root / m1, c1), (root / m2, c2)):
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(c)
        self.assertEqual(rl.verify_restored_dir(root, archive.name, dm, mm_meta)["members_verified"], 2)

        # Missing registered member.
        (root / m2).unlink()
        with self.assertRaises(rl.ReproError) as ctx:
            rl.verify_restored_dir(root, archive.name, dm, mm_meta)
        self.assertIn("member set mismatch", str(ctx.exception))

        # Replaced member: c1 at m2 (same size as c2) fails per-member SHA.
        (root / m1).write_bytes(c1)
        (root / m2).write_bytes(c1)
        with self.assertRaises(rl.ReproError) as ctx:
            rl.verify_restored_dir(root, archive.name, dm, mm_meta)
        self.assertIn("SHA256 mismatch", str(ctx.exception))

    def test_archive_unsafe_member_path_rejected(self):
        safe_member = "01_national/downloads/WDI_WBC/data.json"
        content = b"{}\n"
        bad = self.tmp / "unsafe.zip"
        make_zip(bad, {safe_member: content, "../escape.txt": b"x"})
        d, mm = write_metadata(self.tmp / "unsafe_meta", bad.name, safe_member, content,
                               zip_bytes=bad.read_bytes())
        dm, mm_meta = rl.load_metadata(d, mm)
        with self.assertRaises(rl.ReproError) as ctx:
            rl.verify_archive_and_extract(bad, self.tmp / "extract_unsafe",
                                          bad.name, dm, mm_meta)
        self.assertIn("unsafe path", str(ctx.exception))
        self.assertFalse((self.tmp / "escape.txt").exists())

    def test_metadata_rejects_unregistered_member_asset(self):
        member = "01_national/downloads/WDI_WBC/data.json"
        content = b"{}\n"
        archive = self.tmp / "raw_TEST.zip"
        make_zip(archive, {member: content})
        dist_path, members_path = write_metadata(self.tmp, archive.name, member, content)
        with members_path.open("a", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=MEMBER_FIELDS)
            w.writerow({
                "asset": "raw_UNREGISTERED.zip", "member_path": "x/data.json",
                "member_bytes": "2", "member_sha256": sha_bytes(b"{}"),
                "source_id": "X", "scope": "raw", "license": "x",
                "license_url": "", "source_url": "", "attribution": "", "version": "x",
            })
        with self.assertRaises(rl.ReproError) as ctx:
            rl.load_metadata(dist_path, members_path)
        self.assertIn("not registered", str(ctx.exception))

    def test_cli_rejects_mixed_input_modes(self):
        p = subprocess.run(
            [sys.executable, "-I", "-B", str(CLI), "--work", str(self.tmp / "w"),
             "--assets-dir", str(self.tmp), "--restored-wdi", str(self.tmp)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        self.assertEqual(p.returncode, 2)
        self.assertIn("INPUT ERROR", p.stderr)


class GeneratedAssetsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="release_inputs_gen_"))
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))

    def test_m49_html_from_pycountry(self):
        dest = self.tmp / "downloads" / "REF_UNSD_M49" / "overview.html"
        info = rl.generate_m49_html(dest)
        self.assertGreaterEqual(info["rows"], 240)
        text = dest.read_text(encoding="utf-8")
        self.assertIn("not un m49", text.lower())
        import pandas as pd
        tables = pd.read_html(dest)
        self.assertEqual(len(tables), 1)
        df = tables[0]
        self.assertEqual(list(df.columns), [
            "M49 Code", "ISO-alpha2 Code", "ISO-alpha3 Code", "Country or Area"
        ])
        self.assertEqual(len(df), info["rows"])
        a3 = set(df["ISO-alpha3 Code"].astype(str))
        self.assertIn("TWN", a3)
        self.assertIn("USA", a3)
        self.assertIn("GRC", a3)
        self.assertNotIn("XKX", a3)
        self.assertNotIn("EL", set(df["ISO-alpha2 Code"].astype(str)))
        self.assertNotIn("XK", set(df["ISO-alpha2 Code"].astype(str)))
        codes = (df["M49 Code"].astype(str).str.replace(r"\.0$", "", regex=True)
                 .str.zfill(3))
        self.assertEqual(codes.nunique(), len(df))
        self.assertTrue(codes.str.fullmatch(r"\d{3}").all())

    def test_special_mapping_checks_synthetic(self):
        import pandas as pd
        base = self.tmp / "national"
        clean = base / "clean"
        clean.mkdir(parents=True)
        wdi = pd.DataFrame([
            {"geo_id": "ABW", "iso3": "ABW", "iso3_working": "", "source_note": ""},
            {"geo_id": "XKX", "iso3": "", "iso3_working": "XKX", "source_note": "XKX working code"},
            {"geo_id": "CHI", "iso3": "", "iso3_working": "CHI", "source_note": "CHI working code"},
        ])
        na = pd.DataFrame([
            {"geo_id": "EL", "iso3": "GRC", "iso3_working": "", "source_note": ""},
            {"geo_id": "XK", "iso3": "", "iso3_working": "XKX",
             "source_note": "XK (Eurostat code for Kosovo; XKX is user-assigned, not official ISO3)"},
        ])
        wdi.to_parquet(clean / "wdi.parquet", index=False)
        na.to_parquet(clean / "eurostat_na.parquet", index=False)
        m49 = self.tmp / "overview.html"
        rl.generate_m49_html(m49)
        res = rl.special_iso_mapping_checks(base, m49)
        self.assertEqual(res["status"], "PASS", res["checks"])
        names = {c["check"] for c in res["checks"]}
        self.assertIn("eurostat_EL_to_GRC", names)
        self.assertIn("eurostat_XK_to_blank_working_note", names)
        self.assertIn("generated_lookup_TW_to_TWN", names)

    def test_regional_manifest_keys_and_hashes(self):
        rows = [
            {
                "asset": "raw_REG.zip", "member_path": "04_eurostat/data/raw/nama_10r_3gdp/data.json",
                "member_bytes": "2", "member_sha256": sha_bytes(b"{}"),
                "source_id": "EUROSTAT_nama_10r_3gdp", "version": "v",
                "license": "L", "source_url": "https://example.invalid/x",
            },
            {
                "asset": "raw_REG.zip", "member_path": "04_eurostat/data/raw/nama_10r_3gva/data.json",
                "member_bytes": "3", "member_sha256": sha_bytes(b"{} "),
                "source_id": "EUROSTAT_nama_10r_3gva", "version": "v",
                "license": "L", "source_url": "https://example.invalid/y",
            },
        ]
        dest = self.tmp / "metadata" / "source_manifest.json"
        info = rl.generate_regional_manifest(dest, "raw_REG.zip", rows)
        payload = json.loads(dest.read_text(encoding="utf-8"))
        self.assertEqual({s["source_id"] for s in payload["sources"]},
                         {"nama_10r_3gdp", "nama_10r_3gva"})
        self.assertEqual({s["members_source_id"] for s in payload["sources"]},
                         {"EUROSTAT_nama_10r_3gdp", "EUROSTAT_nama_10r_3gva"})
        self.assertEqual(info["sha256"], rl.sha256_file(dest))


class CompareAndSafetyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="release_inputs_cmp_"))
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))

    def _write(self, path: Path, value: float = 1.0, extra_cols: bool = True):
        import pandas as pd
        rows = [
            {"source": "S", "geo_id": "AAA", "year": 2020, "sector": "TOTAL",
             "measure": "GDP", "price": "current", "unit": "USD", "value": value,
             "status": "reported"},
            {"source": "S", "geo_id": "BBB", "year": 2021, "sector": "TOTAL",
             "measure": "GDP", "price": "current", "unit": "USD", "value": value + 1,
             "status": "reported"},
        ]
        df = pd.DataFrame(rows)
        df.to_parquet(path, index=False)

    def test_compare_equal_and_mismatch(self):
        a = self.tmp / "a.parquet"
        b = self.tmp / "b.parquet"
        self._write(a)
        self._write(b)
        expected = rl.sha256_file(a)
        res = rl.compare_parquet_to_reference(a, b, "x.parquet", expected)
        self.assertEqual(res["status"], "PASS")
        self.assertTrue(res["sha_match"])
        self.assertTrue(res["seven_keys_match"])
        self.assertTrue(res["all_columns_values_match"])
        c = self.tmp / "c.parquet"
        self._write(c, value=2.0)
        res2 = rl.compare_parquet_to_reference(c, b, "x.parquet", rl.sha256_file(c))
        self.assertEqual(res2["status"], "FAIL")
        self.assertFalse(res2["all_values_match"])
        self.assertIn("value", res2["mismatching_columns"])
        self.assertFalse(res2["sha_match"])

    def test_compare_duplicate_seven_keys(self):
        import pandas as pd
        p1 = self.tmp / "dup1.parquet"
        p2 = self.tmp / "dup2.parquet"
        rows = [
            {"source": "S", "geo_id": "AAA", "year": 2020, "sector": "TOTAL",
             "measure": "GDP", "price": "current", "unit": "USD", "value": 1.0},
        ]
        df = pd.DataFrame(rows * 2)
        df.to_parquet(p1, index=False)
        df.to_parquet(p2, index=False)
        res = rl.compare_parquet_to_reference(p1, p2, "x.parquet", rl.sha256_file(p1))
        self.assertEqual(res["status"], "FAIL")
        self.assertGreater(res["rebuilt_duplicate_key_rows"], 0)
        self.assertGreater(res["reference_duplicate_key_rows"], 0)

    def test_same_values_wrong_key_rejected(self):
        import pandas as pd
        p1 = self.tmp / "same1.parquet"
        p2 = self.tmp / "same2.parquet"
        base = {
            "source": "S", "geo_id": "AAA", "year": 2020, "sector": "TOTAL",
            "measure": "GDP", "price": "current", "unit": "USD", "value": 1.0,
        }
        r2 = dict(base, geo_id="BBB", value=2.0)
        s2 = dict(base, geo_id="CCC", value=2.0)  # same values, one key changed
        pd.DataFrame([base, r2]).to_parquet(p1, index=False)
        pd.DataFrame([base, s2]).to_parquet(p2, index=False)
        self.assertEqual(float(pd.read_parquet(p1)["value"].sum()),
                         float(pd.read_parquet(p2)["value"].sum()))
        res = rl.compare_parquet_to_reference(p1, p2, "x.parquet", rl.sha256_file(p1))
        self.assertEqual(res["status"], "FAIL")
        self.assertFalse(res["seven_keys_match"])
        self.assertFalse(res["all_values_match"])
        self.assertTrue(any("seven" in er for er in res["errors"]))

    def test_work_path_nonempty_and_inside_input_rejected(self):
        assets = self.tmp / "assets"
        assets.mkdir()
        with self.assertRaises(rl.ReproError) as ctx:
            rl.validate_work_not_inside_inputs(assets / "out", [assets])
        self.assertIn("inside input", str(ctx.exception))
        with self.assertRaises(rl.ReproError):
            rl.validate_work_not_inside_inputs(assets, [assets])
        # Sibling work is allowed by this specific helper.
        rl.validate_work_not_inside_inputs(self.tmp / "sibling_out", [assets])

        # CLI: work inside assets directory is rejected before creating anything.
        p_in = subprocess.run(
            [sys.executable, "-I", "-B", str(CLI), "--assets-dir", str(assets),
             "--work", str(assets / "out")],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        self.assertEqual(p_in.returncode, 2)
        self.assertFalse((assets / "out").exists())

        # CLI: non-empty work directory rejected before reading inputs.
        work_nonempty = self.tmp / "work_nonempty"
        work_nonempty.mkdir()
        (work_nonempty / "keep.txt").write_text("keep", encoding="utf-8")
        p_ne = subprocess.run(
            [sys.executable, "-I", "-B", str(CLI), "--assets-dir", str(assets),
             "--work", str(work_nonempty)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        self.assertEqual(p_ne.returncode, 2)
        self.assertTrue((work_nonempty / "keep.txt").exists())

    def test_work_dir_safety(self):
        work = rl.ensure_new_external_work_dir(self.tmp / "new_work")
        self.assertTrue(work.is_dir())
        (work / "x").write_text("x", encoding="utf-8")
        with self.assertRaises(rl.ReproError):
            rl.ensure_new_external_work_dir(work)
        with self.assertRaises(rl.ReproError):
            rl.ensure_new_external_work_dir(REPO / "_never_create_work_dir_test")


class MetadataActualTest(unittest.TestCase):
    def test_repository_metadata_role_selection(self):
        dist, members = rl.load_metadata()
        roles = rl.select_required_archives(dist, members)
        self.assertEqual(set(roles), {"wdi", "eurostat_na", "eurostat_regional"})
        self.assertEqual(len(set(roles.values())), 3)
        for role, asset in roles.items():
            self.assertEqual(dist[asset]["kind"], "raw")
            mpaths = {r["member_path"] for r in members[asset]}
            for sig in rl.ROLE_SIGNATURES[role]:
                self.assertIn(sig, mpaths)

    def test_seven_zip_49_row_metadata_is_not_hardcoded(self):
        tmp = Path(tempfile.mkdtemp(prefix="release_inputs_grow_"))
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        raws: dict[str, list[str]] = {
            "raw_WDI_G.zip": ["01_national/downloads/WDI_WBC/data.json"]
            + [f"01_national/downloads/WDI_X{i}/data.json" for i in range(16)],
            "raw_NA_G.zip": [
                "01_national/downloads/EUROSTAT_nama_10_a10/data.json",
                "01_national/downloads/EUROSTAT_nama_10_gdp/data.json",
            ],
            "raw_REG_G.zip": [
                "04_eurostat/data/raw/nama_10r_3gdp/data.json",
                "04_eurostat/data/raw/nama_10r_3gva/data.json",
            ],
        }
        for i in range(4):
            raws[f"raw_EXTRA_{i}_G.zip"] = [f"extra/raw/m{i}_{j}.json" for j in range(7)]
        self.assertEqual(len(raws), 7)
        rows_d, rows_m = [], []
        for asset, paths in raws.items():
            for idx, mp in enumerate(paths):
                msha = sha_bytes(f"{asset}:{mp}".encode("utf-8"))
                rows_m.append({
                    "asset": asset, "member_path": mp, "member_bytes": "10",
                    "member_sha256": msha, "source_id": f"SRC_{asset}", "scope": "raw",
                    "license": "test", "license_url": "", "source_url": "",
                    "attribution": "", "version": "test",
                })
                rows_d.append({
                    "asset": asset, "kind": "raw", "bytes": "100",
                    "sha256": sha_bytes(asset.encode("utf-8")), "relative_path": mp,
                    "original_bytes": "10", "original_sha256": msha,
                    "source_id": f"SRC_{asset}", "scope": "raw", "license": "test",
                    "license_url": "", "source_url": "", "attribution": "",
                    "version": "test", "cleaning_changes": "",
                    "member_count": str(len(paths)),
                })
        for sid, asset in rl.TARGET_SOURCE_IDS.items():
            rows_d.append({
                "asset": asset, "kind": "clean", "bytes": "1",
                "sha256": sha_bytes(b"x"), "relative_path": f"clean/{asset}",
                "original_bytes": "1", "original_sha256": sha_bytes(b"x"),
                "source_id": sid, "scope": "clean", "license": "test",
                "license_url": "", "source_url": "", "attribution": "",
                "version": "test", "cleaning_changes": "test", "member_count": "1",
            })
        self.assertEqual(len(rows_m), 49)
        dp = tmp / "distribution.csv"
        mp = tmp / "members.csv"
        with dp.open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=DIST_FIELDS)
            w.writeheader(); w.writerows(rows_d)
        with mp.open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=MEMBER_FIELDS)
            w.writeheader(); w.writerows(rows_m)
        dist, members = rl.load_metadata(dp, mp)
        self.assertEqual(sum(1 for i in dist.values() if i["kind"] == "raw"), 7)
        self.assertEqual(sum(len(v) for v in members.values()), 49)
        roles = rl.select_required_archives(dist, members)
        self.assertEqual(roles, {
            "wdi": "raw_WDI_G.zip",
            "eurostat_na": "raw_NA_G.zip",
            "eurostat_regional": "raw_REG_G.zip",
        })


if __name__ == "__main__":
    unittest.main()
