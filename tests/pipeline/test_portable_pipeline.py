"""Data-free negative tests for portable cleaning and provenance checks."""
from __future__ import annotations

import fnmatch
import importlib.util
import tempfile
import unittest
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]


def load(relative: str, name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


compare = load("pipeline/compare_clean.py", "compare_clean")
national = load("pipeline/national/download_national.py", "download_national")
dose = load("pipeline/dose_gsm/download_sources.py", "dose_download")
kummu = load("pipeline/kummu/download_kummu.py", "kummu_download")
regional = load("pipeline/eurostat_regional/download_eurostat.py", "regional_download")
shareable = load("pipeline/dose_gsm/export_shareable.py", "dose_gsm_shareable")
kummu_export = load("pipeline/kummu/export_no_parent.py", "kummu_no_parent_export")


def sample():
    return pd.DataFrame([{
        "source": "WDI", "geo_id": "ABC", "year": 2000, "sector": "TOTAL",
        "measure": "GDP", "price": "current", "unit": "USD", "value": 1.5,
        "status": "compiled", "note": "x",
    }])


class ComparatorTests(unittest.TestCase):
    def test_identical_tables_pass(self):
        result = compare.compare_tables(sample(), sample())
        self.assertTrue(result["passed"])
        self.assertTrue(result["value_exact_equal"])
        self.assertEqual(result["fields_compared"], 3)

    def test_changed_value_fails(self):
        actual = sample()
        actual.loc[0, "value"] = 1.5000000001
        result = compare.compare_tables(sample(), actual)
        self.assertFalse(result["passed"])
        self.assertEqual(result["value_mismatch_count"], 1)

    def test_changed_field_fails(self):
        actual = sample()
        actual.loc[0, "status"] = "estimated"
        result = compare.compare_tables(sample(), actual)
        self.assertFalse(result["passed"])
        self.assertEqual(result["field_mismatch_counts"], {"status": 1})

    def test_changed_key_fails(self):
        actual = sample()
        actual.loc[0, "year"] = 2001
        result = compare.compare_tables(sample(), actual)
        self.assertFalse(result["passed"])
        self.assertEqual(result["missing_key_count"], 1)
        self.assertEqual(result["extra_key_count"], 1)

    def test_duplicate_key_and_missing_column_fail(self):
        duplicate = pd.concat([sample(), sample()], ignore_index=True)
        result = compare.compare_tables(sample(), duplicate)
        self.assertFalse(result["passed"])
        self.assertEqual(result["actual_duplicate_keys"], 1)
        missing = sample().drop(columns=["status"])
        result = compare.compare_tables(sample(), missing)
        self.assertFalse(result["passed"])
        self.assertFalse(result["schema_equal"])


class ShareableEconomyTests(unittest.TestCase):
    def _main(self):
        base = {
            "source": ["DOSE", "GSM_GDP"], "geo_id": ["AAA.1_1", "BBB.2_1"],
            "year": [2000, 2000], "sector": ["TOTAL", "TOTAL"],
            "measure": ["GDP", "GDP_PC"], "price": ["current", "constant_2015"],
            "unit": ["LCU", "USD_per_person"], "value": [1.5, 2.5],
            "status": ["compiled", "filled"], "status_detail": ["x", "y"],
            "level": [1, 1], "geo_name": ["Raw DOSE name", "GADM name"],
            "geo_name_source": ["Raw DOSE name", "GADM name"],
            "parent_name": ["Raw country", "GADM country"],
            "gadm_name": ["GADM DOSE name", "GADM name"],
            "native_level": ["GADM class", "GADM class"],
            "geo_level_evidence": ["GADM evidence", "GADM evidence"],
            "iso3": ["AAA", "BBB"], "parent_id": ["AAA", "BBB"],
        }
        return pd.DataFrame(base)

    def test_strip_gadm_geography(self):
        main = self._main()
        economy = shareable.strip_gadm_geography(main)
        self.assertTrue((economy["level"] == -1).all())
        for column in ["gadm_name", "native_level", "geo_level_evidence"]:
            self.assertTrue((economy[column] == "").all(), column)
        gsm = economy["source"].eq("GSM_GDP")
        for column in ["geo_name", "geo_name_source", "parent_name"]:
            self.assertTrue((economy.loc[gsm, column] == "").all(), column)
        dose = economy["source"].eq("DOSE")
        self.assertEqual(economy.loc[dose, "geo_name"].iloc[0], "Raw DOSE name")
        self.assertEqual(economy.loc[dose, "parent_name"].iloc[0], "Raw country")
        self.assertTrue(economy["geo_confirmation_status"].eq(shareable.GEO_CONFIRMATION).all())
        self.assertEqual(economy["value"].tolist(), main["value"].tolist())
        self.assertEqual(economy["status"].tolist(), main["status"].tolist())

    def test_verification_catches_changed_value_status_and_key(self):
        main = self._main()
        economy = shareable.strip_gadm_geography(main)
        self.assertTrue(shareable.verify_economy_against_main(main, economy)["passed"])
        changed = economy.copy()
        changed.loc[0, "value"] = 9.0
        result = shareable.verify_economy_against_main(main, changed)
        self.assertFalse(result["passed"])
        self.assertEqual(result["value_mismatch_count"], 1)
        changed = economy.copy()
        changed.loc[0, "status"] = "estimated"
        result = shareable.verify_economy_against_main(main, changed)
        self.assertFalse(result["passed"])
        self.assertEqual(result["status_mismatch_count"], 1)
        changed = economy.copy()
        changed.loc[0, "geo_id"] = "AAA.9_1"
        result = shareable.verify_economy_against_main(main, changed)
        self.assertFalse(result["passed"])
        self.assertGreater(result["seven_key_mismatch_count"], 0)

    def test_export_module_has_no_gid_lookup_call(self):
        source = (ROOT / "pipeline/dose_gsm/export_shareable.py").read_text(encoding="utf-8")
        self.assertNotRegex(source, r"\bload_gid_lookup\s*\(")
        self.assertNotIn("GID_shapfile.rar\"", source)


class AcquisitionGuardTests(unittest.TestCase):
    def test_national_expected_snapshots_are_pinned(self):
        self.assertEqual(len(national.EXPECTED), 20)
        for item in national.EXPECTED:
            self.assertTrue(item["url"].startswith("https://"))
            self.assertEqual(len(item["sha256"]), 64)
            int(item["sha256"], 16)
            self.assertGreater(item["bytes"], 0)

    def test_national_rejects_repository_as_working_directory(self):
        with self.assertRaises(ValueError):
            national.acquire(ROOT / "data")

    def test_national_rejects_corrupt_existing_file(self):
        first = national.EXPECTED[0]
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "downloads" / first["source_id"] / first["filename"]
            target.parent.mkdir(parents=True)
            target.write_bytes(b"not the archived snapshot")
            with self.assertRaisesRegex(RuntimeError, "snapshot verification failed"):
                national.acquire(Path(tmp))

    def test_dose_verifier_rejects_wrong_size_and_md5(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.bin"
            path.write_bytes(b"abc")
            with self.assertRaisesRegex(RuntimeError, "size mismatch"):
                dose.verify(path, {"slug": "s", "filename": "sample.bin", "bytes": 4,
                                   "md5": "bad", "kind": "data"})
            with self.assertRaisesRegex(RuntimeError, "MD5 mismatch"):
                dose.verify(path, {"slug": "s", "filename": "sample.bin", "bytes": 3,
                                   "md5": "bad", "kind": "data"})

    def test_dose_expected_inputs_have_public_checksums(self):
        self.assertEqual(len(dose.ITEMS), 5)
        for item in dose.ITEMS:
            self.assertTrue(item["url"].startswith("https://"))
            if item["kind"] != "metadata":
                self.assertEqual(len(item["md5"]), 32)
                int(item["md5"], 16)
                self.assertGreater(item["bytes"], 0)

    def test_kummu_assets_are_pinned_to_zenodo(self):
        self.assertEqual(len(kummu.ASSETS), 4)
        for item in kummu.ASSETS:
            self.assertTrue(item["url"].startswith("https://zenodo.org/api/records/18429133/files/"))
            self.assertEqual(len(item["md5"]), 32)
            int(item["md5"], 16)

    def test_regional_download_expectations_cover_both_tables(self):
        self.assertEqual(set(regional.SNAPSHOT_SHA256), {"nama_10r_3gdp", "nama_10r_3gva"})
        for digest in regional.SNAPSHOT_SHA256.values():
            self.assertEqual(len(digest), 64)
            int(digest, 16)
        self.assertTrue(regional.API.startswith("https://ec.europa.eu/"))

    def _ignored(self, path: str) -> bool:
        """Apply the .gitignore rules relevant to tracked text/data paths in order."""
        ignored = False
        for raw in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines():
            pattern = raw.strip()
            if not pattern or pattern.startswith("#"):
                continue
            negated = pattern.startswith("!")
            if negated:
                pattern = pattern[1:]
            if pattern.startswith("/"):
                pattern = pattern[1:]
            if pattern.endswith("/"):
                match = path == pattern.rstrip("/") or path.startswith(pattern)
            elif "/" in pattern:
                match = fnmatch.fnmatchcase(path, pattern)
            else:
                match = any(fnmatch.fnmatchcase(part, pattern) for part in path.split("/"))
            if match:
                ignored = not negated
        return ignored

    def test_hygiene_rules_allow_only_five_rule_csvs(self):
        rules = [
            "pipeline/integration/rules/entity_catalog_schema.csv",
            "pipeline/integration/rules/field_dictionary.csv",
            "pipeline/integration/rules/level_cautions.csv",
            "pipeline/integration/rules/license_policy.csv",
            "pipeline/integration/rules/source_priority.csv",
        ]
        for path in rules:
            self.assertTrue((ROOT / path).is_file(), path)
            self.assertFalse(self._ignored(path), path)
        blocked = [
            "pipeline/integration/rules/other.csv",
            "pipeline/integration/rules/sub/field_dictionary.csv",
            "pipeline/integration/rules/field_dictionary.csv.bak",
            "pipeline/integration/rules_other/field_dictionary.csv",
            "pipeline/integration/other.csv",
            "pipeline/data/field_dictionary.csv",
            "data/source_priority.csv",
            "tests/rules.csv",
            "metadata/other.csv",
            "metadata/sub/source_priority.csv",
            "pipeline/integration/rules/entity_catalog_schema.parquet",
        ]
        for path in blocked:
            self.assertTrue(self._ignored(path), path)
        ignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
        exception_lines = [line.strip() for line in ignore.splitlines()
                           if line.strip().startswith("!pipeline/integration/rules/")]
        self.assertEqual(exception_lines, ["!" + path for path in rules])
        self.assertFalse(any("*" in line or "?" in line for line in exception_lines))
        metadata_lines = [line.strip() for line in ignore.splitlines()
                          if line.strip().startswith("!metadata/")]
        self.assertEqual(metadata_lines, [
            "!metadata/distribution.csv", "!metadata/members.csv",
            "!metadata/sources.csv", "!metadata/upstream_edges.csv",
            "!metadata/tables.csv", "!metadata/coverage.csv",
            "!metadata/release_policy.csv",
        ])

    def test_repository_hygiene_rules_exclude_data_and_secrets(self):
        ignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
        attrs = (ROOT / ".gitattributes").read_text(encoding="utf-8")
        for token in ["*.parquet", "*.xlsx", "*.rar", "*.csv", "!metadata/distribution.csv",
                      ".env", "*.key", "*secret*", "*token*"]:
            self.assertIn(token, ignore)
        self.assertIn("* text=auto eol=lf", attrs)
        self.assertIn("*.py text eol=lf", attrs)
        self.assertIn("*.md text eol=lf", attrs)


class KummuNoParentExportTests(unittest.TestCase):
    def _frame(self):
        columns = [
            "source", "geo_id", "geo_name", "iso3", "level", "parent_id", "year",
            "sector", "measure", "price", "unit", "value", "status",
            "status_group", "native_level", "source_table", "source_version",
            "source_doi", "iso3_source", "country_name", "geo_code_type",
            "geo_id_namespace", "parent_id_method", "parent_id_raw",
            "parent_id_reason", "parent_id_source", "derivation", "unit_multiplier",
            "currency", "is_estimate", "is_downscaled", "quality_flag",
            "upstream_source", "upstream_doi",
        ]
        values = {
            "source": "kummu2026", "geo_id": "1", "geo_name": "Aruba", "iso3": "ABW",
            "level": 0, "parent_id": "old-parent", "year": 2000, "sector": "TOTAL",
            "measure": "GDP_PC", "price": "PPP_constant_2021", "unit": "USD_PPP_2021",
            "value": 123.45, "status": "reported_national", "status_group": "reported",
            "native_level": "ADM0", "source_table": "tabulated_adm0_gdp_perCapita.csv",
            "source_version": "v4_2026-03-13", "source_doi": "10.5281/zenodo.18429133",
            "iso3_source": "ABW", "country_name": "Aruba", "geo_code_type": "NUMERIC_ADM0_GID",
            "geo_id_namespace": "kummu2026_adm0_numeric_gid", "parent_id_method": "old",
            "parent_id_raw": "old", "parent_id_reason": "old", "parent_id_source": "old",
            "derivation": "author_compiled_national_series", "unit_multiplier": 1.0,
            "currency": "USD", "is_estimate": False, "is_downscaled": False,
            "quality_flag": "", "upstream_source": "source", "upstream_doi": "",
        }
        return pd.DataFrame([values], columns=columns)

    def test_drop_parent_mapping_keeps_standard_schema_and_values(self):
        frame = self._frame()
        out = kummu_export.drop_parent_metadata(frame)
        self.assertEqual(list(out.columns[:13]), kummu_export.STANDARD_13)
        self.assertEqual(list(out.columns), [c for c in frame.columns if c not in kummu_export.DROP])
        self.assertTrue(out["parent_id"].eq("").all())
        for column in kummu_export.DROP:
            self.assertNotIn(column, out.columns)
        for column in frame.columns:
            if column in kummu_export.DROP or column == "parent_id":
                continue
            self.assertEqual(str(out[column].dtype), str(frame[column].dtype), column)
            self.assertTrue(out[column].equals(frame[column]), column)

    def test_drop_parent_mapping_requires_columns_and_exact_reference(self):
        frame = self._frame()
        with self.assertRaises(ValueError):
            kummu_export.drop_parent_metadata(frame.drop(columns=["parent_id_raw"]))
        out = kummu_export.drop_parent_metadata(frame)
        self.assertTrue(kummu_export.verify_exact(out.copy(), out))
        changed = out.copy()
        changed.loc[0, "value"] = 999.0
        with self.assertRaises(ValueError):
            kummu_export.verify_exact(out, changed)


if __name__ == "__main__":
    unittest.main()
