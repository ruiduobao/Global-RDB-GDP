"""Data-free tests for docProps/core.xml-only XLSX sanitization."""
from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "sanitize_xlsx_core", ROOT / "pipeline/dose_gsm/sanitize_xlsx_core.py"
)
SANITIZER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SANITIZER)

CORE = b"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><dc:creator>SYNTHETIC_CREATOR_VALUE</dc:creator><cp:lastModifiedBy>SYNTHETIC_EDITOR_VALUE</cp:lastModifiedBy><dcterms:created xsi:type="dcterms:W3CDTF">2020-01-01T00:00:00Z</dcterms:created><dcterms:modified xsi:type="dcterms:W3CDTF">2021-01-01T00:00:00Z</dcterms:modified><dc:description>KEEP_DESCRIPTION_VALUE</dc:description></cp:coreProperties>"""


def synthetic_workbook(path: Path, core: bytes = CORE, include_core: bool = True) -> None:
    parts = {
        "[Content_Types].xml": b"<Types/>",
        "_rels/.rels": b"<Relationships/>",
        "xl/workbook.xml": b"<workbook><sheets><sheet name='S' sheetId='1'/></sheets></workbook>",
        "xl/worksheets/sheet1.xml": b"<worksheet><sheetData><row r='1'><c r='A1'><v>123.45</v></c></row></sheetData></worksheet>",
        "docProps/app.xml": b"<Properties><Application>OfflineTest</Application></Properties>",
        "docProps/custom.xml": b"<Properties><property name='keep'><vt:lpwstr>KEEP_CUSTOM</vt:lpwstr></property></Properties>",
    }
    if include_core:
        parts = {"[Content_Types].xml": parts["[Content_Types].xml"],
                 "_rels/.rels": parts["_rels/.rels"],
                 "xl/workbook.xml": parts["xl/workbook.xml"],
                 "xl/worksheets/sheet1.xml": parts["xl/worksheets/sheet1.xml"],
                 "docProps/core.xml": core,
                 "docProps/app.xml": parts["docProps/app.xml"],
                 "docProps/custom.xml": parts["docProps/custom.xml"]}
    with zipfile.ZipFile(path, "x", zipfile.ZIP_DEFLATED) as archive:
        for name, data in parts.items():
            archive.writestr(name, data)


class XlsxCoreSanitizerTests(unittest.TestCase):
    def test_only_creator_and_last_modified_by_are_removed(self):
        sanitized, audit = SANITIZER.sanitize_core_xml(CORE)
        self.assertEqual(audit["removed_elements"], {"creator": 1, "lastModifiedBy": 1})
        self.assertTrue(audit["target_elements_absent"])
        self.assertTrue(audit["non_target_metadata_preserved"])
        self.assertNotIn(b"SYNTHETIC_CREATOR_VALUE", sanitized)
        self.assertNotIn(b"SYNTHETIC_EDITOR_VALUE", sanitized)
        for keep in [b"2020-01-01T00:00:00Z", b"2021-01-01T00:00:00Z", b"KEEP_DESCRIPTION_VALUE"]:
            self.assertIn(keep, sanitized)
        self.assertNotIn("SYNTHETIC", json.dumps(audit))

    def test_self_closing_and_repeated_targets_are_removed(self):
        xml = b"""<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:creator>A</dc:creator><cp:lastModifiedBy /><cp:lastModifiedBy>B</cp:lastModifiedBy><dcterms:modified xmlns:dcterms="http://purl.org/dc/terms/">2021</dcterms:modified></cp:coreProperties>"""
        sanitized, audit = SANITIZER.sanitize_core_xml(xml)
        self.assertEqual(audit["removed_elements"], {"creator": 1, "lastModifiedBy": 2})
        self.assertEqual(audit["remaining_core_elements"], ["modified"])
        self.assertNotIn(b"<dc:creator", sanitized)
        self.assertNotIn(b"lastModifiedBy", sanitized)

    def test_workbook_only_core_part_changes_and_order_is_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            inp = Path(tmp) / "input.xlsx"
            out = Path(tmp) / "output.xlsx"
            synthetic_workbook(inp)
            report = SANITIZER.sanitize_workbook(inp, out)
            self.assertTrue(report["zip_integrity_ok"])
            self.assertTrue(report["entry_order_preserved"])
            self.assertTrue(report["non_core_parts_identical"])
            self.assertEqual(report["non_core_parts_checked"], 6)
            self.assertEqual(report["core_part"]["removed_elements"], {"creator": 1, "lastModifiedBy": 1})
            with zipfile.ZipFile(inp) as a, zipfile.ZipFile(out) as b:
                self.assertEqual([i.filename for i in a.infolist()], [i.filename for i in b.infolist()])
                for name in [i.filename for i in a.infolist()]:
                    if name == SANITIZER.CORE_PART:
                        self.assertNotEqual(a.read(name), b.read(name))
                    else:
                        self.assertEqual(a.read(name), b.read(name))
                core = b.read(SANITIZER.CORE_PART)
                self.assertNotIn(b"SYNTHETIC_CREATOR_VALUE", core)
                self.assertNotIn(b"SYNTHETIC_EDITOR_VALUE", core)
                self.assertIn(b"123.45", b.read("xl/worksheets/sheet1.xml"))
            report_text = json.dumps(report)
            self.assertNotIn("SYNTHETIC", report_text)

    def test_missing_core_and_invalid_inputs_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            no_core = Path(tmp) / "no_core.xlsx"
            synthetic_workbook(no_core, include_core=False)
            with self.assertRaises(ValueError):
                SANITIZER.sanitize_workbook(no_core, Path(tmp) / "out.xlsx")
            bad = Path(tmp) / "bad.xlsx"
            synthetic_workbook(bad, core=b"<cp:coreProperties")
            with self.assertRaises(Exception):
                SANITIZER.sanitize_workbook(bad, Path(tmp) / "out2.xlsx")
            good = Path(tmp) / "good.xlsx"
            synthetic_workbook(good)
            with self.assertRaises(ValueError):
                SANITIZER.sanitize_workbook(good, good)
            existing = Path(tmp) / "existing.xlsx"
            existing.write_bytes(b"x")
            with self.assertRaises(FileExistsError):
                SANITIZER.sanitize_workbook(good, existing)


if __name__ == "__main__":
    unittest.main()
