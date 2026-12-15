"""Data-free tests for the full-fidelity GSM economic worksheet CSV export."""
from __future__ import annotations

import importlib.util
import json
import math
import tempfile
import unittest
from pathlib import Path

import openpyxl
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]


def load(relative: str, name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


EXPORTER = load("pipeline/dose_gsm/export_gsm_csv.py", "export_gsm_csv")
BUILD_PANEL = load("pipeline/dose_gsm/build_panel.py", "dose_gsm_build_panel")


def make_workbook(path: Path) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "data_output"
    ws.append(["GID_1", "GID_0", "year", "latitude", "longitude", "value", "total_source_flag"])
    ws.append(["AAA.1_1", "AAA", 2001, 34.123456789012345, 64.98765432109876, 123.45, "observed"])
    ws.append(["AAA.1_1", "AAA", 2002, 34.123456789012345, 64.98765432109876, None, "predicted"])
    ws.append(["BBB.2_1", "BBB", 2003, -1.0, 0.0, 0.1 + 0.2, "observed"])
    other = wb.create_sheet("variable_dictionary")
    other.append(["name", "description"])
    other.append(["GID_1", "identifier"])
    wb.properties.creator = "SYNTHETIC_PERSON_NAME"
    wb.properties.lastModifiedBy = "SYNTHETIC_EDITOR_NAME"
    wb.properties.description = "SYNTHETIC_DESCRIPTION"
    wb.save(path)


class GsmCsvExportTests(unittest.TestCase):
    def test_export_roundtrip_and_no_metadata_leak(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            xlsx = tmp / "source.xlsx"
            csv_path = tmp / "data_output.csv"
            report_path = tmp / "report.json"
            make_workbook(xlsx)
            report = EXPORTER.export_sheet(xlsx, csv_path, report_path, "data_output")
            self.assertTrue(report["roundtrip_verification"]["passed"])
            self.assertEqual(report["rows_including_header"], 4)
            self.assertEqual(report["data_rows"], 3)
            self.assertEqual(report["columns"], 7)
            self.assertFalse(report["workbook_metadata_included"])
            self.assertFalse(report["other_sheets_included"])
            self.assertEqual(report["empty_string_cell_count"], 0)
            self.assertEqual(report["formula_tags_in_workbook_worksheets"], 0)
            csv_text = csv_path.read_text(encoding="utf-8")
            report_text = report_path.read_text(encoding="utf-8")
            for synthetic in ["SYNTHETIC_PERSON_NAME", "SYNTHETIC_EDITOR_NAME", "SYNTHETIC_DESCRIPTION"]:
                self.assertNotIn(synthetic, csv_text + report_text)
            self.assertNotIn("variable_dictionary", csv_text)
            restored = EXPORTER.load_gsm_csv(csv_path)
            original = pd.read_excel(xlsx, sheet_name="data_output")
            self.assertEqual(list(restored.columns), list(original.columns))
            self.assertTrue(restored.equals(original))
            self.assertEqual(str(restored["GID_0"].dtype), "object")
            self.assertEqual(str(restored["year"].dtype), "int64")
            self.assertTrue(math.isnan(restored.loc[1, "value"]))

    def test_na_string_is_not_treated_as_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mini.csv"
            path.write_text("GID_1,GID_0,value\nAAA.1_1,AAA,NA\nBBB.2_1,BBB,\n", encoding="utf-8")
            frame = EXPORTER.load_gsm_csv(path)
            self.assertEqual(frame.loc[0, "value"], "NA")
            self.assertTrue(pd.isna(frame.loc[1, "value"]))

    def test_unsupported_cells_and_missing_sheet_fail(self):
        with self.assertRaises(ValueError):
            EXPORTER._cell_text("", "s")
        with self.assertRaises(ValueError):
            EXPORTER._cell_text(float("nan"), "n")
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            xlsx = tmp / "source.xlsx"
            make_workbook(xlsx)
            with self.assertRaises(ValueError):
                EXPORTER.export_sheet(xlsx, tmp / "out.csv", tmp / "report.json", "no_such_sheet")

    def test_build_panel_csv_reader_is_exact(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            xlsx = tmp / "source.xlsx"
            csv_path = tmp / "data.csv"
            make_workbook(xlsx)
            EXPORTER.export_sheet(xlsx, csv_path, tmp / "report.json", "data_output")
            frame = BUILD_PANEL.load_gsm_economy_csv(csv_path)
            original = pd.read_excel(xlsx, sheet_name="data_output")
            self.assertTrue(frame.equals(original))

    def test_roundtrip_rejects_changed_prediction_precision(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            xlsx = tmp / "prediction.xlsx"
            csv_path = tmp / "prediction.csv"
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "data_output"
            ws.append(["GID_1", "GID_0", "total_predicted_usd_2015", "total_filled_usd_2015"])
            ws.append(["AAA.1_1", "AAA", 449.56445131234567, 449.56445131234567])
            wb.save(xlsx)
            EXPORTER.export_sheet(xlsx, csv_path, tmp / "report.json", "data_output")
            tampered = tmp / "tampered.csv"
            text = csv_path.read_text(encoding="utf-8")
            tampered.write_text(text.replace("449.5644513123457", "449.5644513123458", 1), encoding="utf-8")
            result = EXPORTER.verify_roundtrip(xlsx, tampered, "data_output")
            self.assertFalse(result["passed"])
            self.assertEqual(result["value_mismatch_cells"], 1)

    def test_roundtrip_rejects_changed_missingness(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            xlsx = tmp / "missing.xlsx"
            csv_path = tmp / "missing.csv"
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "data_output"
            ws.append(["GID_1", "GID_0", "total_predicted_usd_2015"])
            ws.append(["AAA.1_1", "AAA", None])
            wb.save(xlsx)
            EXPORTER.export_sheet(xlsx, csv_path, tmp / "report.json", "data_output")
            tampered = tmp / "tampered.csv"
            tampered.write_text("GID_1,GID_0,total_predicted_usd_2015\nAAA.1_1,AAA,0.0\n", encoding="utf-8")
            result = EXPORTER.verify_roundtrip(xlsx, tampered, "data_output")
            self.assertFalse(result["passed"])
            self.assertGreater(result["null_mismatch_cells"], 0)


if __name__ == "__main__":
    unittest.main()
