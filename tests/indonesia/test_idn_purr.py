#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Synthetic pytest/unittest coverage for the portable Indonesian PURR conversion.

All CSV inputs and output directories are created inside a unique temporary
directory. No upstream data or downloaded code is read.
Run with: python -I -B tests/indonesia/test_idn_purr.py -v
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
PIPE = REPO_ROOT / "pipeline" / "indonesia"
sys.path.insert(0, str(PIPE))

import build_idn_purr as idn  # noqa: E402
import verify_idn_purr as ver  # noqa: E402

SCRIPT = PIPE / "build_idn_purr.py"


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def _fixed_rows() -> list[dict]:
    return [
        {
            "district_id": "1101", "district_name_2000": "ACEH SELATAN", "province_canonical": "ACEH",
            "year": 2000, "oil_excluded": False, "table_type": "nominal", "base_year": None,
            "value_standardized": 1000.0, "is_child_aggregate": False,
            "is_pre_split_aggregate": False, "is_provisional": False,
            "bps_code": 1101, "district_num": 1, "unit": "juta rupiah", "unit_multiplier": 1000000.0,
            "match_status": "matched", "source_file": "synthetic.csv", "source_priority": 1,
        },
        {
            "district_id": "1102", "district_name_2000": "ACEH TENGGARA", "province_canonical": "ACEH",
            "year": 2005, "oil_excluded": True, "table_type": "real", "base_year": 2000.0,
            "value_standardized": 2000.0, "is_child_aggregate": False,
            "is_pre_split_aggregate": False, "is_provisional": True,
            "bps_code": 1102, "district_num": 2, "unit": "juta rupiah", "unit_multiplier": 1000000.0,
            "match_status": "matched_province_fallback", "source_file": "synthetic.csv", "source_priority": 2,
        },
        {
            "district_id": "1103", "district_name_2000": "ACEH TIMUR", "province_canonical": "ACEH",
            "year": 2008, "oil_excluded": False, "table_type": "nominal", "base_year": None,
            "value_standardized": 3000.0, "is_child_aggregate": False,
            "is_pre_split_aggregate": True, "is_provisional": True,
            "bps_code": 1103, "district_num": 3, "unit": "juta rupiah", "unit_multiplier": 1000000.0,
            "match_status": "matched", "source_file": "synthetic.csv", "source_priority": 3,
        },
        {
            "district_id": "1104", "district_name_2000": "ACEH TENGAH", "province_canonical": "ACEH",
            "year": 2009, "oil_excluded": False, "table_type": "nominal", "base_year": None,
            "value_standardized": 4000.0, "is_child_aggregate": True,
            "is_pre_split_aggregate": False, "is_provisional": False,
            "bps_code": 1104, "district_num": 4, "unit": None, "unit_multiplier": None,
            "match_status": "child_aggregate", "source_file": "synthetic.csv", "source_priority": 4,
        },
        {
            "district_id": "1105", "district_name_2000": "ACEH BARAT", "province_canonical": "ACEH",
            "year": 2010, "oil_excluded": False, "table_type": "nominal", "base_year": None,
            "value_standardized": None, "is_child_aggregate": False,
            "is_pre_split_aggregate": False, "is_provisional": False,
            "bps_code": 1105, "district_num": 5, "unit": "juta rupiah", "unit_multiplier": 1000000.0,
            "match_status": "matched", "source_file": "synthetic.csv", "source_priority": 5,
        },
    ]


def _native_rows() -> list[dict]:
    return [
        {
            "district_id": "1101", "district_name_2000": "ACEH SELATAN", "province_canonical": "ACEH",
            "parent_district_id": None, "admin_type": "kabupaten", "region_name_corrected": "ACEH SELATAN",
            "year": 2000, "oil_excluded": False, "table_type": "real", "base_year": 2000.0,
            "value_standardized": 1000.0, "is_post2000_child": False, "is_provisional": False,
            "is_pre_split_aggregate": False, "match_status": "matched", "source_file": "synthetic_native.csv",
            "source_priority": 1, "correction_id": "", "unit": "juta rupiah", "unit_multiplier": 1000000.0,
            "bps_code": 1101, "district_num": 1,
        },
        {
            "district_id": "1171", "district_name_2000": "BANDA ACEH", "province_canonical": "ACEH",
            "parent_district_id": None, "admin_type": "kota", "region_name_corrected": "BANDA ACEH",
            "year": 2003, "oil_excluded": True, "table_type": "nominal", "base_year": None,
            "value_standardized": 2000.0, "is_post2000_child": False, "is_provisional": True,
            "is_pre_split_aggregate": True, "match_status": "matched_province_fallback",
            "source_file": "synthetic_native.csv", "source_priority": 2, "correction_id": "C1",
            "unit": "juta rupiah", "unit_multiplier": 1000000.0, "bps_code": 1171, "district_num": 2,
        },
        {
            "district_id": None, "district_name_2000": None, "province_canonical": None,
            "parent_district_id": "ACEH_ACEH_SELATAN", "admin_type": "kabupaten", "region_name_corrected": "ACEH JAYA",
            "year": 2010, "oil_excluded": False, "table_type": "nominal", "base_year": None,
            "value_standardized": 300.0, "is_post2000_child": True, "is_provisional": True,
            "is_pre_split_aggregate": False, "match_status": "child", "source_file": "synthetic_native.csv",
            "source_priority": 3, "correction_id": "", "unit": "juta rupiah", "unit_multiplier": 1000000.0,
            "bps_code": None, "district_num": None,
        },
        {
            "district_id": None, "district_name_2000": None, "province_canonical": None,
            "parent_district_id": "ACEH_ACEH_SELATAN", "admin_type": "kabupaten", "region_name_corrected": "ACEH BARAT DAYA",
            "year": 2010, "oil_excluded": False, "table_type": "nominal", "base_year": None,
            "value_standardized": 400.0, "is_post2000_child": True, "is_provisional": False,
            "is_pre_split_aggregate": False, "match_status": "child", "source_file": "synthetic_native.csv",
            "source_priority": 4, "correction_id": "", "unit": None, "unit_multiplier": None,
            "bps_code": None, "district_num": None,
        },
        {
            "district_id": None, "district_name_2000": None, "province_canonical": None,
            "parent_district_id": None, "admin_type": None, "region_name_corrected": "REGION_NAME_RAW",
            "year": 2000, "oil_excluded": False, "table_type": "nominal", "base_year": None,
            "value_standardized": 2000.0, "is_post2000_child": False, "is_provisional": False,
            "is_pre_split_aggregate": False, "match_status": "no_province_or_name",
            "source_file": "synthetic_native.csv", "source_priority": 5, "correction_id": "",
            "unit": None, "unit_multiplier": None, "bps_code": None, "district_num": None,
        },
    ]


class IndonesiaPurrTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="idn_purr_test_")
        self.root = Path(self._tmp.name)
        self.input_root = self.root / "input"
        self.out_root = self.root / "out"
        self.input_root.mkdir()
        self.out_root.mkdir()
        self.fixed = self.input_root / "fixed.csv"
        self.native = self.input_root / "native.csv"
        pd.DataFrame(_fixed_rows()).to_csv(self.fixed, index=False, encoding="utf-8")
        pd.DataFrame(_native_rows()).to_csv(self.native, index=False, encoding="utf-8")
        self.fixed_sha = _sha(self.fixed)
        self.native_sha = _sha(self.native)

    def tearDown(self):
        self._tmp.cleanup()

    def _run(self, outdir: str = "run1", mode: str = "both", fixed_sha=None, native_sha=None, **kw):
        args = [
            sys.executable, "-I", "-B", str(SCRIPT),
            "--root", str(self.input_root), "--out-root", str(self.out_root),
            "--fixed-input", "fixed.csv", "--native-input", "native.csv",
            "--output-dir", outdir, "--mode", mode,
            "--fixed-sha256", fixed_sha or self.fixed_sha,
            "--native-sha256", native_sha or self.native_sha,
            "--expect-fixed-rows", str(kw.get("fixed_rows", 5)),
            "--expect-native-rows", str(kw.get("native_rows", 5)),
            "--expect-native-rejected-rows", str(kw.get("rejected_rows", 1)),
        ]
        return subprocess.run(args, cwd=str(self.root), capture_output=True, text=True,
                              encoding="utf-8", errors="replace")

    def test_known_source_sha_locations(self):
        self.assertEqual(idn.DEFAULT_FIXED_SHA256, "98f00a1e4ae0e36f4842964370216d671fa2901e7a30c1ff492e60108d4aee48")
        self.assertEqual(idn.DEFAULT_NATIVE_SHA256, "bdcb5158ba09c79377a6fe0c7905c4f083adca0b7af3a87f25cf359fb208ad98")
        self.assertEqual(idn.KNOWN_SHA256["bundle_zip"], "d3d06ca0b255a4c27c520ef04dcab30f9a7b9172ebf73a574033355e84d4d098")
        self.assertEqual(ver.FINAL_SUMMARY_EXPECTATIONS["fixed"]["is_child_aggregate_true"], 7)
        self.assertEqual(ver.FINAL_SUMMARY_EXPECTATIONS["fixed"]["unit_multiplier_raw_minus1_n"], 7)
        self.assertEqual(ver.FINAL_SUMMARY_EXPECTATIONS["native"]["is_post2000_child_true"], 7295)

    def test_both_modes_clean_fixed_and_native_outputs(self):
        proc = self._run("both_run")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        out = self.out_root / "both_run"
        fixed = pd.read_parquet(out / "idn_purr_pdrb_total_2000bounds_candidate.parquet")
        native = pd.read_parquet(out / "idn_purr_pdrb_total_native_candidate.parquet")
        rejected = pd.read_csv(out / "idn_purr_native_rejected_rows.csv")

        self.assertEqual(len(fixed), 5)
        self.assertEqual(list(fixed.columns[:13]), idn.BASE_COLS)
        self.assertEqual(set(fixed["license_status"]), {idn.LICENSE_STATUS})
        self.assertEqual(set(fixed["redistribution"]), {idn.REDISTRIBUTION})
        row = fixed[fixed["district_id"].isna()] if "district_id" in fixed.columns else fixed.iloc[0:0]
        # Fixed checks by year to avoid relying on source-only columns absent from output.
        r2005 = fixed[fixed["year"] == 2005].iloc[0]
        self.assertEqual(r2005["price"], "constant_2000")
        self.assertEqual(r2005["base_year"], "2000")  # float base year must serialize as 2000, not 2000.0
        self.assertEqual(r2005["sector"], "TOTAL_EX_OILGAS")
        self.assertEqual(r2005["status"], "reported_provisional")
        r2008 = fixed[fixed["year"] == 2008].iloc[0]
        self.assertEqual(r2008["status"], "reported_pre_split_non_additive")
        self.assertEqual(int(r2008["is_pre_split_aggregate"]), 1)
        self.assertEqual(int(r2008["is_provisional"]), 1)
        self.assertIn("provisional", r2008["qa_flags"])
        self.assertIn("pre_split_aggregate_double_count", r2008["qa_flags"])
        r2009 = fixed[fixed["year"] == 2009].iloc[0]
        self.assertEqual(r2009["status"], "derived_child_aggregate")
        self.assertEqual(float(r2009["unit_multiplier_raw"]), -1.0)
        self.assertEqual(int(r2009["implied_original_value_missing_flag"]), 1)
        self.assertTrue(pd.isna(r2009["implied_original_value"]))
        self.assertEqual(r2009["value_missing_flag"], 0)
        r2010 = fixed[fixed["year"] == 2010].iloc[0]
        self.assertEqual(r2010["status"], "missing")
        self.assertEqual(int(r2010["value_missing_flag"]), 1)
        self.assertIn("pre_split_aggregate_double_count", fixed.loc[fixed["year"] == 2008, "qa_flags"].iloc[0])
        self.assertIn("child_aggregate", fixed.loc[fixed["year"] == 2009, "qa_flags"].iloc[0])

        self.assertEqual(len(native), 4)
        self.assertEqual(len(rejected), 1)
        self.assertEqual(rejected.iloc[0]["region_name_corrected"], "REGION_NAME_RAW")
        self.assertIn("rejection_reason", rejected.columns)
        self.assertTrue(set(native["geo_id"]).isdisjoint({"NATIVE_MATCHED::nan::nan::REGION_NAME_RAW"}))
        self.assertTrue(all("REGION_NAME_RAW" not in g for g in native["geo_id"]))
        child = native[native["is_post2000_child"]].copy()
        self.assertEqual(len(child), 2)
        self.assertTrue(all(g.startswith("NATIVE_CHILD::ACEH_ACEH_SELATAN::kabupaten::") for g in child["geo_id"]))
        self.assertEqual(set(child["parent_id"]), {"ACEH_ACEH_SELATAN"})
        self.assertEqual(set(child["level"]), {2})
        self.assertEqual(set(child["status"]), {"reported_native_child_district"})
        self.assertTrue(child["geo_id"].nunique() == 2)  # blank district_id must not collapse children

        matched = native[~native["is_post2000_child"]]
        self.assertEqual(set(matched["geo_id"]), {
            "NATIVE_MATCHED::ACEH::kabupaten::ACEH SELATAN",
            "NATIVE_MATCHED::ACEH::kota::BANDA ACEH",
        })
        parent_real = native[native["year"] == 2000].iloc[0]
        self.assertEqual(parent_real["price"], "constant_2000")
        self.assertEqual(parent_real["base_year"], "2000")
        parent_oil = native[native["year"] == 2003].iloc[0]
        self.assertEqual(parent_oil["sector"], "TOTAL_EX_OILGAS")
        self.assertEqual(parent_oil["status"], "reported_pre_split_non_additive")
        self.assertEqual(int(parent_oil["is_pre_split_aggregate"]), 1)
        self.assertEqual(int(parent_oil["is_provisional"]), 1)
        self.assertIn("provisional", parent_oil["qa_flags"])
        self.assertIn("pre_split_aggregate_double_count", parent_oil["qa_flags"])
        self.assertEqual(parent_oil["parent_id"], "ACEH")
        self.assertEqual(parent_oil["level"], 2)
        child_missing_mult = child[child["region_name_corrected"] == "ACEH BARAT DAYA"].iloc[0]
        self.assertEqual(float(child_missing_mult["unit_multiplier_raw"]), -1.0)
        self.assertEqual(int(child_missing_mult["implied_original_value_missing_flag"]), 1)
        self.assertTrue(pd.isna(child_missing_mult["implied_original_value"]))
        self.assertEqual(int(child_missing_mult["value_missing_flag"]), 0)
        self.assertAlmostEqual(float(child_missing_mult["value"]), 400.0)

        # Native candidate's value is supplied standardized; implied original is reverse-calculated.
        rsel = native[native["year"] == 2000].iloc[0]
        self.assertAlmostEqual(float(rsel["value"]), 1000.0)
        self.assertAlmostEqual(float(rsel["implied_original_value"]), 1000.0 / 1000000.0)
        self.assertEqual(rsel["value_basis"], "supplied_value_standardized_from_PURR_batch_file")
        self.assertEqual(rsel["implied_original_value_basis"], "reverse_calculated_value_standardized_divided_by_unit_multiplier")
        self.assertIn("native_boundary_unharmonized", rsel["qa_flags"])

        audit = json.loads((out / "native_key_duplicate_audit.json").read_text(encoding="utf-8"))
        self.assertEqual(audit["quarantined_rows"], 1)
        self.assertEqual(audit["child_rows"], 2)
        self.assertGreater(audit["naive_key_duplicate_flagged_rows"], 0)
        self.assertEqual(audit["native_identity_key_duplicates"], 0)
        summary = json.loads((out / "idn_purr_build_summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["outputs"]["fixed"]["rows"], 5)
        self.assertEqual(summary["outputs"]["native"]["rows"], 4)
        self.assertEqual(summary["outputs"]["native"]["quarantined_rows"], 1)

    def test_sha_mismatch_refuses_before_writing(self):
        bad_sha = "0" * 64
        proc = self._run("bad_sha", fixed_sha=bad_sha)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("SHA mismatch", proc.stdout + proc.stderr)
        self.assertFalse((self.out_root / "bad_sha").exists())

    def test_nonempty_output_dir_is_refused_and_original_untouched(self):
        proc = self._run("guard")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        orig_fixed = self.out_root / "guard/idn_purr_pdrb_total_2000bounds_candidate.parquet"
        before = orig_fixed.read_bytes()
        before_input = self.fixed.read_bytes()
        proc2 = self._run("guard")
        self.assertNotEqual(proc2.returncode, 0)
        self.assertIn("must be empty", proc2.stdout + proc2.stderr)
        self.assertEqual(orig_fixed.read_bytes(), before)
        self.assertEqual(self.fixed.read_bytes(), before_input)

        # An output directory that contains inputs is also refused.
        proc3 = self._run("../input")
        self.assertNotEqual(proc3.returncode, 0)

    def test_mode_native_does_not_require_fixed_input(self):
        # Remove fixed input; native-only mode should still work when its input is valid.
        self.fixed.unlink()
        proc = self._run("native_only", mode="native")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertTrue((self.out_root / "native_only/idn_purr_pdrb_total_native_candidate.parquet").is_file())
        self.assertFalse((self.out_root / "native_only/idn_purr_pdrb_total_2000bounds_candidate.parquet").exists())


    def test_native_identity_guards_and_same_name_different_parent(self):
        base = pd.DataFrame(_native_rows())
        # Same child name under a different parent must remain a distinct identity.
        extra = base.iloc[2].copy()
        extra["parent_district_id"] = "OTHER_PARENT"
        extra["value_standardized"] = 350.0
        combined = pd.concat([base, pd.DataFrame([extra])], ignore_index=True)
        out, junk, audit, metadata = idn.clean_native(combined, "synthetic-sha", "native.csv", 1)
        children = out[out["is_post2000_child"]]
        same_name = children[children["region_name_corrected"] == "ACEH JAYA"]
        self.assertEqual(set(same_name["geo_id"]), {
            "NATIVE_CHILD::ACEH_ACEH_SELATAN::kabupaten::ACEH JAYA",
            "NATIVE_CHILD::OTHER_PARENT::kabupaten::ACEH JAYA",
        })
        self.assertEqual(children["geo_id"].nunique(), 3)

        # A child row missing its parent district must fail, not get a "nan" parent.
        missing_parent = base.copy()
        missing_parent.loc[2, "parent_district_id"] = None
        with self.assertRaisesRegex(ValueError, "missing parent_district_id"):
            idn.clean_native(missing_parent, "synthetic-sha", "native.csv", 1)

        # A genuine-looking row with match_status=no_province_or_name must not be
        # silently quarantined as a header row.
        miskilled = base.copy()
        miskilled.loc[0, "match_status"] = "no_province_or_name"
        with self.assertRaisesRegex(ValueError, "non-header"):
            idn.clean_native(miskilled, "synthetic-sha", "native.csv", 1)

    def test_verifier_catches_same_amount_multiset_but_region_swap(self):
        base = pd.DataFrame({
            "source": ["s", "s"], "geo_id": ["REGION_A", "REGION_B"],
            "year": [2000, 2000], "sector": ["TOTAL", "TOTAL"], "measure": ["GDP", "GDP"],
            "price": ["current", "current"], "unit": ["IDR", "IDR"],
            "value": [100.0, 200.0], "status": ["reported", "reported"],
            "is_child_aggregate": [False, False], "is_pre_split_aggregate": [False, False],
            "is_provisional": [False, False], "unit_multiplier_raw": [1.0, 1.0],
        })
        swapped = base.copy()
        swapped.loc[0, "value"], swapped.loc[1, "value"] = 200.0, 100.0
        report = ver.compare_frames(base, swapped)
        self.assertFalse(report["all_fields_match"])
        self.assertIn("value", report["mismatch_columns"])
        # Amount multiset is unchanged, but key-paired summary catches the swap.
        self.assertEqual(report["expected_summary"]["amount_multiset_digest"],
                         report["actual_summary"]["amount_multiset_digest"])
        self.assertNotEqual(report["expected_summary"]["amount_key_pair_digest"],
                            report["actual_summary"]["amount_key_pair_digest"])
        self.assertEqual(report["expected_summary"]["key_digest"],
                         report["actual_summary"]["key_digest"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
