#!/usr/bin/env python3
"""Independent regression tests for update_check.py.

Every test uses its own tempfile.TemporaryDirectory. No test writes outside
that directory. Run with: python -I -B test_update_check.py -v
"""
from __future__ import annotations

import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
MAINT_DIR = REPO_ROOT / "pipeline" / "maintenance"
sys.path.insert(0, str(MAINT_DIR))
import update_check as uc  # noqa: E402

SCRIPT = MAINT_DIR / "update_check.py"
INVENTORY_HEADER = [
    "clean_table", "dataset_name", "years", "source_ids", "provider",
    "license_evidence_url", "redistribution", "redistribution_code", "notes",
]


def _write_parquet(path: Path, table: pa.Table) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, path)


def _alpha_table() -> pa.Table:
    return pa.table({
        "source": ["WDI", "WDI", "WDI", "WDI"],
        "geo_id": ["AAA", "AAA", "AAA", "BBB"],
        "geo_name": ["Alpha", "Alpha", "Alpha", "Beta"],
        "iso3": ["AAA", "AAA", "AAA", "BBB"],
        "level": [0, 0, 0, 0],
        "parent_id": [None, None, None, None],
        "year": [2020, 2020, 2021, 2020],
        "sector": ["TOTAL", "TOTAL", "TOTAL", "TOTAL"],
        "measure": ["GDP", "GDP_PC", "GDP", "GDP"],
        "price": ["current", "current", "current", "current"],
        "unit": ["USD_million", "USD_per_capita", "USD_million", "USD_million"],
        "value": [987654.321, 1234.5, 100000.0, 200000.0],
        "status": ["observed", "observed", "observed", "observed"],
        "currency": ["USD", "USD", "USD", "USD"],
        "is_estimate": ["0", "0", "0", "0"],
        "is_projection": ["0", "0", "0", "0"],
    })


def _beta_table() -> pa.Table:
    return pa.table({
        "source": ["RDB_GDP_CN", "RDB_GDP_CN"],
        "geo_id": ["CHN", "CHN"],
        "geo_name": ["China", "China"],
        "iso3": ["CHN", "CHN"],
        "level": [0, 0],
        "parent_id": [None, None],
        "year": [2020, 2021],
        "sector": ["TOTAL", "TOTAL"],
        "measure": ["GDP", "GDP"],
        "price": ["current", "current"],
        "unit": ["CNY_10000", "CNY_10000"],
        "value": [500.0, 600.0],
        "status": ["official_yearbook", "official_yearbook"],
        "currency": ["CNY", "CNY"],
        "is_estimate": ["0", "0"],
        "is_projection": ["0", "0"],
    })


def _write_inventory(root: Path, override: dict | None = None) -> None:
    override = override or {}
    rows = [
        {
            "clean_table": "01_national/clean/alpha.parquet",
            "dataset_name": "Fixture Alpha",
            "years": "2020-2021",
            "source_ids": "WDI",
            "provider": "Fixture Provider",
            "license_evidence_url": "https://example.invalid/alpha",
            "redistribution": "Fixture attribution terms",
            "redistribution_code": override.get("alpha_code", "allowed_with_attribution"),
            "notes": "fixture",
        },
        {
            "clean_table": "07_china/clean/beta.parquet",
            "dataset_name": "Fixture Beta",
            "years": "2020-2021",
            "source_ids": "CN_INTERNAL_PANELS",
            "provider": "Fixture Internal",
            "license_evidence_url": "07_china/docs/SOURCES_AND_LICENCE.md",
            "redistribution": "Fixture internal only",
            "redistribution_code": override.get("beta_code", "internal_do_not_publish"),
            "notes": "fixture restricted",
        },
    ]
    p = root / uc.INVENTORY_REL
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=INVENTORY_HEADER)
        w.writeheader()
        w.writerows(rows)


def make_fixture(root: Path) -> dict:
    alpha = root / "01_national/clean/alpha.parquet"
    beta = root / "07_china/clean/beta.parquet"
    _write_parquet(alpha, _alpha_table())
    _write_parquet(beta, _beta_table())
    _write_inventory(root)

    rdir = root / uc.RELEASE_REL
    (rdir / "long/by_source/01_national/alpha__p").mkdir(parents=True, exist_ok=True)
    (rdir / "long/by_source/07_china/beta__p").mkdir(parents=True, exist_ok=True)
    part_a = rdir / "long/by_source/01_national/alpha__p/part-00000.parquet"
    part_b = rdir / "long/by_source/07_china/beta__p/part-00000.parquet"
    _write_parquet(part_a, pa.table({"source": ["WDI"], "year": [2020], "value": [1.0]}))
    _write_parquet(part_b, pa.table({"source": ["RDB_GDP_CN"], "year": [2020], "value": [2.0]}))

    schema_obj = {
        "schema_version": "1.0",
        "standard_fields": [
            {"name": "source", "type": "string"},
            {"name": "geo_id", "type": "string"},
            {"name": "geo_name", "type": "string"},
            {"name": "iso3", "type": "string"},
            {"name": "level", "type": "int8"},
            {"name": "parent_id", "type": "string"},
            {"name": "year", "type": "int16"},
            {"name": "sector", "type": "string"},
            {"name": "measure", "type": "string"},
            {"name": "price", "type": "string"},
            {"name": "unit", "type": "string"},
            {"name": "value", "type": "double"},
            {"name": "status", "type": "string"},
        ],
        "derived_fields": [
            {"name": "source_dir", "type": "string"},
            {"name": "source_file", "type": "string"},
            {"name": "value_kind", "type": "string"},
        ],
        "extension_fields": [{"name": "currency", "type": "string"}],
    }
    schema_path = rdir / "long/_schema.json"
    schema_path.parent.mkdir(parents=True, exist_ok=True)
    schema_path.write_text(json.dumps(schema_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    alpha_sha = uc.sha256_file(alpha)
    beta_sha = uc.sha256_file(beta)

    manifest = {
        "build_id": "fixture_v1",
        "built_at_utc": "2026-01-01T00:00:00+00:00",
        "schema_version": "1.0",
        "counts": {
            "build_id": "fixture_v1",
            "clean_files_found": 2,
            "clean_files_valid_schema": 2,
            "clean_files_rejected": 0,
            "rows_raw": 6,
            "rows_valid": 6,
            "long_rows": 6,
            "unmatched_entity_rows": 0,
        },
        "licenses": {
            "restricted_files": [{
                "source_dir": "07_china",
                "relative_path": "07_china/clean/beta.parquet",
                "sha256": beta_sha,
                "license_status": "restricted_local_only",
                "license_note": "fixture internal only",
            }],
            "review_required_files": [{
                "source_dir": "01_national",
                "relative_path": "01_national/clean/alpha.parquet",
                "sha256": alpha_sha,
                "license_status": "review_required",
                "license_note": "fixture review required",
            }],
        },
        "public_release_status": uc.INTERNAL_ONLY_STATUS,
        "public_release_warning": "fixture internal only",
    }
    manifest_path = rdir / "manifest/release_manifest.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    index_rows = [
        {
            "relative_path": "long/by_source/01_national/alpha__p/part-00000.parquet",
            "source_dir": "01_national",
            "source_file": "01_national/clean/alpha.parquet",
            "source_file_sha256": alpha_sha,
            "partition_key": "alpha__p",
            "license_status": "review_required",
            "license_note": "fixture review required",
            "rows": "4",
            "bytes": str(part_a.stat().st_size),
            "sha256": uc.sha256_file(part_a),
            "min_year": "2020",
            "max_year": "2021",
            "kind": "long",
        },
        {
            "relative_path": "long/by_source/07_china/beta__p/part-00000.parquet",
            "source_dir": "07_china",
            "source_file": "07_china/clean/beta.parquet",
            "source_file_sha256": beta_sha,
            "partition_key": "beta__p",
            "license_status": "restricted_local_only",
            "license_note": "fixture internal only",
            "rows": "2",
            "bytes": str(part_b.stat().st_size),
            "sha256": uc.sha256_file(part_b),
            "min_year": "2020",
            "max_year": "2021",
            "kind": "long",
        },
    ]
    index_path = rdir / "index/file_index.csv"
    index_path.parent.mkdir(parents=True, exist_ok=True)
    with index_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(index_rows[0].keys()))
        w.writeheader()
        w.writerows(index_rows)

    output_rows = [
        {"relative_path": "long/_schema.json", "bytes": str(schema_path.stat().st_size), "sha256": uc.sha256_file(schema_path)},
        {"relative_path": index_rows[0]["relative_path"], "bytes": index_rows[0]["bytes"], "sha256": index_rows[0]["sha256"]},
        {"relative_path": index_rows[1]["relative_path"], "bytes": index_rows[1]["bytes"], "sha256": index_rows[1]["sha256"]},
    ]
    hashes_path = rdir / "manifest/output_hashes.csv"
    with hashes_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["relative_path", "bytes", "sha256"])
        w.writeheader()
        w.writerows(output_rows)

    return {
        "alpha": alpha, "beta": beta, "part_a": part_a, "part_b": part_b,
        "inventory": root / uc.INVENTORY_REL,
    }


class UpdateCheckRegressionTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="gdp_update_check_")
        self.root = Path(self._tmp.name)
        self.paths = make_fixture(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def _base_snapshot(self) -> dict:
        return uc.build_snapshot(self.root, label="fixture_v1")

    def _codes(self, report: dict) -> set[str]:
        return {f["code"] for f in report["findings"]}

    def _rewrite_alpha(self, table: pa.Table) -> None:
        pq.write_table(table, self.paths["alpha"])

    def test_same_version_zero_diff_and_cli_verify(self):
        base = self._base_snapshot()
        current = self._base_snapshot()
        report = uc.compare_snapshots(base, current)
        self.assertTrue(report["identical"])
        self.assertEqual(report["counts"]["total"], 0)

        base_path = self.root / "baseline.json"
        uc.write_json(base_path, base)
        proc = subprocess.run(
            [sys.executable, "-I", "-B", str(SCRIPT), "verify", "--root", str(self.root), "--baseline", str(base_path)],
            cwd=str(self.root), capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("NO DRIFT", proc.stdout)

    def test_single_value_edit_is_silent_value_revision(self):
        base = self._base_snapshot()
        t = pq.read_table(self.paths["alpha"])
        values = t["value"].to_pylist()
        values[0] = 999999.999
        self._rewrite_alpha(t.set_column(t.schema.get_field_index("value"), "value", pa.array(values, type=pa.float64())))
        current = self._base_snapshot()
        report = uc.compare_snapshots(base, current)
        self.assertIn("silent_value_revision", self._codes(report))
        f = next(x for x in report["findings"] if x["code"] == "silent_value_revision")
        self.assertEqual(f["severity"], "critical")
        self.assertIn("2020", f["details"]["changed_years"])
        text = json.dumps(report, ensure_ascii=False)
        self.assertNotIn("987654.321", text)
        self.assertNotIn("999999.999", text)

        base_path = self.root / "baseline.json"
        current_path = self.root / "current.json"
        report_path = self.root / "report.json"
        uc.write_json(base_path, base)
        uc.write_json(current_path, current)
        proc = subprocess.run(
            [sys.executable, "-I", "-B", str(SCRIPT), "compare", "--baseline", str(base_path),
             "--current", str(current_path), "--report", str(report_path)],
            cwd=str(self.root), capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertTrue(report_path.is_file())

    def test_delete_source_is_detected(self):
        base = self._base_snapshot()
        self.paths["alpha"].unlink()
        current = self._base_snapshot()
        report = uc.compare_snapshots(base, current)
        self.assertIn("source_file_missing", self._codes(report))
        self.assertGreaterEqual(report["counts"]["critical"], 1)

    def test_currency_error_is_detected(self):
        base = self._base_snapshot()
        t = pq.read_table(self.paths["alpha"])
        cur = t["currency"].to_pylist()
        cur[0] = "EUR"
        self._rewrite_alpha(t.set_column(t.schema.get_field_index("currency"), "currency", pa.array(cur, type=pa.string())))
        current = self._base_snapshot()
        report = uc.compare_snapshots(base, current)
        self.assertIn("unit_or_currency_changed", self._codes(report))
        self.assertIn("currency_counts", next(x for x in report["findings"] if x["code"] == "unit_or_currency_changed")["details"])

    def test_unit_swap_is_detected(self):
        base = self._base_snapshot()
        t = pq.read_table(self.paths["alpha"])
        units = t["unit"].to_pylist()
        units[0] = "EUR_million"
        self._rewrite_alpha(t.set_column(t.schema.get_field_index("unit"), "unit", pa.array(units, type=pa.string())))
        current = self._base_snapshot()
        report = uc.compare_snapshots(base, current)
        self.assertIn("unit_or_currency_changed", self._codes(report))
        self.assertIn("key_set_changed", self._codes(report))

    def test_license_tightening_detected_and_unknown_not_public(self):
        base = self._base_snapshot()
        _write_inventory(self.root, override={"alpha_code": "restricted_no_redistribution"})
        current = self._base_snapshot()
        report = uc.compare_snapshots(base, current)
        self.assertIn("license_tightened", self._codes(report))
        alpha = next(s for s in current["sources"] if s["clean_table"].endswith("alpha.parquet"))
        self.assertEqual(alpha["license"]["effective_tier"], "restricted_local_only")
        self.assertFalse(alpha["license"]["public_release_cleared"])

        _write_inventory(self.root, override={"alpha_code": "mystery_new_terms"})
        unknown = self._base_snapshot()
        alpha_u = next(s for s in unknown["sources"] if s["clean_table"].endswith("alpha.parquet"))
        self.assertTrue(alpha_u["license"]["unknown"])
        self.assertEqual(alpha_u["license"]["policy_rank"], 5)
        self.assertEqual(alpha_u["license"]["effective_code"], "unknown_not_public")
        self.assertFalse(alpha_u["license"]["public_release_cleared"])
        rep_u = uc.compare_snapshots(base, unknown)
        self.assertIn("license_unknown_not_public", self._codes(rep_u))
        self.assertIn("license_tightened", self._codes(rep_u))

    def test_schema_change_is_detected(self):
        base = self._base_snapshot()
        t = pq.read_table(self.paths["alpha"])
        t = t.append_column("extra_col", pa.array(["x"] * t.num_rows, type=pa.string()))
        self._rewrite_alpha(t)
        current = self._base_snapshot()
        report = uc.compare_snapshots(base, current)
        self.assertIn("schema_changed", self._codes(report))
        f = next(x for x in report["findings"] if x["code"] == "schema_changed")
        self.assertIn("extra_col", f["details"]["added"])

    def test_missing_reporting_is_detected(self):
        base = self._base_snapshot()
        t = pq.read_table(self.paths["alpha"])
        # Drop the BBB/2020 row, but keep 2020 present via AAA rows.
        mask = [not (g == "BBB" and y == 2020) for g, y in zip(t["geo_id"].to_pylist(), t["year"].to_pylist())]
        self._rewrite_alpha(t.filter(pa.array(mask, type=pa.bool_())))
        current = self._base_snapshot()
        report = uc.compare_snapshots(base, current)
        self.assertIn("rows_decreased", self._codes(report))
        self.assertIn("year_rows_decreased", self._codes(report))

    def test_release_file_tamper_and_unregistered_file_are_detected(self):
        base = self._base_snapshot()
        with self.paths["part_a"].open("ab") as f:
            f.write(b"tamper")
        # New clean parquet not listed in inventory: unknown licence, not public.
        extra = self.root / "01_national/clean/unregistered.parquet"
        _write_parquet(extra, _alpha_table().slice(0, 1))
        current = self._base_snapshot()
        report = uc.compare_snapshots(base, current)
        codes = self._codes(report)
        self.assertIn("release_file_integrity_failed", codes)
        self.assertIn("unregistered_clean_file_added", codes)
        self.assertGreaterEqual(report["counts"]["critical"], 2)

    def test_removed_inventory_source_is_detected(self):
        base = self._base_snapshot()
        # Remove beta from inventory and from disk; alpha remains.
        _write_inventory(self.root, override={})
        inv = self.paths["inventory"]
        rows = uc.read_csv_rows(inv)
        rows = [r for r in rows if not r["clean_table"].endswith("beta.parquet")]
        with inv.open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=INVENTORY_HEADER)
            w.writeheader()
            w.writerows(rows)
        self.paths["beta"].unlink()
        current = self._base_snapshot()
        report = uc.compare_snapshots(base, current)
        self.assertIn("source_removed", self._codes(report))

    def _rewrite_csv(self, path: Path, rows: list[dict]) -> None:
        with path.open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)

    def test_same_year_value_swap_between_countries_is_detected(self):
        base = self._base_snapshot()
        t = pq.read_table(self.paths["alpha"])
        values = t["value"].to_pylist()
        self.assertEqual(values[0], 987654.321)
        self.assertEqual(values[3], 200000.0)
        # Same year, same rows, same keys, same total: only key-value pairing changed.
        values[0], values[3] = values[3], values[0]
        self._rewrite_alpha(t.set_column(t.schema.get_field_index("value"), "value", pa.array(values, type=pa.float64())))
        current = self._base_snapshot()
        report = uc.compare_snapshots(base, current)
        codes = self._codes(report)
        self.assertIn("silent_value_revision", codes)
        f = next(x for x in report["findings"] if x["code"] == "silent_value_revision")
        self.assertEqual(f["details"]["changed_years"], ["2020"])
        self.assertGreaterEqual(report["counts"]["critical"], 1)

    def test_same_year_entity_substitution_with_same_amount_is_detected(self):
        base = self._base_snapshot()
        t = pq.read_table(self.paths["alpha"])
        idx = 0
        replacements = {
            "geo_id": "ZZZ",
            "geo_name": "Zeta",
            "iso3": "ZZZ",
        }
        for col, value in replacements.items():
            arr = t[col].to_pylist()
            arr[idx] = value
            t = t.set_column(t.schema.get_field_index(col), col, pa.array(arr, type=t.schema.field(col).type))
        self._rewrite_alpha(t)
        current = self._base_snapshot()
        report = uc.compare_snapshots(base, current)
        codes = self._codes(report)
        self.assertIn("key_set_changed", codes)
        self.assertIn("identity_substitution_suspected", codes)
        f = next(x for x in report["findings"] if x["code"] == "identity_substitution_suspected")
        self.assertEqual(f["details"]["changed_years"], ["2020"])
        self.assertEqual(report["counts"]["critical"] > 0, True)

    def test_duplicate_key_cancelling_missing_row_is_detected(self):
        base = self._base_snapshot()
        t = pq.read_table(self.paths["alpha"])
        geo = t["geo_id"].to_pylist()
        year = t["year"].to_pylist()
        keep = [not (g == "BBB" and y == 2020) for g, y in zip(geo, year)]
        filtered = t.filter(pa.array(keep, type=pa.bool_()))
        duplicated = t.slice(0, 1)  # duplicate an existing AAA/2020 row in the same year
        self._rewrite_alpha(pa.concat_tables([filtered, duplicated]))
        current = self._base_snapshot()
        self.assertEqual(current["sources"][0]["rows"], base["sources"][0]["rows"])
        report = uc.compare_snapshots(base, current)
        codes = self._codes(report)
        self.assertIn("duplicate_key_rows_detected", codes)
        self.assertIn("duplicate_key_cancellation_suspected", codes)
        self.assertIn("year_duplicate_key_cancellation_suspected", codes)
        self.assertGreaterEqual(report["counts"]["critical"], 3)

    def test_missing_and_unknown_licence_is_never_public(self):
        base = self._base_snapshot()
        # Missing inventory code: unknown, stricter than release review_required.
        _write_inventory(self.root, override={"alpha_code": ""})
        missing = self._base_snapshot()
        alpha = next(s for s in missing["sources"] if s["clean_table"].endswith("alpha.parquet"))
        self.assertTrue(alpha["license"]["unknown"])
        self.assertEqual(alpha["license"]["effective_code"], "unknown_not_public")
        self.assertFalse(alpha["license"]["public_release_cleared"])
        report = uc.compare_snapshots(base, missing)
        self.assertIn("license_unknown_not_public", self._codes(report))
        self.assertIn("license_tightened", self._codes(report))

        # Missing release licence listing is also unknown, even if inventory looks open.
        _write_inventory(self.root)
        mp = self.root / uc.RELEASE_REL / "manifest/release_manifest.json"
        manifest = uc.read_json(mp)
        manifest["licenses"]["review_required_files"] = []
        mp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        no_release_entry = self._base_snapshot()
        alpha2 = next(s for s in no_release_entry["sources"] if s["clean_table"].endswith("alpha.parquet"))
        self.assertTrue(alpha2["license"]["unknown"])
        self.assertEqual(alpha2["license"]["policy_rank"], 5)
        self.assertFalse(alpha2["license"]["public_release_cleared"])
        report2 = uc.compare_snapshots(base, no_release_entry)
        self.assertIn("license_unknown_not_public", self._codes(report2))

    def test_extra_physical_long_partition_and_duplicate_physical_index_are_detected(self):
        base = self._base_snapshot()
        extra = self.root / uc.RELEASE_REL / "long/by_source/01_national/UNREGISTERED.parquet"
        _write_parquet(extra, pa.table({"x": [1]}))
        index = self.root / uc.RELEASE_REL / "index/file_index.csv"
        rows = uc.read_csv_rows(index)
        alias = dict(rows[0])
        alias["relative_path"] = "long/by_source/./01_national/alpha__p/part-00000.parquet"
        self._rewrite_csv(index, rows + [alias])
        current = self._base_snapshot()
        self.assertEqual(current["release"]["long_by_source_physical_count"], 3)
        self.assertEqual(current["release"]["long_by_source_unregistered_count"], 1)
        self.assertEqual(current["release"]["long_by_source_duplicate_physical_entries"], 1)
        issue_codes = {x["code"] for x in current["input_issues"]}
        self.assertIn("release_long_unregistered_partition", issue_codes)
        self.assertIn("release_index_duplicate_physical_file", issue_codes)
        report = uc.compare_snapshots(base, current)
        codes = self._codes(report)
        self.assertIn("release_long_unregistered_partition_added", codes)
        self.assertIn("release_index_duplicate_physical_file", codes)
        self.assertGreaterEqual(report["counts"]["critical"], 2)

    def test_registry_empty_and_traversal_paths_are_rejected(self):
        base = self._base_snapshot()
        hashes = self.root / uc.RELEASE_REL / "manifest/output_hashes.csv"
        rows = uc.read_csv_rows(hashes)
        rows.append({"relative_path": "", "bytes": "1", "sha256": "0" * 64})
        rows.append({"relative_path": "../outside.parquet", "bytes": "1", "sha256": "0" * 64})
        self._rewrite_csv(hashes, rows)
        inv = self.paths["inventory"]
        inv_rows = uc.read_csv_rows(inv)
        inv_rows.append({
            "clean_table": "../outside_clean.parquet", "dataset_name": "Escape",
            "years": "2020-2020", "source_ids": "X", "provider": "X",
            "license_evidence_url": "", "redistribution": "", "redistribution_code": "",
            "notes": "",
        })
        self._rewrite_csv(inv, inv_rows)
        current = self._base_snapshot()
        issue_codes = {x["code"] for x in current["input_issues"]}
        self.assertIn("release_unsafe_path", issue_codes)
        self.assertIn("inventory_unsafe_path", issue_codes)
        report = uc.compare_snapshots(base, current)
        self.assertIn("snapshot_input_issue", self._codes(report))
        self.assertGreaterEqual(report["counts"]["critical"], 2)

    def _sync_index_source_sha(self, clean_table: str) -> None:
        new_sha = uc.sha256_file(self.paths["alpha"])
        index = self.root / uc.RELEASE_REL / "index/file_index.csv"
        rows = uc.read_csv_rows(index)
        for row in rows:
            if row["source_file"] == clean_table:
                row["source_file_sha256"] = new_sha
        self._rewrite_csv(index, rows)

    def test_row_reorder_changes_physical_hash_but_not_semantics(self):
        base = self._base_snapshot()
        t = pq.read_table(self.paths["alpha"])
        self._rewrite_alpha(t.slice(0, t.num_rows).take(pa.array(list(range(t.num_rows - 1, -1, -1)), type=pa.int64())))
        # Keep the formal release index link in sync so this test isolates the
        # clean-file physical-hash vs semantic-fingerprint distinction.
        self._sync_index_source_sha("01_national/clean/alpha.parquet")
        current = self._base_snapshot()
        report = uc.compare_snapshots(base, current)
        self.assertNotEqual(base["sources"][0]["sha256"], current["sources"][0]["sha256"])
        op = base["sources"][0]["data_profile"]
        np_ = current["sources"][0]["data_profile"]
        self.assertEqual(op["key_digest"], np_["key_digest"])
        self.assertEqual(op["value_digest"], np_["value_digest"])
        self.assertEqual(op["semantic_digest"], np_["semantic_digest"])
        codes = self._codes(report)
        self.assertIn("file_hash_changed", codes)
        self.assertIn("file_bytes_changed_semantics_same", codes)
        self.assertNotIn("silent_value_revision", codes)
        self.assertEqual(report["counts"]["critical"], 0)
        self.assertEqual(uc.report_exit_code(report, "critical"), 0)

    def test_tmp_and_work_are_not_scanned_and_counts_are_distinct(self):
        (self.root / "_tmp").mkdir()
        (self.root / "_work").mkdir()
        _write_parquet(self.root / "_tmp/junk.parquet", pa.table({"x": [1]}))
        _write_parquet(self.root / "_work/junk.parquet", pa.table({"x": [1]}))
        snap = self._base_snapshot()
        s = snap["summary"]
        self.assertEqual(s["source_count"], 2)
        self.assertEqual(s["unregistered_clean_files"], 0)
        self.assertEqual(s["registered_long_partition_count"], 2)
        self.assertEqual(s["physical_long_partition_count"], 2)
        self.assertEqual(s["unregistered_long_partition_count"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
