# -*- coding: utf-8 -*-
"""Synthetic data-free tests for portable ADB-only subset validation/reproduction.

Run:
  python -I -X utf8 tests/adb_subset/test_adb_subset.py [--report report.json]

All fixtures are synthetic and created in temporary directories. No real KIDB
data, network or repository full tables are read/written.
"""
from __future__ import annotations

import argparse
import csv
import html
import importlib.util
import json
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "pipeline" / "adb_subset" / "adb_subset.py"
spec = importlib.util.spec_from_file_location("adb_subset", MODULE_PATH)
adb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adb)

PROVIDER = "Asian Development Bank"
DATAP = "ADB:DF_NA(1.0)"


def raw_row(indicator, econ, period, obs, unit, mult, status="A", footnote="", methodology="", ref_year="", data_source=PROVIDER):
    return {
        "DATAFLOW": DATAP, "FREQ": "A", "INDICATOR": indicator, "ECONOMY_CODE": econ,
        "TIME_PERIOD": str(period), "OBS_VALUE": str(obs), "UNIT": unit,
        "UNIT_MULT": str(mult), "DECIMALS": "0", "FOOTNOTE": footnote,
        "OBS_STATUS": status, "REF_YEAR": ref_year, "BASE_YEAR": "",
        "DATA_SOURCE": data_source, "METHODOLOGY": methodology,
    }


def valid_raw_rows():
    return [
        raw_row("NGDP_XDC", "AFG", 2020, "100000", "AFN", 6, "A", "", "System of National Accounts - 2008", "Calendar Year"),
        raw_row("NGDPVA_XDC", "AFG", 2020, "80000", "AFN", 6, "B", "", "System of National Accounts - 2008", "Calendar Year"),
        raw_row("NGDPPC_XDC", "PLW", 2020, "14.65340909", "USD", 3, "A", "", "", "Ending 30 September"),
        raw_row("NGDPPC_XDC", "TAJ", 2025, "123.45", "TJS", 0, "P",
                "2008, 2015-2025: Figures prior to 2015 are based on the 1993 System of National Accounts (SNA) while figures for 2015 onward are based on the 2008 SNA.",
                "System of National Accounts - 2008", ""),
        raw_row("NGDPPC_XDC", "MYA", 2020, "456.7", "MMK", 0, "A", "", "", "Beginning 1 April"),
    ]


def write_csv(path: Path, columns: list[str], rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=columns, lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow({c: ("" if r.get(c) is None else r.get(c)) for c in columns})


def raw_index_rows(raw_rows: list[dict], start: int = 16) -> list[dict]:
    out = []
    for i, r in enumerate(raw_rows, start=start):
        out.append({
            "subset_row": str(i),
            "source_file": adb.INDICATOR_SOURCE_FILE[r["INDICATOR"]],
            "source_row": str(i),
            "indicator": r["INDICATOR"],
            "measure": adb.INDICATOR_TO_MEASURE[r["INDICATOR"]],
            "economy_code": r["ECONOMY_CODE"],
            "time_period": r["TIME_PERIOD"],
            "unit": r["UNIT"],
            "unit_mult": r["UNIT_MULT"],
            "obs_status": r["OBS_STATUS"],
            "data_source": r["DATA_SOURCE"],
        })
    return out


class AdbSubsetSyntheticTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.raw_rows = valid_raw_rows()
        self.raw_path = self.dir / "raw.csv"
        self.clean_path = self.dir / "clean.csv"
        self.index_path = self.dir / "index.csv"
        write_csv(self.raw_path, adb.RAW_COLUMNS, self.raw_rows)
        write_csv(self.index_path, [
            "subset_row", "source_file", "source_row", "indicator", "measure",
            "economy_code", "time_period", "unit", "unit_mult", "obs_status", "data_source",
        ], raw_index_rows(self.raw_rows))
        self._write_valid_clean()

    def tearDown(self):
        self.tmp.cleanup()

    def _write_valid_clean(self):
        idx = adb.read_raw_index(self.index_path)
        rows = adb.reproduce_clean_rows(self.raw_rows, raw_index=idx)
        write_csv(self.clean_path, adb.CLEAN_COLUMNS, rows)

    def _run(self, raw_path=None, clean_path=None, use_index=True):
        return adb.validate_subset(
            raw_path or self.raw_path,
            clean_path or self.clean_path,
            self.index_path if use_index else None,
        )

    def assert_code(self, report, code):
        codes = [e["code"] for e in report["errors"]]
        self.assertIn(code, codes, f"expected {code}, got {codes}")
        self.assertFalse(report["passed"])

    # --- positive / reproduction ---
    def test_valid_synthetic_subset_passes(self):
        report = self._run()
        self.assertTrue(report["passed"], report["errors"])
        self.assertEqual(report["raw_rows"], 5)
        self.assertEqual(report["raw_rows_accepted"], 5)
        self.assertEqual(report["clean_rows_checked"], 5)
        self.assertEqual(report["reproduction"]["exact_decimal_matches"], 4)
        self.assertEqual(report["reproduction"]["tolerance_only_rows"], 1)
        self.assertEqual(report["reproduction"]["exact_float_matches"], 5)

    def test_valid_without_index_passes_and_skips_source_row(self):
        report = self._run(use_index=False)
        self.assertTrue(report["passed"], report["errors"])
        self.assertFalse(report["source_row_checked"])
        wi = report["without_index"]
        self.assertEqual(wi["fields_compared"], 33)
        self.assertEqual(wi["fields_not_compared"], ["source_row"])
        self.assertEqual(wi["source_row_skipped_rows"], 5)
        self.assertEqual(wi["clean_rows_with_source_row"], 5)
        self.assertEqual(wi["field_diff_if_reproduced_without_index"], {"source_row": 5})

    def test_value_reproduced_forward_from_raw(self):
        rows = adb.reproduce_clean_rows(self.raw_rows)
        by_key = {(r["geo_id"], r["year"], r["measure"]): r for r in rows}
        # Independent manual expectation from raw only.
        self.assertEqual(float(by_key[("AFG", "2020", "GDP")]["value"]), 100000 * 10 ** 6)
        self.assertEqual(float(by_key[("AFG", "2020", "GVA")]["value"]), 80000 * 10 ** 6)
        self.assertEqual(float(by_key[("PLW", "2020", "GDP_PC")]["value"]), 14.65340909 * 10.0 ** 3)
        self.assertEqual(by_key[("TAJ", "2025", "GDP_PC")]["status"], "estimate_provisional")
        self.assertEqual(by_key[("AFG", "2020", "GDP")]["status"], "estimate_adb")

    def test_myanmar_and_tajikistan_iso3_reference(self):
        self.assertEqual(adb.GEO_REFERENCE["MYA"], {"geo_name": "Myanmar", "iso3": "MMR"})
        self.assertEqual(adb.GEO_REFERENCE["TAJ"], {"geo_name": "Tajikistan", "iso3": "TJK"})
        rows = adb.reproduce_clean_rows(self.raw_rows)
        by_key = {(r["geo_id"], r["year"], r["measure"]): r for r in rows}
        self.assertEqual(by_key[("MYA", "2020", "GDP_PC")]["iso3"], "MMR")
        self.assertEqual(by_key[("MYA", "2020", "GDP_PC")]["geo_name"], "Myanmar")
        self.assertEqual(by_key[("TAJ", "2025", "GDP_PC")]["iso3"], "TJK")
        self.assertEqual(by_key[("TAJ", "2025", "GDP_PC")]["geo_name"], "Tajikistan")

    def test_reproduced_clean_csv_roundtrip(self):
        out = self.dir / "reproduced.csv"
        idx = adb.read_raw_index(self.index_path)
        adb.write_clean_csv(out, adb.reproduce_clean_rows(self.raw_rows, raw_index=idx))
        report = adb.validate_subset(self.raw_path, out, self.index_path)
        self.assertTrue(report["passed"], report["errors"])
        self.assertEqual(report["errors"], [])

    # --- provider flag forgery ---
    def test_forged_provider_in_raw_rejected(self):
        rows = [dict(r) for r in self.raw_rows]
        rows[0]["DATA_SOURCE"] = "World Bank"
        path = self.dir / "raw_forged_provider.csv"
        write_csv(path, adb.RAW_COLUMNS, rows)
        report = self._run(raw_path=path)
        self.assert_code(report, "PROVIDER_NOT_ALLOWED")
        self.assertEqual(report["raw_rows_accepted"], 4)

    def test_forged_provider_in_clean_rejected(self):
        rows = adb.reproduce_clean_rows(self.raw_rows)
        rows[0]["data_source"] = "World Bank"
        path = self.dir / "clean_forged_provider.csv"
        write_csv(path, adb.CLEAN_COLUMNS, rows)
        report = self._run(clean_path=path)
        self.assert_code(report, "PROVIDER_FLAG_MISMATCH")

    def test_forged_source_flag_rejected(self):
        rows = adb.reproduce_clean_rows(self.raw_rows)
        rows[0]["source"] = "other"
        path = self.dir / "clean_forged_source.csv"
        write_csv(path, adb.CLEAN_COLUMNS, rows)
        report = self._run(clean_path=path)
        self.assert_code(report, "PROVIDER_FLAG_MISMATCH")

    # --- swapped amounts ---
    def test_swapped_row_amounts_rejected_even_if_sum_unchanged(self):
        rows = adb.reproduce_clean_rows(self.raw_rows)
        by_key = {(r["geo_id"], r["year"], r["measure"]): r for r in rows}
        a = by_key[("AFG", "2020", "GDP")]
        b = by_key[("AFG", "2020", "GVA")]
        old_sum = float(a["value"]) + float(b["value"])
        a["value"], b["value"] = b["value"], a["value"]
        self.assertEqual(float(a["value"]) + float(b["value"]), old_sum)
        path = self.dir / "clean_swapped.csv"
        write_csv(path, adb.CLEAN_COLUMNS, rows)
        report = self._run(clean_path=path)
        value_errors = [e for e in report["errors"] if e["code"] == "VALUE_MISMATCH"]
        self.assertGreaterEqual(len(value_errors), 2)
        self.assertFalse(report["passed"])

    # --- third-party PHI / PNG footnotes ---
    def test_phi_third_party_footnote_rejected(self):
        rows = [dict(r) for r in self.raw_rows]
        rows[0] = raw_row("NGDPVA_XDC", "PHI", 2018, "16880.83446", "PHP", 9, "A",
                          "2018: Data are based on the 2018 base year, following the revision and rebasing of the National Accounts of the Philippines series.")
        path = self.dir / "raw_phi.csv"
        write_csv(path, adb.RAW_COLUMNS, rows)
        report = self._run(raw_path=path)
        self.assert_code(report, "THIRD_PARTY_FOOTNOTE_DIRECT")
        self.assertTrue(any("PHI_national_accounts_of_philippines" in (e.get("detail") or {}).get("matched_rules", [])
                            for e in report["errors"]))

    def test_png_third_party_footnote_rejected(self):
        rows = [dict(r) for r in self.raw_rows]
        rows[2] = raw_row("NGDPPC_XDC", "PNG", 2025, "12756.45879", "PGK", 0, "P",
                          "2006-2025: For 2025, data are taken from the 2026 National Budget Volume 1 of the Department of Treasury of PNG, which provides estimates or projections based on the actual National Accounts data from the NSO.")
        path = self.dir / "raw_png.csv"
        write_csv(path, adb.RAW_COLUMNS, rows)
        report = self._run(raw_path=path)
        self.assert_code(report, "THIRD_PARTY_FOOTNOTE_DIRECT")
        markers = []
        for e in report["errors"]:
            markers += (e.get("detail") or {}).get("matched_rules", [])
        self.assertIn("PNG_department_of_treasury", markers)
        self.assertIn("PNG_nso", markers)

    def test_indirect_same_economy_year_warning_rejected(self):
        rows = [dict(r) for r in self.raw_rows]
        # PNG 2025 GDP_PC has a direct third-party footnote.
        rows[2] = raw_row("NGDPPC_XDC", "PNG", 2025, "12756.45879", "PGK", 0, "P",
                          "For 2025, data are taken from the 2026 National Budget Volume 1 of the Department of Treasury of PNG, which provides estimates or projections based on the actual National Accounts data from the NSO.")
        # PNG 2025 GVA has an empty footnote; it must be rejected indirectly.
        rows[4] = raw_row("NGDPVA_XDC", "PNG", 2025, "108091.3", "PGK", 6, "P", "")
        path = self.dir / "raw_png_indirect.csv"
        write_csv(path, adb.RAW_COLUMNS, rows)
        report = self._run(raw_path=path)
        indirect = [e for e in report["errors"] if e["code"] == "THIRD_PARTY_INDIRECT_SAME_ECONOMY_YEAR"]
        self.assertTrue(indirect)
        self.assertTrue(any(e["key"] and e["key"][2] == "GVA" for e in indirect))

    def test_indirect_warning_works_even_for_allowed_economy(self):
        rows = [dict(r) for r in self.raw_rows]
        rows[0] = raw_row("NGDP_XDC", "AFG", 2020, "100000", "AFN", 6, "A",
                          "data are taken from a third-party Department of Treasury publication")
        rows[1] = raw_row("NGDPVA_XDC", "AFG", 2020, "80000", "AFN", 6, "B", "")
        path = self.dir / "raw_afg_indirect.csv"
        write_csv(path, adb.RAW_COLUMNS, rows)
        report = self._run(raw_path=path)
        self.assert_code(report, "THIRD_PARTY_FOOTNOTE_DIRECT")
        self.assert_code(report, "THIRD_PARTY_INDIRECT_SAME_ECONOMY_YEAR")

    # --- status / multiplier / value tampering ---
    def test_forged_status_rejected(self):
        rows = adb.reproduce_clean_rows(self.raw_rows)
        by_key = {(r["geo_id"], r["year"], r["measure"]): r for r in rows}
        by_key[("TAJ", "2025", "GDP_PC")]["status"] = "estimate_adb"
        path = self.dir / "clean_bad_status.csv"
        write_csv(path, adb.CLEAN_COLUMNS, rows)
        report = self._run(clean_path=path)
        self.assert_code(report, "STATUS_MISMATCH")

    def test_forged_multiplier_rejected(self):
        rows = adb.reproduce_clean_rows(self.raw_rows)
        by_key = {(r["geo_id"], r["year"], r["measure"]): r for r in rows}
        by_key[("AFG", "2020", "GDP")]["unit_mult_raw"] = "3"
        by_key[("AFG", "2020", "GDP")]["value"] = str(float(100000) * 10.0 ** 3)
        path = self.dir / "clean_bad_mult.csv"
        write_csv(path, adb.CLEAN_COLUMNS, rows)
        report = self._run(clean_path=path)
        self.assert_code(report, "VALUE_MISMATCH")
        self.assert_code(report, "MULTIPLIER_MISMATCH")

    def test_raw_authority_not_clean_backinference(self):
        # Change raw OBS_VALUE but leave clean at the old value: must be caught
        # from raw; clean is never used to infer the expected raw value.
        rows = [dict(r) for r in self.raw_rows]
        rows[0]["OBS_VALUE"] = "999999"
        path = self.dir / "raw_changed.csv"
        write_csv(path, adb.RAW_COLUMNS, rows)
        report = self._run(raw_path=path, clean_path=self.clean_path)
        self.assert_code(report, "VALUE_MISMATCH")

    # --- key integrity ---
    def test_missing_clean_key_rejected(self):
        rows = adb.reproduce_clean_rows(self.raw_rows)[:-1]
        path = self.dir / "clean_missing.csv"
        write_csv(path, adb.CLEAN_COLUMNS, rows)
        report = self._run(clean_path=path)
        self.assert_code(report, "MISSING_CLEAN_KEY")

    def test_extra_clean_key_rejected(self):
        rows = adb.reproduce_clean_rows(self.raw_rows)
        extra = dict(rows[0])
        extra["geo_id"] = "TKM"
        extra["year"] = "2021"
        cells = {
            "source": "kidb", "geo_id": "TKM", "geo_name": "Turkmenistan", "iso3": "TKM",
            "level": "0", "parent_id": "", "year": "2021", "sector": "TOTAL",
            "measure": "GDP", "price": "current", "unit": "TMT", "value": "1.0",
            "status": "estimate_adb", "redistribution": "permitted_with_attribution",
            "ancestor_id": "", "native_level": "country/economy", "geo_type": "country",
            "is_aggregate": "0", "is_component": "0",
            "source_file": "raw/kidb_NGDP_XDC/NGDP_XDC.csv", "source_row": "99",
            "obs_status_raw": "A", "data_source": PROVIDER, "footnote": "",
            "methodology": "", "ref_year": "", "base_year": "", "unit_mult_raw": "0",
            "source_population": "", "source_area": "", "source_percapita_gdp": "",
            "source_population_estimated": "", "source_note": "", "notes": "",
        }
        rows.append(cells)
        path = self.dir / "clean_extra.csv"
        write_csv(path, adb.CLEAN_COLUMNS, rows)
        report = self._run(clean_path=path)
        self.assert_code(report, "EXTRA_CLEAN_KEY")

    def test_duplicate_clean_key_rejected(self):
        rows = adb.reproduce_clean_rows(self.raw_rows)
        rows.append(dict(rows[0]))
        path = self.dir / "clean_duplicate.csv"
        write_csv(path, adb.CLEAN_COLUMNS, rows)
        report = self._run(clean_path=path)
        self.assert_code(report, "DUPLICATE_CLEAN_KEY")

    # --- terms helper ---
    def test_terms_snapshot_required_phrases(self):
        content = "<div>" + "</div><div>".join(adb.TERMS_REQUIRED_PHRASES) + "</div>"
        body = "&quot;content&quot;:&quot;" + html.escape(content, quote=True) + "&quot;,&quot;status&quot;"
        p = self.dir / "terms.html"
        p.write_text("<html>" + body + "</html>", encoding="utf-8")
        res = adb.check_terms_file(p)
        self.assertTrue(res["passed"], res["missing_phrases"])
        p2 = self.dir / "terms_missing.html"
        p2.write_text("<html>&quot;content&quot;:&quot;only first phrase&quot;,&quot;status&quot;</html>", encoding="utf-8")
        self.assertFalse(adb.check_terms_file(p2)["passed"])


def run_tests(report_path: Path | None = None) -> int:
    loader = unittest.TestLoader()
    suite = loader.loadTestsFromTestCase(AdbSubsetSyntheticTests)
    all_ids = [t.id() for t in suite]
    result = unittest.TestResult()
    suite.run(result)
    tests = []
    failed_ids = set()
    for test, tb in result.failures + result.errors:
        failed_ids.add(test.id())
        tests.append({"test": test.id(), "passed": False, "detail": tb.splitlines()[-1][:300]})
    for tid in sorted(set(all_ids) - failed_ids):
        tests.append({"test": tid, "passed": True, "detail": ""})
    report = {
        "test_suite": "tests/adb_subset/test_adb_subset.py",
        "synthetic_only": True,
        "tests_run": result.testsRun,
        "passed": len(set(all_ids) - failed_ids),
        "failed": len(result.failures) + len(result.errors),
        "all_passed": result.wasSuccessful(),
        "tests": tests,
    }
    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"tests_run": report["tests_run"], "passed": report["passed"],
                      "failed": report["failed"], "all_passed": report["all_passed"]}, ensure_ascii=False))
    if result.failures or result.errors:
        for test, tb in result.failures + result.errors:
            print("FAIL:", test.id(), "\n", tb[:1200])
        return 1
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Synthetic tests for portable ADB-only subset validation")
    ap.add_argument("--report", help="optional JSON report path")
    args, _ = ap.parse_known_args()
    raise SystemExit(run_tests(Path(args.report) if args.report else None))
