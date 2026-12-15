#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Isolated synthetic smoke/regression tests for municipal candidate + Brazil view.

All workbooks, JSON dictionaries and outputs are created inside a unique
tempfile.TemporaryDirectory. No research data or production outputs are read.
Run with: python -I -B tests/maintenance/test_municipal.py -v
"""
from __future__ import annotations

import json
import hashlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import openpyxl
import pandas as pd
import pyarrow.parquet as pq

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
MUNI_DIR = REPO_ROOT / "pipeline" / "municipal"
sys.path.insert(0, str(MUNI_DIR))

import build_brazil_gva_ais_view as view_builder  # noqa: E402
import build_candidate  # noqa: E402
import check_municipal  # noqa: E402
import view_rules  # noqa: E402

BUILD_CANDIDATE = MUNI_DIR / "build_candidate.py"
BUILD_VIEW = MUNI_DIR / "build_brazil_gva_ais_view.py"


def _make_ibge_workbook(path: Path, sheet_name: str, records: list[dict]) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet_name
    header = [None] * 40
    header[0] = "Ano"
    header[3] = "UF"
    header[5] = "UF_Nome"
    header[6] = "Código do Município"
    header[7] = "Município"
    header[38] = "Produto Interno Bruto, a preços correntes (R$ 1.000)"
    ws.append(header)
    for rec in records:
        row = [None] * 40
        row[0] = rec["year"]
        row[3] = rec["uf"]
        row[5] = rec.get("uf_name", "UF")
        row[6] = rec["code"]
        row[7] = rec.get("name", "Municipio")
        for key, idx in (
            ("agri", 32), ("industry", 33), ("services_ex", 34), ("public_admin", 35),
            ("gva_total", 36), ("net_taxes", 37), ("gdp", 38), ("gdp_pc", 39),
        ):
            row[idx] = rec.get(key)
        ws.append(row)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


def _make_dane_workbook(path: Path) -> None:
    years = list(range(2011, 2025))
    codes = [
        ("05001", "Ariari", "05", "Meta", lambda y: 60),
        ("11001", "Bogota", "11", "Bogota", lambda y: 60),
        ("27493", "Nuevo Belen", "27", "Choco", lambda y: 0 if y < 2024 else 100),
        ("88001", "San Andres", "88", "Archipielago", lambda y: 60),
        ("91263", "El Encanto", "91", "Amazonas", lambda y: 60),
        ("94663", "Mapiripana", "94", "Guainia", lambda y: None if y < 2020 else 0),
    ]
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for no in range(1, 16):
        ws = wb.create_sheet(f"Cuadro {no}")
        for title_row in range(1, 11):
            ws.cell(row=title_row, column=1, value=f"Cuadro {no} title")
        header = ["Código", "Municipio", "Código Departamento", "Departamento"] + [
            f"{y}p" if y == 2024 else str(y) for y in years
        ]
        ws.append(header)  # row 11
        if no == 1:
            for code, name, dept, dept_name, value_fn in codes:
                row = [code, name, dept, dept_name] + [value_fn(y) for y in years]
                ws.append(row)
        else:
            year = 2010 + no
            sector_codes = ["05001", "11001", "88001", "91263"]
            if no == 15:
                sector_codes.append("27493")
            for code, name, dept, dept_name, _ in codes:
                if code not in sector_codes:
                    continue
                if code == "27493":
                    p, s, t, total = 20, 30, 50, 100
                else:
                    p, s, t, total = 10, 20, 30, 60
                ws.append([code, name, dept, dept_name, p, s, t, total, 50.0, 5.0])
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


def _make_divipola(path: Path) -> None:
    records = [
        {"cod_mpio": "05001", "tipo_municipio": "Municipio"},
        {"cod_mpio": "11001", "tipo_municipio": "Municipio"},
        {"cod_mpio": "27493", "tipo_municipio": "Municipio"},
        {"cod_mpio": "88001", "tipo_municipio": "Isla"},
        {"cod_mpio": "91263", "tipo_municipio": "Área no municipalizada"},
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")


def _candidate_row(geo_id, year, measure, sector, value, *, special=0, gva_missing=0, source_row="row=2;col=1"):
    return {
        "source": "ibge_pib_municipios",
        "geo_id": geo_id,
        "geo_name": "Test " + geo_id,
        "iso3": "BRA",
        "level": 2,
        "parent_id": geo_id[:2],
        "year": year,
        "sector": sector,
        "measure": measure,
        "price": "current",
        "unit": "BRL_thousand" if measure != "GDP_PC" else "BRL_unit",
        "value": value,
        "status": "compilation",
        "parent_name": "UF",
        "source_table": "IBGE_TEST",
        "qa_source_row": source_row,
        "flag_special_geo": special,
        "flag_gva_not_published": gva_missing,
    }


def _add_full_geoyear(rows, geo_id, year, total, agri, industry, services_ex, public_admin, *, special=0):
    specs = [
        ("GDP", "TOTAL", total + 10),
        ("GDP_PC", "TOTAL", 5.0),
        ("GVA", "TOTAL", total),
        ("GVA", "GVA_AGRI", agri),
        ("GVA", "GVA_INDUSTRY", industry),
        ("GVA", "GVA_SERVICES_EX_PUBLIC_ADMIN", services_ex),
        ("GVA", "GVA_PUBLIC_ADMIN", public_admin),
        ("NET_TAXES_ON_PRODUCTS", "TOTAL", 10.0),
    ]
    for measure, sector, value in specs:
        rows.append(_candidate_row(geo_id, year, measure, sector, value, special=special))


class MunicipalRegressionTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="gdp_municipal_")
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _write_municipal_inputs(self):
        ibge_2002 = self.root / "raw/municipal/ibge_2002_2009.xlsx"
        ibge_2010 = self.root / "raw/municipal/ibge_2010_2023.xlsx"
        dane = self.root / "raw/municipal/dane_vam_2011_2024p.xlsx"
        div = self.root / "evidence/municipal/dane_divipola_municipios.json"
        _make_ibge_workbook(ibge_2002, "PIB_dos_Municípios", [{
            "year": 2009, "uf": 11, "code": 1100015, "name": "Alta Floresta",
            "agri": 10, "industry": 20, "services_ex": 30, "public_admin": 5,
            "gva_total": 65, "net_taxes": 5, "gdp": 70, "gdp_pc": 2.5,
        }])
        _make_ibge_workbook(ibge_2010, "PIB dos Municípios", [
            {"year": 2010, "uf": 11, "code": 1100015, "name": "Alta Floresta",
             "agri": 20, "industry": 30, "services_ex": 40, "public_admin": 10,
             "gva_total": 100, "net_taxes": 10, "gdp": 110, "gdp_pc": 4.0},
            {"year": 2021, "uf": 11, "code": 1100015, "name": "Alta Floresta",
             "agri": 25, "industry": 35, "services_ex": 45, "public_admin": 10,
             "gva_total": 115, "net_taxes": 12, "gdp": 127, "gdp_pc": 4.2},
            {"year": 2022, "uf": 11, "code": 1100015, "name": "Alta Floresta",
             "gdp": 140, "gdp_pc": 4.6},
        ])
        _make_dane_workbook(dane)
        _make_divipola(div)

    def test_view_rules_negative_and_positive_cases(self):
        base = dict(geo_id="1100015", year=2010, gva_total=100, gva_agri=20,
                    gva_industry=30, gva_services_ex_public_admin=30, gva_public_admin=20)
        self.assertTrue(view_rules.evaluate_geoyear(**base)["included"])

        cases = [
            (dict(base, gva_total=0, gva_agri=0, gva_industry=0, gva_services_ex_public_admin=0, gva_public_admin=0),
             "gva_total_not_positive"),
            (dict(base, gva_total=100, gva_agri=0, gva_industry=0, gva_services_ex_public_admin=0, gva_public_admin=0),
             "all_three_sectors_zero"),
            (dict(base, gva_agri=20, gva_industry=20, gva_services_ex_public_admin=50, gva_public_admin=5),
             "residual_ratio_gt_1pct"),
            (dict(base, year=2022, gva_total=None, gva_agri=None, gva_industry=None,
                  gva_services_ex_public_admin=None, gva_public_admin=None),
             "no_industry_gva_published_2022_2023"),
            (dict(base, geo_id="2605459"), "special_non_ordinary_municipal_district"),
            (dict(base, geo_id="5300108"), "special_non_ordinary_municipal_district"),
            (dict(base, gva_industry=None), "missing_component_same_geo_year"),
        ]
        for kwargs, reason in cases:
            result = view_rules.evaluate_geoyear(**kwargs)
            self.assertFalse(result["included"], reason)
            self.assertIn(reason, result["reasons"])

        neg = view_rules.evaluate_geoyear("1500131", 2012, 100, 10, -5, 75, 20)
        self.assertTrue(neg["included"])
        self.assertEqual(neg["s_val"], 95)
        zero_ok = view_rules.evaluate_geoyear("1100015", 2010, 80, 0, 30, 30, 20)
        self.assertTrue(zero_ok["included"])
        self.assertEqual(zero_ok["s_val"], 50)

        # Negative test for a common services mistake: omitting public administration
        # from S would give 30 instead of 60 and break the 1% residual rule.
        svc = view_rules.evaluate_geoyear("1100015", 2010, 100, 10, 30, 30, 30)
        self.assertTrue(svc["included"])
        self.assertEqual(svc["s_val"], 60)
        self.assertNotEqual(svc["s_val"], 30)

        # A zero-filled 2022 industry/GVA payload must still be rejected by year.
        zero_filled_2022 = view_rules.evaluate_geoyear("1100015", 2022, 0, 0, 0, 0, 0)
        self.assertFalse(zero_filled_2022["included"])
        self.assertIn("no_industry_gva_published_2022_2023", zero_filled_2022["reasons"])

    def test_synthetic_candidate_cli_and_isolation_rules(self):
        self._write_municipal_inputs()
        proc = subprocess.run(
            [sys.executable, "-I", "-B", str(BUILD_CANDIDATE), "--root", str(self.root),
             "--output-dir", "out/candidate"],
            cwd=str(self.root), capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        out = self.root / "out/candidate"
        cand = pd.read_parquet(out / "local_latam_level2_candidate.parquet")
        iso = pd.read_parquet(out / "colombia_isolation_review.parquet")
        self.assertEqual(len(cand), 82)
        self.assertEqual(cand["source"].value_counts().to_dict(),
                         {"ibge_pib_municipios": 26, "dane_vam_municipio": 56})
        self.assertEqual(list(cand.columns[:13]), check_municipal.REQUIRED_13)
        recent = cand[(cand["source"] == "ibge_pib_municipios") & (cand["year"] == 2022)]
        self.assertEqual(set(recent["measure"]), {"GDP", "GDP_PC"})
        self.assertTrue((recent["sector"] == "TOTAL").all())

        dmain = cand[cand["source"] == "dane_vam_municipio"]
        self.assertEqual(set(dmain["geo_id"]), {"05001"})
        self.assertEqual(set(dmain["measure"]), {"GVA"})
        self.assertEqual(set(dmain["status"]), {"source_estimate"})
        self.assertTrue((dmain["flag_estimated"] == 1).all())
        self.assertTrue((dmain[dmain["year"] == 2024]["flag_preliminary"] == 1).all())
        self.assertEqual(len(iso), 190)
        self.assertEqual(iso["geo_id"].nunique(), 5)
        self.assertTrue((iso["level"] == -1).all())
        self.assertNotIn("05001", set(iso["geo_id"]))
        self.assertIn("94663", set(iso["geo_id"]))
        self.assertEqual(int(((iso["geo_id"] == "27493") & (iso["flag_source_zero_pending"] == 1)).sum()), 13)
        self.assertEqual(int(((iso["geo_id"] == "94663") & (iso["flag_source_zero_pending"] == 1)).sum()), 5)
        self.assertEqual(int((iso["geo_id"] == "27493").sum()), 17)
        self.assertEqual(int((iso["geo_id"] == "94663").sum()), 5)
        self.assertTrue(set(dmain["geo_id"]).isdisjoint({"11001", "27493", "88001", "91263", "94663"}))
        self.assertTrue({"Isla", "Área no municipalizada", "NOT_IN_DIVIPOLA"} <= set(iso["qa_divipola_type"]))

        # Output-safety: existing outputs cannot be overwritten without --overwrite.
        cand_pq = out / "local_latam_level2_candidate.parquet"
        before_hash = hashlib.sha256(cand_pq.read_bytes()).hexdigest()
        with self.assertRaises(FileExistsError):
            build_candidate.build_all(self.root, output_dir="out/candidate")
        self.assertEqual(hashlib.sha256(cand_pq.read_bytes()).hexdigest(), before_hash)
        # Output directory may not contain the input tree.
        with self.assertRaises(ValueError):
            build_candidate.build_all(self.root, output_dir="raw")
        # Explicit overwrite is required and allowed for our own rebuild copy.
        build_candidate.build_all(self.root, output_dir="out/candidate", overwrite=True)
        self.assertEqual(pd.read_parquet(cand_pq).shape[0], 82)

        # End-to-end synthetic Brazil view from the synthetic candidate.
        view_out = self.root / "out/views"
        vproc = subprocess.run(
            [sys.executable, "-I", "-B", str(BUILD_VIEW), "--root", str(self.root),
             "--candidate", "out/candidate/local_latam_level2_candidate.parquet",
             "--output-dir", "out/views"],
            cwd=str(self.root), capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        self.assertEqual(vproc.returncode, 0, vproc.stdout + vproc.stderr)
        view = pd.read_parquet(view_out / "brazil_current_gva_ais.parquet")
        self.assertEqual(len(view), 9)  # 2009, 2010, 2021; 2022 has no GVA
        self.assertEqual(set(view["sector"]), {"A", "I", "S"})
        self.assertEqual(int(view["year"].min()), 2009)
        self.assertEqual(int(view["year"].max()), 2021)
        self.assertTrue((view["derived_restricted_flag"] == 1).all())
        self.assertTrue((view["not_for_90_93_flag"] == 1).all())
        srows = view[view["sector"] == "S"]
        self.assertTrue((srows["public_admin_included_in_s"] == 1).all())
        self.assertTrue(((srows["value"] - (srows["gva_services_ex_public_admin_raw"] + srows["gva_public_admin_raw"])).abs() < 1e-9).all())
        view_pq = view_out / "brazil_current_gva_ais.parquet"
        view_hash = hashlib.sha256(view_pq.read_bytes()).hexdigest()
        with self.assertRaises(FileExistsError):
            view_builder.build_view(cand_pq, view_out)
        self.assertEqual(hashlib.sha256(view_pq.read_bytes()).hexdigest(), view_hash)

        # Read-only count checker works on synthetic outputs with explicit expectations.
        chk = check_municipal.check_counts(
            self.root,
            candidate="out/candidate/local_latam_level2_candidate.parquet",
            isolation="out/candidate/colombia_isolation_review.parquet",
            view="out/views/brazil_current_gva_ais.parquet",
            expect_candidate_rows=82,
            expect_isolation_rows=190,
            expect_view_rows=9,
        )
        self.assertTrue(chk["all_ok"], chk["checks"])

    def test_synthetic_brazil_view_rules_and_exclusions(self):
        rows = []
        _add_full_geoyear(rows, "1100015", 2010, 100, 10, 30, 40, 20)
        _add_full_geoyear(rows, "1500131", 2012, 100, 10, -5, 75, 20)
        _add_full_geoyear(rows, "1400010", 2010, 80, 0, 30, 30, 20)
        _add_full_geoyear(rows, "2605459", 2010, 100, 10, 30, 40, 20, special=1)
        _add_full_geoyear(rows, "5300108", 2010, 100, 10, 30, 40, 20, special=1)
        _add_full_geoyear(rows, "1100015", 2021, 100, 10, 30, 40, 18)
        _add_full_geoyear(rows, "1200013", 2010, 0, 0, 0, 0, 0)
        _add_full_geoyear(rows, "1300012", 2010, 100, 10, 30, 40, 20)
        # Drop one component to exercise missing_component.
        rows = [r for r in rows if not (
            r["geo_id"] == "1300012" and r["measure"] == "GVA" and r["sector"] == "GVA_PUBLIC_ADMIN"
        )]
        # 2022 has only GDP/GDP_PC for 1100015; also inject a zero-filled 2022 GVA
        # payload for another geo to prove "2022 industry zero-fill" is rejected.
        rows.append(_candidate_row("1100015", 2022, "GDP", "TOTAL", 150))
        rows.append(_candidate_row("1100015", 2022, "GDP_PC", "TOTAL", 5.0, gva_missing=1))
        _add_full_geoyear(rows, "1600012", 2022, 0, 0, 0, 0, 0)

        cand_dir = self.root / "candidate"
        cand_dir.mkdir(parents=True)
        pd.DataFrame(rows).to_parquet(cand_dir / "local_latam_level2_candidate.parquet", index=False)
        out = self.root / "views"
        result = view_builder.build_view(cand_dir / "local_latam_level2_candidate.parquet", out, expect_view_rows=9)
        self.assertEqual(result["view_rows"], 9)
        self.assertEqual(result["included_geoyears"], 3)
        self.assertEqual(result["excluded_geoyears"], 7)
        view = pd.read_parquet(out / "brazil_current_gva_ais.parquet")
        self.assertTrue((view.groupby(["geo_id", "year"]).size() == 3).all())
        self.assertEqual(sorted(set(view["year"].tolist())), [2010, 2012])
        self.assertNotIn("2605459", set(view["geo_id"]))
        self.assertNotIn("5300108", set(view["geo_id"]))
        self.assertTrue(((view["residual_ratio"].astype(float)) <= 0.01).all())
        self.assertEqual(int((view["value"] < 0).sum()), 1)
        self.assertEqual(int((view["value"] == 0).sum()), 1)
        self.assertTrue((view["flag_negative_component"] == 1).sum() == 1)
        self.assertTrue((view["flag_zero_component"] == 1).sum() == 1)
        srows = view[view["sector"] == "S"]
        self.assertTrue(((srows["value"] - (srows["gva_services_ex_public_admin_raw"] + srows["gva_public_admin_raw"])).abs() < 1e-9).all())
        ex = pd.read_csv(out / "brazil_current_gva_ais_exclusions.csv")
        reasons = ";".join(ex["exclusion_reasons"].tolist())
        for expected in (
            "special_non_ordinary_municipal_district",
            "residual_ratio_gt_1pct",
            "gva_total_not_positive",
            "missing_component_same_geo_year",
            "no_industry_gva_published_2022_2023",
        ):
            self.assertIn(expected, reasons)
        ex_2022 = ex[(ex["geo_id"].astype(str) == "1600012") & (ex["year"] == 2022)]
        self.assertEqual(len(ex_2022), 1)
        self.assertIn("no_industry_gva_published_2022_2023", ex_2022["exclusion_reasons"].iloc[0])
        self.assertIn("all_three_sectors_zero", ex_2022["exclusion_reasons"].iloc[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
