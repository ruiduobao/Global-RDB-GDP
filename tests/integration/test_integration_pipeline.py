#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Synthetic, data-free end-to-end tests for the integration pipeline."""
from __future__ import annotations

import csv
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

REPO = Path(__file__).resolve().parents[2]
INTEG = REPO / "pipeline" / "integration"
RULES = INTEG / "rules"


def write_catalog(path: Path) -> None:
    rows = [
        ["USA", "USA", "USA", "840", "United States", 1, 1, "world_bank_217", ""],
        ["ABW", "ABW", "ABW", "533", "Aruba", 1, 1, "world_bank_217", ""],
        ["FRA", "FRA", "FRA", "250", "France", 1, 1, "world_bank_217", ""],
        ["SYN", "SYN", "SYN", "524", "Syntheticland", 1, 1, "world_bank_217", ""],
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["entity_key", "iso3", "wb_code", "un_code", "name_en",
                    "in_wb217", "in_un_roster", "entity_origin", "note"])
        w.writerows(rows)


def row(**kw):
    r = {
        "source": "WDI", "geo_id": "USA", "geo_name": "United States", "iso3": "USA",
        "level": 0, "parent_id": "", "year": 2020, "sector": "TOTAL",
        "measure": "GDP", "price": "current", "unit": "USD_million",
        "value": 100.0, "status": "compiled",
    }
    r.update(kw)
    return r


def create_panel(root: Path) -> None:
    for d in ("01_national", "11_asia"):
        (root / d / "clean").mkdir(parents=True, exist_ok=True)

    wdi = [
        row(),
        row(measure="GVA", sector="A", value=10.0),
        row(measure="GVA", sector="I", value=30.0),
        row(measure="GVA", sector="S", value=60.0),
        row(measure="GDP_PC", unit="USD_per_capita", value=500.0),
        row(year=2021, value=0.0, status="compiled"),
        row(level=-1, geo_id="USR1", geo_name="US region", measure="GDP", value=40.0),
    ]
    pq.write_table(pa.Table.from_pandas(pd.DataFrame(wdi), preserve_index=False),
                   root / "01_national" / "clean" / "wdi.parquet")

    imf = [
        row(source="IMF_WEO", year=2026, status="projection", value=150.0,
            unit="USD_billion_current"),
    ]
    pq.write_table(pa.Table.from_pandas(pd.DataFrame(imf), preserve_index=False),
                   root / "01_national" / "clean" / "imf_weo.parquet")

    kidb = []
    for prov in (10, 20):
        gid = f"SYN_{prov}"
        kidb.append(row(source="SYN_GVA", geo_id=gid, geo_name=f"Province {prov}",
                        iso3="SYN", level=1, year=2020, sector="TOTAL",
                        measure="GVA", price="current", unit="NPR", value=1000.0 + prov,
                        status="reported"))
        kidb.append(row(source="SYN_GVA", geo_id=gid, geo_name=f"Province {prov}",
                        iso3="SYN", level=1, year=2020, sector="TOTAL",
                        measure="GDP_PC", price="current", unit="NPR", value=100.0,
                        status="reported"))
    pq.write_table(pa.Table.from_pandas(pd.DataFrame(kidb), preserve_index=False),
                   root / "11_asia" / "clean" / "sample_gva.parquet")


def run_cmd(args, cwd=None):
    return subprocess.run([sys.executable, "-I", "-B"] + [str(a) for a in args],
                          cwd=str(cwd or REPO), capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


class IntegrationPipelineTest(unittest.TestCase):
    def test_synthetic_build_query_verify_and_coverage(self):
        with tempfile.TemporaryDirectory(prefix="test_integ_") as tmp:
            base = Path(tmp)
            root = base / "panel"
            catalog = base / "entity_catalog.csv"
            release = base / "release"
            coverage = base / "coverage"
            create_panel(root)
            write_catalog(catalog)

            p = run_cmd([
                INTEG / "build_release.py",
                "--root", root, "--out", release, "--catalog", catalog,
                "--priority", RULES / "source_priority.csv",
                "--license-policy", RULES / "license_policy.csv",
                "--batch-size", 100, "--max-part-rows", 2, "--build-id", "synthetic_test",
            ])
            self.assertEqual(p.returncode, 0, p.stdout + "\n" + p.stderr)
            manifest = json.loads((release / "manifest" / "release_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["build_id"], "synthetic_test")
            self.assertGreater(manifest["counts"]["long_rows"], 0)
            self.assertGreaterEqual(manifest["counts"]["long_part_files"], 4)
            self.assertTrue((release / "gaps" / "entity_year_level_gaps.parquet").exists())

            pv = run_cmd([
                INTEG / "verify_release.py", "--root", root, "--release", release,
                "--out", release / "verification_report.json",
            ])
            self.assertEqual(pv.returncode, 0, pv.stdout + "\n" + pv.stderr)
            vrep = json.loads((release / "verification_report.json").read_text(encoding="utf-8"))
            self.assertEqual(vrep["status"], "PASS")
            self.assertEqual(vrep["checks"]["gap_matrix"]["entities"], 4)
            self.assertEqual(vrep["checks"]["gap_matrix"]["rows"], 4 * 35 * 4)

            # Query CLI: long, gaps, stat-gaps and summary
            q = run_cmd([INTEG / "query_release.py", "--release-dir", release,
                         "long", "--entity-key", "USA", "--year", "2020", "--limit", "20", "--format", "json"])
            self.assertEqual(q.returncode, 0, q.stderr)
            rows = json.loads(q.stdout)
            self.assertTrue(any(r["measure"] == "GDP" and r["primary_candidate"] for r in rows))
            self.assertTrue(any(r["value_kind"] == "per_capita" and not r["usable_amount"] for r in rows))
            # multiple sector filter works
            qsec = run_cmd([INTEG / "query_release.py", "--release-dir", release,
                            "long", "--entity-key", "USA", "--year", "2020",
                            "--measure", "GVA", "--sector", "A,I,S", "--format", "json"])
            self.assertEqual(qsec.returncode, 0, qsec.stderr)
            secrows = json.loads(qsec.stdout)
            self.assertEqual(sorted({r["sector"] for r in secrows}), ["A", "I", "S"])
            # forecast protection
            qfc = run_cmd([INTEG / "query_release.py", "--release-dir", release,
                           "long", "--entity-key", "USA", "--year", "2026", "--format", "json"])
            self.assertEqual(qfc.returncode, 0, qfc.stderr)
            fcrows = json.loads(qfc.stdout)
            self.assertTrue(fcrows)
            self.assertTrue(all(r["status_class"] == "model_prediction" for r in fcrows))
            self.assertTrue(all(not r["usable_amount"] and not r["primary_candidate"] for r in fcrows))
            # zero amount protection
            qz = run_cmd([INTEG / "query_release.py", "--release-dir", release,
                          "long", "--entity-key", "USA", "--year", "2021", "--format", "json"])
            self.assertEqual(qz.returncode, 0, qz.stderr)
            zrows = json.loads(qz.stdout)
            self.assertTrue(zrows)
            self.assertTrue(all(r["zero_value_review"] is True for r in zrows))
            self.assertTrue(all(r["status_class"] == "zero_value_pending_review" for r in zrows))
            self.assertTrue(all(not r["usable_amount"] and not r["primary_candidate"] for r in zrows))
            qg = run_cmd([INTEG / "query_release.py", "--release-dir", release,
                          "gaps", "--iso3", "ABW", "--year", "2020", "--level", "0", "--format", "json"])
            self.assertEqual(qg.returncode, 0, qg.stderr)
            grows = json.loads(qg.stdout)
            self.assertEqual(len(grows), 1)
            self.assertEqual(grows[0]["gap_status"], "no_source")
            qs = run_cmd([INTEG / "query_release.py", "--release-dir", release,
                          "stat-gaps", "--iso3", "USA", "--format", "json"])
            self.assertEqual(qs.returncode, 0, qs.stderr)
            self.assertTrue(all(r["level"] == -1 for r in json.loads(qs.stdout)))

            # Coverage tables
            pc = run_cmd([
                INTEG / "build_coverage.py", "--root", root, "--release-dir", release,
                "--catalog", catalog, "--out-dir", coverage, "--batch-size", 100,
            ])
            self.assertEqual(pc.returncode, 0, pc.stdout + "\n" + pc.stderr)
            with (coverage / "00_总览统计.csv").open(encoding="utf-8-sig") as f:
                ov = {r["指标"]: r["数值"] for r in csv.DictReader(f)}
            logical_key = next(k for k in ov if k.startswith("逻辑输入分区数"))
            files_key = next(k for k in ov if k.startswith("90_long_parquet") or "parquet分区文件数" in k)
            self.assertEqual(int(ov[logical_key]), 3)
            self.assertGreater(int(ov[files_key]), int(ov[logical_key]))

            with (coverage / "08_基础223实体_年度层级缺报矩阵.csv").open(encoding="utf-8-sig") as f:
                mat = list(csv.DictReader(f))
            self.assertEqual(len(mat), 4 * 35 * 4)
            usa2020 = [r for r in mat if r["entity_key"] == "USA" and r["year"] == "2020" and r["level"] == "0"][0]
            self.assertEqual(usa2020["严格统计或汇编GDP总额"], "是")
            self.assertEqual(usa2020["完整三行业_统计"], "是")
            self.assertEqual(usa2020["仅模型或人均"], "否")
            npl2020 = [r for r in mat if r["entity_key"] == "SYN" and r["year"] == "2020" and r["level"] == "1"][0]
            self.assertEqual(npl2020["严格统计或汇编GDP总额"], "否")
            self.assertEqual(npl2020["有统计GVA总额"], "是")
            self.assertEqual(npl2020["有统计或明确派生/混合GVA总额"], "是")
            self.assertEqual(npl2020["有统计或明确派生/混合行业金额"], "否")
            self.assertEqual(npl2020["仅模型或人均"], "否")
            self.assertEqual(npl2020["缺失/覆盖状态"], "有统计GVA总额但无GDP/完整三行业")
            abw2020 = [r for r in mat if r["entity_key"] == "ABW" and r["year"] == "2020" and r["level"] == "0"][0]
            self.assertEqual(abw2020["无记录"], "是")

            with (coverage / "00_精简总览.csv").open(encoding="utf-8-sig") as f:
                comp = list(csv.DictReader(f))
            self.assertEqual(len(comp), 45)
            l1_2020 = [r for r in comp if r["层级"].startswith("1-") and r["年份口径"] == "2020"][0]
            self.assertEqual(l1_2020["仅模型或人均"], "0")
            l0_2026 = [r for r in comp if r["层级"].startswith("0-") and r["年份口径"] == "2026"][0]
            self.assertEqual(l0_2026["严格统计或汇编GDP总额"], "0")

    def test_missing_crosswalk_degrades_conservatively(self):
        with tempfile.TemporaryDirectory(prefix="test_nocw_") as tmp:
            base = Path(tmp)
            root = base / "panel"
            clean = root / "04_eurostat" / "clean"
            clean.mkdir(parents=True)
            rows = [
                row(source="TEST_EU", iso3="DEU", geo_id="DE1", geo_name="Region",
                    level=1, year=2020, value=10.0),
                row(source="TEST_EU", iso3="DEU", geo_id="DEZ", geo_name="Stat area",
                    level=-1, year=2020, value=5.0),
            ]
            pq.write_table(pa.Table.from_pandas(pd.DataFrame(rows), preserve_index=False),
                           clean / "sample.parquet")
            catalog = base / "entity_catalog.csv"
            write_catalog(catalog)
            release = base / "release"
            p = run_cmd([
                INTEG / "build_release.py", "--root", root, "--out", release,
                "--catalog", catalog, "--priority", RULES / "source_priority.csv",
                "--license-policy", RULES / "license_policy.csv",
                "--level-crosswalk", base / "missing_crosswalk.csv", "--build-id", "nocw",
            ])
            self.assertEqual(p.returncode, 0, p.stdout + "\n" + p.stderr)
            idx = list(csv.DictReader((release / "index" / "file_index.csv").open(encoding="utf-8-sig")))
            t = pq.read_table(release / idx[0]["relative_path"]).to_pydict()
            self.assertEqual(sorted(t["level"]), [-1, 1])
            self.assertEqual(sorted(t["source_level_raw"]), [-1, 1])
            self.assertEqual(set(t["level_mapped"]), {False})
            self.assertEqual(set(t["level_map_status"]), {"no_crosswalk_file_identity"})

    def test_extension_source_file_conflict(self):
        with tempfile.TemporaryDirectory(prefix="test_ext_") as tmp:
            base = Path(tmp)
            root = base / "panel"
            clean = root / "01_national" / "clean"
            clean.mkdir(parents=True)
            r = row(source="WDI", extra_orig="orig_source_file", ext_val="input_ext_value")
            df = pd.DataFrame([r])
            df = df.rename(columns={"extra_orig": "source_file", "ext_val": "ext__source_file"})
            pq.write_table(pa.Table.from_pandas(df, preserve_index=False), clean / "conflict.parquet")
            catalog = base / "entity_catalog.csv"
            write_catalog(catalog)
            release = base / "release"
            p = run_cmd([
                INTEG / "build_release.py", "--root", root, "--out", release,
                "--catalog", catalog, "--priority", RULES / "source_priority.csv",
                "--license-policy", RULES / "license_policy.csv", "--build-id", "exttest",
            ])
            self.assertEqual(p.returncode, 0, p.stdout + "\n" + p.stderr)
            schema = json.loads((release / "long" / "_schema.json").read_text(encoding="utf-8"))
            ext_names = [x["name"] for x in schema["extension_fields"]]
            self.assertIn("ext__source_file", ext_names)
            self.assertIn("ext__ext__source_file", ext_names)
            idx = list(csv.DictReader((release / "index" / "file_index.csv").open(encoding="utf-8-sig")))
            t = pq.read_table(release / idx[0]["relative_path"]).to_pydict()
            self.assertEqual(t["source_file"], ["01_national/clean/conflict.parquet"])
            self.assertEqual(t["ext__source_file"], ["input_ext_value"])
            self.assertEqual(t["ext__ext__source_file"], ["orig_source_file"])

    def test_query_restricted_empty_and_multi_sector_filters(self):
        with tempfile.TemporaryDirectory(prefix="test_query_") as tmp:
            base = Path(tmp)
            root = base / "panel"
            create_panel(root)
            extra_restricted = [
                ("11_asia", "11_asia/clean/geda_example.parquet", "geda", "geda", 2005),
                ("10_latam", "10_latam/clean/cepalstat_example.parquet", "cepalstat_subnat", "cepal", 2010),
                ("06_github", "06_github/clean/gennaioli_example.parquet", "gennaioli2014", "gennaioli", 2010),
                ("07_china", "07_china/clean/china_example.parquet", "RDB_GDP_CN", "china_internal", 2020),
            ]
            for sd, relfile, src, geo, yr in extra_restricted:
                rr = [row(source=src, geo_id=geo, geo_name="Synthetic restricted area",
                          iso3="SYN", level=0, year=yr, value=7.0, status="compiled")]
                fp = root / relfile
                fp.parent.mkdir(parents=True, exist_ok=True)
                pq.write_table(pa.Table.from_pandas(pd.DataFrame(rr), preserve_index=False), fp)
            catalog = base / "entity_catalog.csv"
            write_catalog(catalog)
            release = base / "release"
            p = run_cmd([
                INTEG / "build_release.py", "--root", root, "--out", release,
                "--catalog", catalog, "--priority", RULES / "source_priority.csv",
                "--license-policy", RULES / "license_policy.csv", "--build-id", "restricted_query",
            ])
            self.assertEqual(p.returncode, 0, p.stdout + "\n" + p.stderr)
            qempty = run_cmd([INTEG / "query_release.py", "--release-dir", release,
                              "long", "--source-dir", "11_asia", "--source", "geda",
                              "--exclude-restricted", "--format", "json"])
            self.assertEqual(qempty.returncode, 0, qempty.stderr)
            self.assertEqual(qempty.stdout.strip(), "[]")
            qnr = run_cmd([INTEG / "query_release.py", "--release-dir", release,
                           "long", "--source-dir", "11_asia", "--exclude-restricted",
                           "--format", "json"])
            self.assertEqual(qnr.returncode, 0, qnr.stderr)
            rows = json.loads(qnr.stdout)
            self.assertTrue(rows)
            self.assertFalse(any(r["source"] == "geda" for r in rows))
            qall = run_cmd([INTEG / "query_release.py", "--release-dir", release,
                            "long", "--source-dir", "11_asia", "--source", "geda",
                            "--format", "json"])
            self.assertEqual(qall.returncode, 0, qall.stderr)
            self.assertEqual(len(json.loads(qall.stdout)), 1)
            # Every restricted source/file pattern is excluded by --exclude-restricted
            for sd, src in [("11_asia", "geda"), ("10_latam", "cepalstat_subnat"),
                            ("06_github", "gennaioli2014"), ("07_china", "RDB_GDP_CN")]:
                qr = run_cmd([INTEG / "query_release.py", "--release-dir", release,
                              "long", "--source-dir", sd, "--exclude-restricted", "--format", "json"])
                self.assertEqual(qr.returncode, 0, qr.stderr)
                rr = json.loads(qr.stdout)
                if sd == "11_asia":
                    self.assertFalse(any(x["source"] == "geda" for x in rr))
                else:
                    self.assertEqual(rr, [], f"{sd} restricted rows should be excluded")
            qsec = run_cmd([INTEG / "query_release.py", "--release-dir", release,
                            "long", "--entity-key", "USA", "--year", "2020",
                            "--measure", "GVA", "--sector", "A,I,S", "--format", "json"])
            self.assertEqual(qsec.returncode, 0, qsec.stderr)
            self.assertEqual(sorted(r["sector"] for r in json.loads(qsec.stdout)), ["A", "I", "S"])

    def test_verify_detects_tampering_and_duplicate_keys(self):
        with tempfile.TemporaryDirectory(prefix="test_tamper_") as tmp:
            base = Path(tmp)
            root = base / "panel"
            create_panel(root)
            catalog = base / "entity_catalog.csv"
            write_catalog(catalog)
            release = base / "release"
            p = run_cmd([
                INTEG / "build_release.py", "--root", root, "--out", release,
                "--catalog", catalog, "--priority", RULES / "source_priority.csv",
                "--license-policy", RULES / "license_policy.csv",
                "--max-part-rows", 2, "--build-id", "tamper_base",
            ])
            self.assertEqual(p.returncode, 0, p.stdout + "\n" + p.stderr)
            pv = run_cmd([INTEG / "verify_release.py", "--root", root, "--release", release,
                          "--out", release / "verify.json"])
            self.assertEqual(pv.returncode, 0, pv.stdout + pv.stderr)
            rel1 = base / "release_tampered_part"
            shutil.copytree(release, rel1)
            idx = list(csv.DictReader((rel1 / "index" / "file_index.csv").open(encoding="utf-8-sig")))
            part = rel1 / idx[0]["relative_path"]
            part.write_bytes(part.read_bytes() + b"tamper")
            pv1 = run_cmd([INTEG / "verify_release.py", "--root", root, "--release", rel1,
                           "--out", base / "v1.json"])
            self.assertNotEqual(pv1.returncode, 0)
            rep1 = json.loads((base / "v1.json").read_text(encoding="utf-8"))
            self.assertEqual(rep1["status"], "FAIL")
            self.assertTrue(any("hash" in e.lower() or "index" in e.lower() for e in rep1["errors"]))
            rel2 = base / "release_tampered_index"
            shutil.copytree(release, rel2)
            idxp = rel2 / "index" / "file_index.csv"
            irows = list(csv.DictReader(idxp.open(encoding="utf-8-sig")))
            irows[0]["sha256"] = "0" * 64
            with idxp.open("w", encoding="utf-8-sig", newline="") as f:
                w = csv.DictWriter(f, fieldnames=list(irows[0].keys()))
                w.writeheader(); w.writerows(irows)
            pv2 = run_cmd([INTEG / "verify_release.py", "--root", root, "--release", rel2,
                           "--out", base / "v2.json"])
            self.assertNotEqual(pv2.returncode, 0)
            rep2 = json.loads((base / "v2.json").read_text(encoding="utf-8"))
            self.assertTrue(any("index" in e.lower() for e in rep2["errors"]))
            rootdup = base / "panel_dup"
            create_panel(rootdup)
            wdip = rootdup / "01_national" / "clean" / "wdi.parquet"
            df = pd.read_parquet(wdip)
            df = pd.concat([df, df.iloc[[0]]], ignore_index=True)
            pq.write_table(pa.Table.from_pandas(df, preserve_index=False), wdip)
            reldup = base / "release_dup"
            pdres = run_cmd([
                INTEG / "build_release.py", "--root", rootdup, "--out", reldup,
                "--catalog", catalog, "--priority", RULES / "source_priority.csv",
                "--license-policy", RULES / "license_policy.csv", "--build-id", "dup_test",
            ])
            self.assertEqual(pdres.returncode, 0, pdres.stdout + "\n" + pdres.stderr)
            pvd = run_cmd([INTEG / "verify_release.py", "--root", rootdup, "--release", reldup,
                           "--out", base / "vd.json"])
            self.assertNotEqual(pvd.returncode, 0)
            repd = json.loads((base / "vd.json").read_text(encoding="utf-8"))
            self.assertGreater(repd["checks"]["long_duplicate_keys"]["duplicate_rows"], 0)

    def test_output_safety_guards(self):
        with tempfile.TemporaryDirectory(prefix="test_safe_") as tmp:
            base = Path(tmp)
            root = base / "panel"
            create_panel(root)
            catalog = base / "entity_catalog.csv"
            write_catalog(catalog)
            before = {p.relative_to(root).as_posix(): p.read_bytes()
                      for p in root.rglob("*") if p.is_file()}
            p1 = run_cmd([
                INTEG / "build_release.py", "--root", root, "--out", root / "inside_out",
                "--catalog", catalog, "--license-policy", RULES / "license_policy.csv",
            ])
            self.assertNotEqual(p1.returncode, 0)
            self.assertIn("OUTPUT SAFETY ERROR", (p1.stdout + p1.stderr))
            unrelated = base / "unrelated"
            unrelated.mkdir()
            (unrelated / "keep.txt").write_text("keep", encoding="utf-8")
            p2 = run_cmd([
                INTEG / "build_release.py", "--root", root, "--out", unrelated,
                "--catalog", catalog, "--license-policy", RULES / "license_policy.csv",
            ])
            self.assertNotEqual(p2.returncode, 0)
            self.assertTrue((unrelated / "keep.txt").exists())
            after = {p.relative_to(root).as_posix(): p.read_bytes()
                     for p in root.rglob("*") if p.is_file()}
            self.assertEqual(before, after)
            inner_work = REPO / "pipeline" / "integration" / "_should_not_exist"
            p3 = run_cmd([INTEG / "minimal_example.py", "--work", inner_work])
            self.assertNotEqual(p3.returncode, 0)
            self.assertFalse(inner_work.exists())

    def test_empty_panel_allow_empty_build(self):
        with tempfile.TemporaryDirectory(prefix="test_empty_") as tmp:
            base = Path(tmp)
            root = base / "panel"
            root.mkdir()
            catalog = base / "entity_catalog.csv"
            release = base / "release"
            write_catalog(catalog)
            p = run_cmd([
                INTEG / "build_release.py", "--root", root, "--out", release,
                "--catalog", catalog, "--priority", RULES / "source_priority.csv",
                "--license-policy", RULES / "license_policy.csv",
                "--allow-empty", "--build-id", "empty_test",
            ])
            self.assertEqual(p.returncode, 0, p.stdout + "\n" + p.stderr)
            manifest = json.loads((release / "manifest" / "release_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["counts"]["long_rows"], 0)
            gap_path = release / "gaps" / "entity_year_level_gaps.parquet"
            self.assertTrue(gap_path.exists())
            gaps = pq.read_table(gap_path).to_pylist()
            self.assertEqual(len(gaps), 4 * 35 * 4)
            self.assertEqual({g["gap_status"] for g in gaps}, {"no_source"})
            pv = run_cmd([INTEG / "verify_release.py", "--root", root, "--release", release,
                          "--out", release / "verification_report.json"])
            self.assertEqual(pv.returncode, 0, pv.stdout + "\n" + pv.stderr)
            self.assertEqual(json.loads((release / "verification_report.json").read_text(encoding="utf-8"))["status"], "PASS")


if __name__ == "__main__":
    unittest.main(verbosity=2)
