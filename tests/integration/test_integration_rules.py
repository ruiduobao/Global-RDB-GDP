#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for conservative classification, crosswalk and coverage rules."""
from __future__ import annotations

import csv
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parents[2]
INTEG = REPO / "pipeline" / "integration"
sys.path.insert(0, str(INTEG))
import release_lib as rl  # noqa: E402
import build_coverage as bc  # noqa: E402
import build_release as br  # noqa: E402


def base_row(**kw):
    r = {
        "source": "TEST", "geo_id": "G1", "geo_name": "Geo", "iso3": "USA",
        "level": 0, "parent_id": "", "year": 2020, "sector": "TOTAL",
        "measure": "GDP", "price": "current", "unit": "USD_million",
        "value": 100.0, "status": "reported",
    }
    r.update(kw)
    return r


class ClassificationRulesTest(unittest.TestCase):
    def test_release_status_and_value_classification(self):
        self.assertEqual(rl.classify_status("reported"), "observed_reported")
        self.assertEqual(rl.classify_status("compiled_raw"), "observed_reported")
        self.assertEqual(rl.classify_status("projection"), "model_prediction")
        self.assertEqual(rl.classify_status("estimate"), "model_prediction")
        self.assertEqual(rl.classify_status("filled"), "model_prediction")
        self.assertEqual(rl.classify_status("mixed_county_targets_chain"), "mixed_non_observed")
        self.assertEqual(rl.classify_status("backcast"), "backcast")
        self.assertEqual(rl.classify_status("derived_observed"), "derived_non_observed")
        self.assertEqual(rl.classify_status("definition_differs"), "observed_definition_differs")
        self.assertEqual(rl.classify_status("unknown_token"), "unknown")
        self.assertEqual(rl.classify_value_kind("GDP_PC", "USD_per_capita"), "per_capita")
        self.assertEqual(rl.classify_value_kind("GDP_PW", "USD PPP per worker"), "per_worker")
        self.assertEqual(rl.classify_value_kind("GDP_PC_REL_EU27", "pct_EU27_avg"), "index_or_rate")
        self.assertEqual(rl.classify_value_kind("GDP", "USD_million"), "amount")
        self.assertEqual(rl.classify_price("current"), "current")
        self.assertEqual(rl.classify_price("constant_2015"), "constant")
        self.assertEqual(rl.classify_price("PPP_current"), "ppp")
        self.assertTrue(rl.is_usable_amount("amount", "observed_reported"))
        self.assertFalse(rl.is_usable_amount("amount", "model_prediction"))
        self.assertFalse(rl.is_usable_amount("per_capita", "observed_reported"))

    def test_level_crosswalk_is_conservative(self):
        tmp = Path(tempfile.mkdtemp(prefix="test_cw_"))
        try:
            p = tmp / "crosswalk.csv"
            with p.open("w", encoding="utf-8-sig", newline="") as f:
                w = csv.writer(f)
                w.writerow(["geo_id", "source_dir", "raw_level", "verified_level",
                            "rule_version", "status", "note"])
                w.writerow(["DE1", "04_eurostat", "-1", "1", "v1", "confirmed", "ok"])
                w.writerow(["DE2", "04_eurostat", "-1", "2", "v1", "pending", "unverified"])
                w.writerow(["FR1", "05_oecd", "-1", "1", "v1", "confirmed", "not allowed dir"])
            cw = rl.LevelCrosswalk(p, allowed_source_dirs={"04_eurostat"})
            m1 = cw.map("04_eurostat", "DE1", -1, 2020)
            self.assertEqual((m1["level"], m1["mapped"]), (1, True))
            m2 = cw.map("04_eurostat", "DE2", -1, 2020)
            self.assertEqual((m2["level"], m2["mapped"]), (-1, False))
            m3 = cw.map("05_oecd", "FR1", -1, 2020)
            self.assertEqual((m3["level"], m3["mapped"]), (-1, False))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class RulesCsvTest(unittest.TestCase):
    def test_all_rule_csv_rows_have_consistent_columns(self):
        rules = REPO / "pipeline" / "integration" / "rules"
        files = sorted(rules.glob("*.csv"))
        self.assertTrue(files)
        for p in files:
            with p.open(encoding="utf-8-sig", newline="") as f:
                rows = list(csv.reader(f))
            self.assertGreaterEqual(len(rows), 2, p.name)
            header = rows[0]
            self.assertEqual(len(header), len(set(header)), f"duplicate header in {p.name}")
            self.assertTrue(all(h.strip() for h in header), f"empty header in {p.name}")
            for i, r in enumerate(rows[1:], 2):
                self.assertEqual(len(r), len(header), f"{p.name} line {i} has {len(r)} cols, expected {len(header)}")


class LicensePolicyPrecedenceTest(unittest.TestCase):
    def _policy(self):
        out = []
        with (REPO / "pipeline" / "integration" / "rules" / "license_policy.csv").open(
            encoding="utf-8-sig", newline=""
        ) as f:
            out = list(csv.DictReader(f))
        return out

    def test_restricted_sources_never_downgraded(self):
        pol = self._policy()
        cases = [
            ("10_latam", "10_latam/clean/cepalstat_latam_subnational_gdp_1992_latest.parquet",
             ["cepalstat_subnat"]),
            ("06_github", "06_github/clean/gennaioli2014.parquet", ["gennaioli2014"]),
            ("07_china", "07_china/clean/china_gdp_long_1992_2025.parquet", ["RDB_GDP_CN"]),
            ("11_asia", "11_asia/clean/geda_regional_gdp_2005.parquet", ["geda"]),
        ]
        for sd, rel, srcs in cases:
            status, note = br.classify_file_license(sd, rel, [], srcs, pol)
            self.assertEqual(status, "restricted_local_only", f"{sd} {rel} -> {status} {note}")
        # KIDB remains review_required (not restricted)
        status, _ = br.classify_file_license(
            "11_asia", "11_asia/clean/kidb_national_subnational_2000_2025.parquet",
            [], ["kidb"], pol)
        self.assertEqual(status, "review_required")

    def test_more_specific_rule_and_restricted_priority(self):
        synthetic = [
            {"source_dir": "11_asia", "match_field": "source_dir", "match_pattern": "11_asia",
             "license_status": "review_required", "note": "broad review"},
            {"source_dir": "11_asia", "match_field": "file_name", "match_pattern": "geda",
             "license_status": "restricted_local_only", "note": "file restricted"},
            {"source_dir": "11_asia", "match_field": "source", "match_pattern": "geda",
             "license_status": "restricted_local_only", "note": "source restricted"},
        ]
        status, note = br.classify_file_license(
            "11_asia", "11_asia/clean/geda_regional_gdp_2005.parquet", [], ["geda"], synthetic)
        self.assertEqual(status, "restricted_local_only")
        # Even if a later/more specific review rule appears, restricted must win
        synthetic2 = synthetic + [
            {"source_dir": "11_asia", "match_field": "file_name", "match_pattern": "geda",
             "license_status": "review_required", "note": "specific review must not downgrade"},
        ]
        status2, _ = br.classify_file_license(
            "11_asia", "11_asia/clean/geda_regional_gdp_2005.parquet", [], ["geda"], synthetic2)
        self.assertEqual(status2, "restricted_local_only")
        # Otherwise most specific (file_name) wins over broad source_dir review
        pol3 = [
            {"source_dir": "11_asia", "match_field": "source_dir", "match_pattern": "11_asia",
             "license_status": "restricted_local_only", "note": "broad restricted"},
            {"source_dir": "11_asia", "match_field": "file_name", "match_pattern": "kidb",
             "license_status": "review_required", "note": "spec review"},
        ]
        status3, _ = br.classify_file_license(
            "11_asia", "11_asia/clean/kidb_sample.parquet", [], ["kidb"], pol3)
        self.assertEqual(status3, "restricted_local_only")


class CoverageRulesTest(unittest.TestCase):
    def _norm(self, rows, source_dir="01_national", file_name="wdi.parquet"):
        df = pd.DataFrame(rows)
        return bc.normalize_batch(df, source_dir, file_name, None, preserve_entity=False)

    def test_coverage_status_overrides_and_empty_union_columns(self):
        rows = [
            base_row(source="WDI", status="compiled", measure="GDP", is_canonical_sector=None),
            base_row(source="DOSE", status="compiled", measure="GDP", direct_report_ok=False),
            base_row(source="OECD_REG_ECO", status="DERIVED", status_inherited="E",
                     measure="GVA", sector="I"),
            base_row(source="cepalstat_subnat", status="compilation", measure="GVA",
                     sector="ISIC_A", flag_estimate=True),
            base_row(source="RDB_GDP_CN", status="county_aggregate_derived",
                     source_flag="city_targets|county_agg_partial", measure="GDP"),
            base_row(source="RDB_GDP_CN", status="mixed_county_targets_chain",
                     measure="GVA", sector="A"),
        ]
        d1 = self._norm(rows[:1])
        self.assertTrue(bool(d1.loc[0, "_canonical_ok"]))
        self.assertEqual(d1.loc[0, "_status_class"], bc.CLASS_STAT)
        d2 = self._norm(rows[1:2], "02_dose", "dose_gsm_gdp_panel.parquet")
        self.assertEqual(d2.loc[0, "_status_class"], bc.CLASS_OTHER)
        d3 = self._norm(rows[2:3], "05_oecd", "oecd_regional_gdp_gva_1992_2025.parquet")
        self.assertEqual(d3.loc[0, "_status_class"], bc.CLASS_EST)
        d4 = self._norm(rows[3:4], "10_latam", "cepalstat_latam_subnational_gdp_1992_latest.parquet")
        self.assertEqual(d4.loc[0, "_status_class"], bc.CLASS_EST)
        d5 = self._norm(rows[4:5], "07_china", "china_gdp_long_1992_2025.parquet")
        self.assertEqual(d5.loc[0, "_status_class"], bc.CLASS_OTHER)
        d6 = self._norm(rows[5:6], "07_china", "china_gdp_long_1992_2025.parquet")
        self.assertEqual(d6.loc[0, "_status_class"], bc.CLASS_MIXED)

    def test_zero_gdp_and_zero_industry_group_rules(self):
        rows = [
            base_row(source="WDI", status="compiled", measure="GDP", value=0.0),
            base_row(source="WDI", status="compiled", measure="GDP_PC",
                     unit="USD_per_capita", value=10.0),
        ]
        d = self._norm(rows)
        self.assertTrue(bool(d.loc[0, "_nonpositive_gdp_total"]))
        self.assertEqual(d.loc[0, "_measure_class"], "GDP总额非正")

        # all-zero A/I/S group is dropped; partial-zero / negative groups can survive
        def make_group(vals):
            rr = [base_row(source="WDI", status="compiled", measure="GVA", sector=sec,
                           unit="LCU_current", value=v)
                  for sec, v in zip(("A", "I", "S"), vals)]
            rr.append(base_row(source="WDI", status="compiled", measure="GDP",
                               sector="TOTAL", unit="LCU_current", value=100.0))
            return self._norm(rr)

        d0 = make_group((0.0, 0.0, 0.0))
        g, gd = {}, {}
        bc.collect_group_rows(d0, g, gd)
        diag = {"all_zero_groups": 0, "all_zero_examples": []}
        s = {}
        bc.finalize_file_groups_with_dir(g, gd, s, "01_national", diag=diag)
        self.assertEqual(len(s), 0)
        self.assertEqual(diag["all_zero_groups"], 1)

        d1 = make_group((0.0, 10.0, -2.0))
        g, gd = {}, {}
        bc.collect_group_rows(d1, g, gd)
        diag = {"all_zero_groups": 0, "all_zero_examples": [],
                "partial_zero_groups_kept": 0, "negative_groups_kept": 0}
        s = {}
        bc.finalize_file_groups_with_dir(g, gd, s, "01_national", diag=diag)
        self.assertEqual(len(s), 1)
        self.assertEqual(next(iter(s.values()))[1], 1)
        self.assertEqual(diag["partial_zero_groups_kept"], 1)
        self.assertEqual(diag["negative_groups_kept"], 1)

    def test_gva_industry_support_excludes_only_model(self):
        # SYN-like level-1 year: reported GVA TOTAL + GDP_PC, no GDP total / complete group.
        rows = [
            base_row(source="SYN_GVA", status="reported", geo_id="SYN_10", iso3="SYN",
                     entity_key="SYN", level=1, measure="GVA", sector="TOTAL", unit="NPR", value=1000.0),
            base_row(source="SYN_GVA", status="reported", geo_id="SYN_10", iso3="SYN",
                     entity_key="SYN", level=1, measure="GDP_PC", sector="TOTAL", unit="NPR", value=100.0),
        ]
        df = pd.DataFrame(rows)
        d = bc.normalize_batch(df, "11_asia", "sample_gva.parquet",
                               None, preserve_entity=True)
        from collections import defaultdict
        metrics = defaultdict(bc.new_metric)
        bc.update_metrics(d, metrics)
        m = metrics[("SYN", 1, 2020)]
        self.assertTrue(bool(m["gva_total_stat_sources"]))
        self.assertTrue(bool(m["gva_total_support_sources"]))
        self.assertFalse(bool(m["stat_gdp_sources"]))
        self.assertFalse(bool(m["industry_support_sources"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
