# -*- coding: utf-8 -*-
"""Data-free tests for Round-05 iteration parsers and PURR alias repair."""
from __future__ import annotations
import csv
import io
import sys
import zipfile
from pathlib import Path

import openpyxl
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline/iterations"))
import bea_county  # noqa: E402
import kenya_gcp  # noqa: E402
import purr_repair  # noqa: E402


def test_bea_parser_keeps_leading_zeros_skips_index_and_missing(tmp_path):
    header = ["GeoFIPS", "GeoName", "Region", "TableName", "LineCode", "IndustryClassification", "Description", "Unit", "2020", "2021"]
    rows = [
        [' "00000"', "United States", " ", "CAGDP1", "3", "...", "Current-dollar GDP", "Thousands of dollars", "100", "110"],
        [' "91000"', "New England", " ", "CAGDP1", "3", "...", "Current-dollar GDP", "Thousands of dollars", "50", "55"],
        [' "01000"', "Alabama", "5", "CAGDP1", "3", "...", "Current-dollar GDP", "Thousands of dollars", "40", "42"],
        [' "01001"', "Autauga, AL", "5", "CAGDP1", "3", "...", "Current-dollar GDP", "Thousands of dollars", "10", "11"],
        [' "01001"', "Autauga, AL", "5", "CAGDP1", "1", "...", "Real GDP", "Thousands of chained 2017 dollars", "9", "(NA)"],
        [' "01001"', "Autauga, AL", "5", "CAGDP1", "2", "...", "Quantity index", "Quantity index", "1", "2"],
    ]
    text = io.StringIO()
    w = csv.writer(text)
    w.writerow(header); w.writerows(rows)
    z = tmp_path / "CAGDP1.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("CAGDP1__ALL_AREAS_2020_2021.csv", text.getvalue().encode("cp1252"))
    df, meta = bea_county.parse_cagdp1_zip(z)
    assert set(df.source_geo_id) == {"01000", "01001"}
    assert set(df.level) == {1, 2}
    assert not df.geo_id.str.contains("91000").any()
    assert set(df.source_geo_id[df.level == 2]) == {"01001"}
    assert df.loc[df.level == 2, "parent_id"].tolist() == ["US_FIPS_01000"] * df.loc[df.level == 2].shape[0]
    assert set(df.price) == {"current", "chained_2017"}
    assert str(df.loc[df.level == 2, "source_geo_id"].iloc[0]).startswith("0")
    assert len(df) == 5  # state current 2 + county current 2 + county real 1; index/NA excluded
    assert set(df.year) == {2020, 2021}
    assert meta["county_entries"] == 1 and meta["state_entries"] == 1
    assert meta["suppressed_or_missing_cells"].get("(NA)") == 1


def test_purr_repair_quarantines_only_overlapping_ambiguous_rows():
    rows = []
    for year, val in [(2000, 1.0), (2001, 2.0)]:
        rows.append({"bps_code": "X1", "geo_id": "A", "year": year, "sector": "TOTAL", "price": "current", "unit": "u", "value": val})
    for year, val in [(2001, 1.5), (2002, 3.0)]:
        rows.append({"bps_code": "X1", "geo_id": "B", "year": year, "sector": "TOTAL", "price": "current", "unit": "u", "value": val})
    rows += [
        {"bps_code": "X2", "geo_id": "C", "year": 2000, "sector": "TOTAL", "price": "current", "unit": "u", "value": 0.1},
        {"bps_code": "X2", "geo_id": "D", "year": 2001, "sector": "TOTAL", "price": "current", "unit": "u", "value": 0.2},
    ]
    df = pd.DataFrame(rows)
    keep, conflict, meta = purr_repair.repair_purr_fixed(df)
    assert len(conflict) == 2 and set(conflict.geo_id) == {"A", "B"}
    assert set(conflict.year) == {2001}
    assert len(keep) == 4
    assert not keep.duplicated(["bps_code", "year", "sector", "price", "unit"]).any()
    assert set(keep.loc[keep.bps_code == "X1", "year"]) == {2000, 2002}
    assert meta["quarantined_rows"] == 2 and meta["overlap_bps_codes"] == ["X1"]
    assert meta["multi_identity_bps_codes"] == 2  # X1 overlaps; X2 is multi-name but non-overlapping
    assert set(keep.loc[keep.bps_code == "X1", "qa_version"]) == {"round04_fixed_2000bounds_v2_no_same_year_alias_overlap"}


def _make_kenya_fixture(tmp_path):
    tmp_path.mkdir(parents=True, exist_ok=True)
    # 47 synthetic counties so the parser's real cardinality checks can run data-free.
    wb = openpyxl.Workbook(); ws = wb.active
    ws.append(("GCP per County, Current Prices (2013-2017)",))
    ws.append(("synthetic test",))
    ws.append(("Table 4: Gross County Product",))
    ws.append(("Code", "County", 2013, 2014, 2015, 2016, 2017))
    for i in range(1, 48):
        ws.append((i, f"County {i}", 10 + i, 11 + i, 12 + i, 13 + i, 14 + i))
    p1 = tmp_path / "current_total.xlsx"; wb.save(p1)
    labels = [f"Activity {i}" for i in range(18)]
    headers = ["County Code", "County Name"] + labels + ["Total"]
    for fn, price, tv in [("current_detail.xlsx", 1.01, 20), ("constant_detail.xlsx", 2.02, 30)]:
        wb = openpyxl.Workbook(); ws = wb.active
        ws.append((f"synthetic {price}",))
        ws.append(tuple(headers))
        for i in range(1, 48):
            vals = [1.0] * 18
            vals[0] = tv
            name = f"County {i}"
            if fn == "constant_detail.xlsx" and i == 6:
                name = "County 6"
            ws.append([i, name] + vals + [sum(vals)])
        (tmp_path / fn).parent.mkdir(exist_ok=True)
        wb.save(tmp_path / fn)
    return p1, tmp_path / "current_detail.xlsx", tmp_path / "constant_detail.xlsx"


def test_kenya_parser_builds_total_and_18_activity_tables(tmp_path):
    # Make the first county name in Table 4 have a different internal spacing variant.
    p1, p2, p3 = _make_kenya_fixture(tmp_path)
    # Patch Table 4 county 1 to "County  1" spacing variant; parser matches by code and keeps display canonical from Table 4.
    wb = openpyxl.load_workbook(p1); ws = wb.active
    for r in range(5, 52):
        if ws.cell(r, 1).value == 1:
            ws.cell(r, 2).value = "County  1"
    wb.save(p1)
    total, act, meta = kenya_gcp.parse_kenya_workbooks(p1, p2, p3)
    assert len(total) == 282 and len(act) == 1692
    assert total.geo_id.nunique() == 47 and act.sector_native.nunique() == 18
    assert total.groupby(["year", "price"]).size().to_dict() == {
        (2013, "current"): 47, (2014, "current"): 47, (2015, "current"): 47,
        (2016, "current"): 47, (2017, "current"): 47, (2017, "constant_2017"): 47,
    }
    assert not total.duplicated(["geo_id", "year", "price", "sector", "measure"]).any()
    assert not act.duplicated(["geo_id", "year", "price", "sector_native"]).any()
    assert meta["activity_count"] == 18
    assert meta["component_sum_residual_max_abs_ksh_million"] == 0
    assert any(v["county_code"] == 1 for v in meta["county_name_spelling_variants"])



def test_bea_uses_source_unit_base_and_rejects_bad_units_and_duplicate_members(tmp_path):
    header = "GeoFIPS,GeoName,Region,TableName,LineCode,IndustryClassification,Description,Unit,2022".split(",")
    def write_zip(members):
        z = tmp_path / "CAGDP1.zip"
        with zipfile.ZipFile(z, "w") as zf:
            for name, rows in members:
                text = io.StringIO(); w = csv.writer(text)
                if rows:
                    w.writerow(header); w.writerows(rows)
                zf.writestr(name, text.getvalue().encode("cp1252"))
        return z
    rows = [["01000", "Alabama", "5", "CAGDP1", "1", "...", "Real GDP", "Thousands of chained 2022 dollars", "10"]]
    df, _ = bea_county.parse_cagdp1_zip(write_zip([("CAGDP1__ALL_AREAS_2022_2022.csv", rows)]))
    assert df.price.tolist() == ["chained_2022"] and df.unit.tolist() == ["USD_thousand_chained_2022"]
    bad = [["01000", "Alabama", "5", "CAGDP1", "1", "...", "Real GDP", "Quantity index", "10"]]
    import pytest
    with pytest.raises(ValueError, match="unexpected real-GDP unit"):
        bea_county.parse_cagdp1_zip(write_zip([("CAGDP1__ALL_AREAS_2022_2022.csv", bad)]))
    with pytest.raises(ValueError, match="exactly one ALL_AREAS"):
        bea_county.parse_cagdp1_zip(write_zip([("CAGDP1__ALL_AREAS_1.csv", rows), ("CAGDP1__ALL_AREAS_2.csv", rows)]))
    weird = [["01000", "Alabama", "5", "CAGDP1", "3", "...", "Current-dollar GDP", "Thousands of dollars", "n/a"]]
    with pytest.raises(ValueError, match="non-numeric"):
        bea_county.parse_cagdp1_zip(write_zip([("CAGDP1__ALL_AREAS_2022_2022.csv", weird)]))


def test_kenya_rejects_excess_residual_and_name_mismatch(tmp_path):
    import pytest
    p1, p2, p3 = _make_kenya_fixture(tmp_path)
    wb = openpyxl.load_workbook(p2); ws = wb.active
    # row 3 is county 1; raise its printed total by 4 over the component sum
    ws.cell(3, 21).value = ws.cell(3, 21).value + 4
    wb.save(p2)
    with pytest.raises(ValueError, match="exceeds 3.0 KSh million"):
        kenya_gcp.parse_kenya_workbooks(p1, p2, p3)
    p1, p2, p3 = _make_kenya_fixture(tmp_path / "second")
    wb = openpyxl.load_workbook(p2); ws = wb.active
    ws.cell(3, 2).value = "Different County"
    wb.save(p2)
    with pytest.raises(ValueError, match="county name mismatch"):
        kenya_gcp.parse_kenya_workbooks(p1, p2, p3)


def test_purr_rejects_missing_columns_and_duplicate_geo_keys():
    import pytest
    with pytest.raises(ValueError, match="missing required columns"):
        purr_repair.repair_purr_fixed(pd.DataFrame({"bps_code": ["x"], "geo_id": ["a"]}))
    rows = [
        {"bps_code": "X", "geo_id": "A", "year": 2000, "sector": "TOTAL", "price": "current", "unit": "u", "value": 1.0},
        {"bps_code": "X", "geo_id": "A", "year": 2000, "sector": "TOTAL", "price": "current", "unit": "u", "value": 2.0},
    ]
    with pytest.raises(ValueError, match="duplicate geo_id detail key"):
        purr_repair.repair_purr_fixed(pd.DataFrame(rows))


def test_bea_schema_year_empty_count_duplicate_and_sha_rejections(tmp_path):
    import pytest
    def z(name, text):
        p = tmp_path / name
        with zipfile.ZipFile(p, "w") as zf:
            zf.writestr("CAGDP1__ALL_AREAS_2022_2022.csv", text.encode("cp1252"))
        return p
    base = "GeoFIPS,GeoName,Region,TableName,LineCode,IndustryClassification,Description,Unit"
    with pytest.raises(ValueError, match="missing required"):
        bea_county.parse_cagdp1_zip(z("a.zip", "Foo,Bar\n1,2\n"))
    with pytest.raises(ValueError, match="no four-digit year"):
        bea_county.parse_cagdp1_zip(z("b.zip", base + '\n"01000",Alabama,5,CAGDP1,3,...,Current-dollar GDP,Thousands of dollars\n'))
    with pytest.raises(ValueError, match="no CAGDP1 data rows"):
        bea_county.parse_cagdp1_zip(z("c.zip", base + ",2022\n"))
    goodrow = '"01000",Alabama,5,CAGDP1,3,...,Current-dollar GDP,Thousands of dollars,10\n'
    good = z("d.zip", base + ",2022\n" + goodrow)
    df, _ = bea_county.parse_cagdp1_zip(good)
    with pytest.raises(ValueError, match="expected 99 state/DC"):
        bea_county.parse_cagdp1_zip(good, expected_states=99)
    with pytest.raises(ValueError, match="expected 99 county"):
        bea_county.parse_cagdp1_zip(good, expected_counties=99)
    with pytest.raises(ValueError, match="duplicate output key"):
        bea_county.parse_cagdp1_zip(z("e.zip", base + ",2022\n" + goodrow + goodrow))
    with pytest.raises(SystemExit, match="SHA-256 mismatch"):
        bea_county.main(["--zip", str(good), "--out-dir", str(tmp_path / "out"), "--expected-sha256", "0" * 64])


def test_kenya_rejects_nonnumeric_missing_count_and_duplicate_county(tmp_path):
    import pytest
    p1, p2, p3 = _make_kenya_fixture(tmp_path / "x")
    wb = openpyxl.load_workbook(p2); ws = wb.active
    ws.cell(3, 3).value = "bad"
    wb.save(p2)
    with pytest.raises(ValueError, match="non-numeric activity"):
        kenya_gcp.parse_kenya_workbooks(p1, p2, p3)
    p1, p2, p3 = _make_kenya_fixture(tmp_path / "y")
    wb = openpyxl.load_workbook(p1); ws = wb.active
    ws.delete_rows(5)
    wb.save(p1)
    with pytest.raises(ValueError, match="expected 47 counties"):
        kenya_gcp.parse_kenya_workbooks(p1, p2, p3)
    p1, p2, p3 = _make_kenya_fixture(tmp_path / "z")
    wb = openpyxl.load_workbook(p2); ws = wb.active
    ws.cell(4, 1).value = 1
    wb.save(p2)
    with pytest.raises(ValueError, match="duplicate county row"):
        kenya_gcp.parse_kenya_workbooks(p1, p2, p3)


def test_purr_rejects_nan_required_values():
    import pytest
    rows = [{"bps_code": "X", "geo_id": "A", "year": 2000, "sector": "TOTAL", "price": "current", "unit": "u", "value": float("nan")}]
    with pytest.raises(ValueError, match="missing required values"):
        purr_repair.repair_purr_fixed(pd.DataFrame(rows))
