# -*- coding: utf-8 -*-
"""Pytest-collectible negative/anomaly tests for additional_sources.

Synthetic only: no real data, no personal paths. Each test injects one anomaly
class (wrong scale, missing industry, tax duplication, forecast mixing, unknown
region, raw missing report) and asserts the ported pipeline rejects / flags it.

Run:  python -I -B -m pytest -p no:cacheprovider -q tests/additional_sources
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
PIPE = REPO / "pipeline" / "additional_sources"
if str(PIPE) not in sys.path:
    sys.path.insert(0, str(PIPE))


def _load(name):
    spec = importlib.util.spec_from_file_location("a07_" + name, PIPE / (name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


OECD_COLS = ["FREQ", "TERRITORIAL_LEVEL", "REF_AREA", "TERRITORIAL_TYPE", "MEASURE",
             "ACTIVITY", "PRICES", "UNIT_MEASURE", "TIME_PERIOD", "OBS_VALUE",
             "COUNTRY", "OBS_STATUS", "REF_YEAR_PRICE", "UNIT_MULT", "CURRENCY"]


def _oecd_root(tmp_path, gdp_rows, gva_rows=None):
    """Minimal synthetic OECD contract root (codelists + metadata + SDMX CSVs)."""
    root = tmp_path / "oecd"
    inp = root / "inputs" / "oecd"
    for d in ("gdp_v24", "gva_v24", "meta_codelist_regional", "meta_codelist_activity"):
        (inp / d).mkdir(parents=True, exist_ok=True)
    reg = {"data": {"codelists": [{"codes": [
        {"id": "AUS", "name": "Australia", "parent": "WXOECD",
         "annotations": [{"type": "COMPLEMENT", "title": "CTRY"}]},
        {"id": "AUS_R1", "name": "Region One", "parent": "AUS",
         "annotations": [{"type": "COMPLEMENT", "title": "L2"}]},
    ]}]}}
    (inp / "meta_codelist_regional" / "codelist.json").write_text(json.dumps(reg), encoding="utf-8")
    acts = ["_T", "A", "BTE", "C", "F", "GTI", "J", "K", "L", "M_N", "OTQ", "RTU"]
    (inp / "meta_codelist_activity" / "codelist.json").write_text(
        json.dumps({"data": {"codelists": [{"codes": [{"id": a, "name": a} for a in acts]}]}}),
        encoding="utf-8")
    pd.DataFrame(gdp_rows, columns=OECD_COLS).to_csv(inp / "gdp_v24" / "data.csv", index=False)
    if gva_rows is not None:
        pd.DataFrame(gva_rows, columns=OECD_COLS).to_csv(inp / "gva_v24" / "data.csv", index=False)
    meta = pd.DataFrame([{"Dataflow": "Gross domestic product - Regions", "ISO": "AUS",
                          "Country": "Australia", "Source": "ABS"}])
    with pd.ExcelWriter(inp / "oecd_regional_metadata.xlsx", engine="openpyxl") as xw:
        meta.to_excel(xw, sheet_name="regional_data_source", index=False)
    return root


def _oecd_row(area="AUS", level="CTRY", measure="GDP", activity="_T", prices="V",
              value=100.0, mult=6, ref=2020):
    return ["A", level, area, "_Z", measure, activity, prices, "USD_PPP", 2020, value,
            "AUS", "A", ref, mult, "USD"]


def test_wrong_scale_unit_mult_rejected(tmp_path):
    """Wrong multiplier (UNIT_MULT=3 instead of 6 for USD_PPP million) must be rejected."""
    mod = _load("oecd_regional_clean")
    rows = [_oecd_row(mult=3, value=100.0)]
    root = _oecd_root(tmp_path, rows)
    geo = mod.build_geo_lookup(root / "inputs" / "oecd" / "meta_codelist_regional" / "codelist.json")
    acts = mod.build_activity_lookup(root / "inputs" / "oecd" / "meta_codelist_activity" / "codelist.json")
    with pytest.raises(ValueError, match="Unexpected UNIT_MULT"):
        mod.build_gdp(root, geo, acts, {"GDP": {}, "GVA": {}})


def test_kidb_unit_mult_scaling_applied(tmp_path):
    """KIDB values must be scaled exactly by 10**UNIT_MULT (1e6 vs 1e0 => factor 1e6)."""
    mod = _load("asia_kidb_geda_clean")
    root = tmp_path / "asia"
    inp = root / "inputs" / "asia"
    (inp / "kidb_test").mkdir(parents=True)
    (inp / "kidb_codelist_economy").mkdir(parents=True)
    cols = ["ECONOMY_CODE", "TIME_PERIOD", "OBS_VALUE", "UNIT", "UNIT_MULT", "OBS_STATUS",
            "FOOTNOTE", "DATA_SOURCE", "METHODOLOGY", "REF_YEAR", "BASE_YEAR"]
    rows = [
        ["THA", "2020", "100.0", "LCU", "6", "A", "", "NSO", "", "2020", ""],
        ["THA", "2021", "100.0", "LCU", "0", "A", "", "NSO", "", "2021", ""],
        ["THA", "2022", "100.0", "LCU", "9", "A", "", "NSO", "", "2022", ""],
    ]
    pd.DataFrame(rows, columns=cols).to_csv(inp / "kidb_test" / "NGDP_XDC.csv", index=False)
    (inp / "kidb_codelist_economy" / "CL_ECONOMY_CODES.json").write_text(
        json.dumps({"data": {"codelists": [{"codes": [{"id": "THA", "name": "Thailand"}]}]}}),
        encoding="utf-8")
    manifest = {"files": [{"source": "kidb", "directory": "kidb_test",
                           "filename": "NGDP_XDC.csv", "iso3": "THA",
                           "country_or_area": "Thailand"}]}
    df, info = mod.parse_kidb(manifest, root)
    by_year = df.set_index("year")["value"].astype(float).to_dict()
    assert by_year[2020] == pytest.approx(1e8)
    assert by_year[2021] == pytest.approx(100.0)
    assert by_year[2022] == pytest.approx(1e11)
    assert by_year[2022] / by_year[2021] == pytest.approx(1e9)  # scale path, not silent
    assert info["stats"]["rows"] == 3


def test_missing_industry_blocks_derived_group(tmp_path):
    """Missing one of the 10 GVA partition sectors -> no I/S derived, reason recorded."""
    mod = _load("oecd_regional_clean")
    gva_vals = {"A": 10.0, "_T": 75.0, "BTE": 20.0, "F": 5.0, "GTI": 10.0, "J": 5.0,
                "K": 5.0, "L": 5.0, "M_N": 5.0, "OTQ": 5.0, "RTU": 5.0}  # note: no C needed
    gva_vals_missing = {k: v for k, v in gva_vals.items() if k != "J"}
    gva_rows = [_oecd_row(measure="GVA", activity=a, value=v) for a, v in gva_vals_missing.items()]
    root = _oecd_root(tmp_path, [_oecd_row()], gva_rows)
    geo = mod.build_geo_lookup(root / "inputs" / "oecd" / "meta_codelist_regional" / "codelist.json")
    acts = mod.build_activity_lookup(root / "inputs" / "oecd" / "meta_codelist_activity" / "codelist.json")
    gva, _ = mod.build_gva(root, geo, acts, {"GDP": {}, "GVA": {}})
    derived, decisions, _ = mod.derive_current_gva_groups(gva)
    assert derived.empty
    reasons = set(decisions["reason"].astype(str))
    assert "incomplete_group_components" in reasons
    s_dec = decisions[(decisions["group"] == "S") & (decisions["price"] == "current")].iloc[0]
    assert s_dec["decision"] == "not_usable" and "J" in str(s_dec["missing_components"])


def test_ardeco_missing_sector_blocks_derivation(tmp_path):
    """ARDECO: missing one partition sector -> closure cannot pass -> zero derived rows."""
    mod = _load("ardeco_clean")
    sectors = ["A", "B-E", "F", "G-I", "J", "K", "L", "M_N", "O-Q", "R-U"]
    sector_df = pd.DataFrame([
        {"geo_id": "DE", "year": 2020, "sector": s, "value": 10.0, "source_variable": "SUVGZ",
         "unit": "MIO_EUR", "price": "current", "geo_name": "Germany", "iso3": "DEU",
         "level": 0, "parent_id": "", "native_level": "NUTS0", "native_level_code": 0,
         "native_code": "DE", "geo_level_type": "country"}
        for s in sectors if s != "K"
    ])
    total_df = pd.DataFrame([{
        "geo_id": "DE", "year": 2020, "value": 100.0, "source_variable": "SUVGE",
        "unit": "MIO_EUR", "price": "current", "geo_name": "Germany", "iso3": "DEU",
        "level": 0, "parent_id": "", "native_level": "NUTS0", "native_level_code": 0,
        "native_code": "DE", "geo_level_type": "country"}])
    derived, cov, stats = mod.build_derived_broad(sector_df, total_df)
    assert derived.empty
    assert stats["n_derived_total"] == 0
    assert stats["n_complete10"] == 0


def test_tax_component_kept_separate_and_detail_not_double_counted(tmp_path):
    """(a) ARDECO derived I must be B-E + F and never add detail C; (b) CEPALSTAT tax rows -> auxiliary."""
    mod_a = _load("ardeco_clean")
    values = {"A": 10.0, "B-E": 20.0, "C": 15.0, "B_D_E": 5.0, "F": 5.0, "G-I": 10.0,
              "J": 5.0, "K": 5.0, "L": 5.0, "M_N": 5.0, "O-Q": 5.0, "R-U": 5.0}
    rows = [{"geo_id": "DE", "year": 2020, "sector": s, "value": v, "source_variable": "SUVGZ",
             "unit": "MIO_EUR", "price": "current", "geo_name": "Germany", "iso3": "DEU",
             "level": 0, "parent_id": "", "native_level": "NUTS0", "native_level_code": 0,
             "native_code": "DE", "geo_level_type": "country"} for s, v in values.items()]
    total = pd.DataFrame([{"geo_id": "DE", "year": 2020, "value": 75.0, "source_variable": "SUVGE",
                           "unit": "MIO_EUR", "price": "current", "geo_name": "Germany",
                           "iso3": "DEU", "level": 0, "parent_id": "", "native_level": "NUTS0",
                           "native_level_code": 0, "native_code": "DE", "geo_level_type": "country"}])
    derived, _, stats = mod_a.build_derived_broad(pd.DataFrame(rows), total)
    i_val = float(derived.loc[derived["sector"] == "I", "value"].iloc[0])
    assert i_val == pytest.approx(25.0)          # B-E + F
    assert i_val != pytest.approx(40.0)          # would be the case if detail C were added again
    assert (derived["sector"] == "C").sum() == 0

    mod_c = _load("cepalstat_latam_clean")
    cfg = {"indicator_id": 1, "iso3": "CHL", "country_name": "Chile", "price": "current",
           "unit_std": "USD_million", "price_method": "current", "base_year": None,
           "is_pc": False, "currency": "USD", "currency_basis": "usd", "scale": "million",
           "unit_raw": "Millions of dollars"}
    acts = [(1, "[B1GQ] Gross domestic product"), (2, "[D21] Taxes on products"),
            (3, "[D_21X31] Taxes less subsidies on products")]
    payload = {"body": {
        "metadata": {"indicator_name": "x", "unit": "x", "note": "", "calculation_methodology": ""},
        "dimensions": [
            {"name": "Subnational administrative division", "id": "geo",
             "members": [{"id": 1, "name": "Chile", "parent": 999}]},
            {"name": "Years__ESTANDAR", "id": "year", "members": [{"id": 1, "name": "2020"}]},
            {"name": "Economic activity", "id": "act", "members": [{"id": a, "name": n} for a, n in acts]},
        ],
        "data": [{"dim_geo": 1, "dim_year": 1, "dim_act": 1, "value": 1000.0, "notes_ids": ""},
                 {"dim_geo": 1, "dim_year": 1, "dim_act": 2, "value": 50.0, "notes_ids": ""},
                 {"dim_geo": 1, "dim_year": 1, "dim_act": 3, "value": 10.0, "notes_ids": ""}],
        "footnotes": []}, "footer": {"records": 3}}
    main, aux = mod_c.build_indicator_frame(cfg, payload, {"root_geo_id": 999})
    assert "D21" not in set(main["sector_code_raw"]) and "D_21X31" not in set(main["sector_code_raw"])
    assert set(aux["sector_code_raw"]) == {"D21", "D_21X31"}
    assert set(main["measure"]) == {"GDP"}
    assert set(aux["measure"]) == {"TAXES_ON_PRODUCTS", "TAX_LESS_SUBSIDIES"}
    assert float(main["value"].sum()) == pytest.approx(1000.0)  # taxes not folded into GDP


def test_forecast_and_estimate_mixing_flagged(tmp_path):
    """IMF 2025 estimate / 2026 projection must not be labelled compiled; ARDECO 2025/2026 flagged."""
    mod_i = _load("unsd_imf_clean")
    root = tmp_path / "nat"
    d = root / "inputs" / "national" / "IMF_WEO"
    d.mkdir(parents=True)
    (d / "countries.json").write_text(json.dumps({"countries": {"USA": {"label": "United States"}}}),
                                      encoding="utf-8")
    for ind in ("NGDPD", "NGDPDPC", "PPPGDP", "PPPPC"):
        vals = {"USA": {"2024": 100.0, "2025": 105.0, "2026": 110.0}}
        (d / (ind + ".json")).write_text(json.dumps({"values": {ind: vals}}), encoding="utf-8")
    ref = {"official_iso3": {"USA"}, "m49_to_iso3": {}}
    df = mod_i.build_imf(root / "inputs" / "national", ref)
    g = df[(df["measure"] == "GDP") & (df["price"] == "current")].set_index("year")
    assert g.loc[2024, "status"] == "compiled"
    assert g.loc[2025, "status"] == "inferred_estimate" and str(g.loc[2025, "is_estimate"]) == "1"
    assert g.loc[2026, "status"] == "inferred_projection" and str(g.loc[2026, "is_projection"]) == "1"
    assert str(g.loc[2026, "is_projection"]) != "0"
    assert not (df["status"] == "compiled").loc[df["year"] > 2024].any()

    mod_a = _load("ardeco_clean")
    st26 = mod_a.status_of_year(2026)
    st25 = mod_a.status_of_year(2025)
    st99 = mod_a.status_of_year(1999)
    assert st26[1] is True and "forecast" in st26[0]
    assert st25[1] is True and ("estimate" in st25[0] or "forecast" in st25[0])
    assert st99[2] is True and "backcast" in st99[0]
    assert mod_a.derived_status_of_year(2026)[1] is True


def test_unknown_region_rejected(tmp_path):
    """Geo id absent from codelist must fail fast (OECD); unlinked CEPALSTAT parent fails too."""
    mod = _load("oecd_regional_clean")
    rows = [_oecd_row(area="AUS_X_UNKNOWN", level="L2")]
    root = _oecd_root(tmp_path, rows, [_oecd_row(measure="GVA", activity="_T", value=75.0)])
    with pytest.raises(ValueError, match="Unmatched geo_ids"):
        mod.build_all(root)

    mod_c = _load("cepalstat_latam_clean")
    cfg = {"indicator_id": 9, "iso3": "CHL", "country_name": "Chile", "price": "current",
           "unit_std": "USD_million", "price_method": "current", "base_year": None,
           "is_pc": False, "currency": "USD", "currency_basis": "usd", "scale": "million",
           "unit_raw": "Millions of dollars"}
    payload = {"body": {
        "metadata": {"indicator_name": "x", "unit": "x", "note": "", "calculation_methodology": ""},
        "dimensions": [
            {"name": "Subnational administrative division", "id": "geo",
             "members": [{"id": 1, "name": "Chile", "parent": 999},
                         {"id": 2, "name": "Unlinked region", "parent": 12345}]},
            {"name": "Years__ESTANDAR", "id": "year", "members": [{"id": 1, "name": "2020"}]},
            {"name": "Economic activity", "id": "act",
             "members": [{"id": 1, "name": "[B1GQ] Gross domestic product"}]},
        ],
        "data": [{"dim_geo": 1, "dim_year": 1, "dim_act": 1, "value": 1.0, "notes_ids": ""}],
        "footnotes": []}, "footer": {"records": 1}}
    with pytest.raises(ValueError, match="Unlinked geography"):
        mod_c.build_indicator_frame(cfg, payload, {"root_geo_id": 999})


def test_raw_missing_report_excluded_not_fabricated(tmp_path):
    """Raw non-numeric/blank/missing observations are excluded or rejected, never imputed."""
    # KIDB: placeholder value + out-of-window year
    mod_k = _load("asia_kidb_geda_clean")
    root = tmp_path / "asia"
    inp = root / "inputs" / "asia"
    (inp / "kidb_t").mkdir(parents=True)
    (inp / "kidb_codelist_economy").mkdir(parents=True)
    cols = ["ECONOMY_CODE", "TIME_PERIOD", "OBS_VALUE", "UNIT", "UNIT_MULT", "OBS_STATUS",
            "FOOTNOTE", "DATA_SOURCE", "METHODOLOGY", "REF_YEAR", "BASE_YEAR"]
    rows = [["THA", "2020", "N.A.", "LCU", "6", "A", "", "NSO", "", "2020", ""],
            ["THA", "2019", "", "LCU", "6", "A", "", "NSO", "", "2019", ""],
            ["THA", "2021", "100.0", "LCU", "6", "A", "", "NSO", "", "2021", ""],
            ["THA", "1990", "5.0", "LCU", "6", "A", "", "NSO", "", "1990", ""]]
    pd.DataFrame(rows, columns=cols).to_csv(inp / "kidb_t" / "NGDP_XDC.csv", index=False)
    (inp / "kidb_codelist_economy" / "CL_ECONOMY_CODES.json").write_text(
        json.dumps({"data": {"codelists": [{"codes": [{"id": "THA", "name": "Thailand"}]}]}}),
        encoding="utf-8")
    manifest = {"files": [{"source": "kidb", "directory": "kidb_t",
                           "filename": "NGDP_XDC.csv", "iso3": "THA",
                           "country_or_area": "Thailand"}]}
    df, info = mod_k.parse_kidb(manifest, root)
    assert len(df) == 1 and int(df["year"].iloc[0]) == 2021
    assert info["stats"]["excluded_nonfinite"] == 2 and info["stats"]["excluded_year"] == 1
    assert not df["value"].isna().any()

    # GEDA: non-numeric GDP row excluded, counted
    (inp / "geda_t").mkdir(parents=True)
    pd.DataFrame([
        {"Country": "Thailand", "Region": "Bangkok", "GDP": 100.0, "Population": 10.0,
         "Area": 2.0, "Percapita GDP": 10.0},
        {"Country": "Thailand", "Region": "Missing", "GDP": "NA", "Population": "",
         "Area": "", "Percapita GDP": ""},
    ]).to_csv(inp / "geda_t" / "t.csv", index=False)
    manifest2 = {"files": [{"source": "geda", "directory": "geda_t", "filename": "t.csv",
                            "iso3": "THA", "country_or_area": "Thailand"}]}
    gdf, ginfo = mod_k.parse_geda(manifest2, root)
    assert len(gdf) == 1 and ginfo["stats"]["excluded"] == 1

    # OECD: blank OBS_VALUE row must raise rather than fabricate
    mod_o = _load("oecd_regional_clean")
    bad = _oecd_row()
    bad[9] = np.nan
    root2 = _oecd_root(tmp_path / "oecd_miss", [bad], [_oecd_row(measure="GVA", activity="_T")])
    with pytest.raises(ValueError):
        mod_o.build_all(root2)

def test_ardeco_sector_and_total_routing_both_directions(tmp_path):
    """Explicit routing: sector files never enter total table; TOTAL files never enter sector table;
    isolated (EU27/Extra-Regio) rows go only to auxiliary; derived I/S only in sector table."""
    mod = _load("ardeco_clean")
    root = tmp_path / "ardeco"
    inp = root / "inputs" / "ardeco"
    raw = inp / "raw"
    raw.mkdir(parents=True)

    def wcsv(name, rows):
        pd.DataFrame(rows).to_csv(raw / name, index=False)

    def row(geo, level, value, sector, name="X"):
        return {"TERRITORY_ID": geo, "YEAR": 2020, "LEVEL_ID": level, "NAME_HTML": name,
                "VALUE": value, "SECTOR": sector}

    wcsv("gdp.csv", [row("DE", 0, 100.0, "TOTAL", "Germany")])
    wcsv("gva_tot.csv", [row("DE", 0, 75.0, "TOTAL", "Germany")])
    wcsv("eu.csv", [row("EU27_2020", 9, 400.0, "TOTAL", "EU27")])
    wcsv("xr.csv", [row("DEZ", 1, 5.0, "TOTAL", "Extra-Regio DE")])
    sectors = {"A": 10.0, "B-E": 20.0, "C": 15.0, "B_D_E": 5.0, "F": 5.0, "G-I": 10.0,
               "J": 5.0, "K": 5.0, "L": 5.0, "M_N": 5.0, "O-Q": 5.0, "R-U": 5.0}
    man = [{"file": "gdp.csv", "variable": "SUVGD", "unit": "MIO_EUR", "nuts_version": 2024, "sector": "TOTAL"},
           {"file": "gva_tot.csv", "variable": "SUVGE", "unit": "MIO_EUR", "nuts_version": 2024, "sector": "TOTAL"},
           {"file": "eu.csv", "variable": "SUVGE", "unit": "MIO_EUR", "nuts_version": 2024, "sector": "TOTAL"},
           {"file": "xr.csv", "variable": "SUVGE", "unit": "MIO_EUR", "nuts_version": 2024, "sector": "TOTAL"}]
    for i, (sec, v) in enumerate(sectors.items()):
        fn = "sec%d.csv" % i
        wcsv(fn, [row("DE", 0, v, sec, "Germany")])
        man.append({"file": fn, "variable": "SUVGZ", "unit": "MIO_EUR", "nuts_version": 2024, "sector": sec})
    pd.DataFrame(man).to_csv(inp / "manifest.csv", index=False)
    mod.build_all(root)
    total = pd.read_parquet(root / "clean" / "ardeco_gdp_gva_total_nuts.parquet")
    sector = pd.read_parquet(root / "clean" / "ardeco_gva_sector_nuts.parquet")
    aux = pd.read_parquet(root / "auxiliary" / "ardeco_gdp_gva_aggregates_extra_regio.parquet")
    # direction 1: sector-file rows (sector != TOTAL) only in sector table, never in total
    assert set(total["source_variable"]) == {"SUVGD", "SUVGE"}
    assert set(total["sector"]) == {"TOTAL"}
    assert (total["geo_id"] == "DE").all() and int(total["level"].max()) == 0
    # direction 2: TOTAL files never leak into sector table except explicit derived I/S rows
    base_sector = sector[~sector["is_derived"].astype(bool)]
    assert set(base_sector["source_variable"]) == {"SUVGZ"}
    assert "TOTAL" not in set(base_sector["sector"])  # TOTAL GVA row not duplicated into sector table
    assert set(base_sector["sector"]) == set(sectors)
    derived = sector[sector["is_derived"].astype(bool)]
    assert set(derived["sector"]) == {"I", "S"} and len(derived) == 2
    assert float(derived.loc[derived["sector"] == "I", "value"].iloc[0]) == pytest.approx(25.0)
    # isolated rows only in auxiliary
    assert set(aux["geo_id"]) == {"EU27_2020", "DEZ"} and (aux["level"] == -1).all()
    assert not total["geo_id"].isin(["EU27_2020", "DEZ"]).any()
    assert not sector["geo_id"].isin(["EU27_2020", "DEZ"]).any()

def test_china_unknown_no_data_and_mask_zero_not_report_candidates():
    """China contract: unknown/no_data never become reportable; no_data placeholder zeros emit
    nothing; valid_total=0 / valid_sector=0 and non-positive values cannot be report candidates."""
    mod = _load("china_internal_contract")
    # status vocabulary
    assert mod.classify_quality("no_data") == "no_data"
    assert mod.classify_quality("missing") == "no_data"
    assert mod.classify_quality("some_unrecognized_label") == "unknown"
    assert mod.classify_quality("") == "unknown"
    assert mod.classify_quality(None) == "unknown"
    assert mod.classify_quality("raw") == "reported"
    assert mod.classify_quality("interpolated") == "interpolated"
    for bad in ("", "xyz", "no_data", "missing"):
        assert mod.classify_quality(bad) != "reported_other"

    cols = ["year", "unit_code", "unit_name", "parent_code", "level_code", "region_group",
            "gdp_nominal", "gva_primary", "gva_secondary", "gva_tertiary", "deflator_2020",
            "quality_flag", "source_tag"]
    rows = [
        # valid reported unit
        [2020, "A1", "Valid", "0", 1, "mainland", 100.0, 10.0, 30.0, 60.0, 100.0, "raw", "s"],
        # no_data placeholder with fake zero -> must emit NOTHING
        [2020, "N1", "NoDataZero", "0", 1, "mainland", 0.0, 0.0, 0.0, 0.0, 100.0, "no_data", "s"],
        # no_data placeholder with nonzero value -> still emits nothing
        [2020, "N2", "NoDataVal", "0", 1, "mainland", 50.0, 5.0, 20.0, 25.0, 100.0, "no_data", "s"],
        # unknown status -> emits nothing (not reported_other)
        [2020, "U1", "UnknownStatus", "0", 1, "mainland", 70.0, 7.0, 21.0, 42.0, 100.0, "weird_flag", "s"],
        # reported but zero GDP -> rows may exist only as non-candidates
        [2020, "Z1", "ReportedZero", "0", 1, "mainland", 0.0, 0.0, 0.0, 0.0, 100.0, "raw", "s"],
        # reported but mask valid_total=0 -> non-candidate
        [2020, "M1", "MaskTotalZero", "0", 1, "mainland", 80.0, 8.0, 24.0, 48.0, 100.0, "raw", "s"],
        # reported but mask valid_sector=0 -> non-candidate
        [2020, "M2", "MaskSectorZero", "0", 1, "mainland", 90.0, 9.0, 27.0, 54.0, 100.0, "raw", "s"],
    ]
    syn = pd.DataFrame(rows, columns=cols)
    masks = pd.DataFrame([
        {"year": 2020, "unit_code": "M1", "valid_total": 0, "valid_sector": 1, "sector_mask": "111"},
        {"year": 2020, "unit_code": "M2", "valid_total": 1, "valid_sector": 0, "sector_mask": "111"},
    ])
    enr = mod.standardize_positions(syn)
    assert set(enr["status_detail"]) >= {"no_data", "unknown"}
    assert "reported_other" not in set(enr["status_detail"])
    enr = mod.attach_masks(enr, masks)
    long = mod.build_long(enr)
    errs = mod.validate_contract(long)
    assert errs == [], errs
    # no_data & unknown units produce no rows at all (fake zeros never generated)
    assert not long["geo_id"].isin(["N1", "N2", "U1"]).any()
    assert not long["status"].isin(["no_data", "unknown", "reported_other"]).any()
    # candidate gate: only positive, known-status, mask-valid rows
    assert bool(long.loc[long["geo_id"] == "A1", "report_candidate"].all())
    for gid in ("Z1", "M1", "M2"):
        sub = long[long["geo_id"] == gid]
        if len(sub):
            assert not bool(sub["report_candidate"].astype(bool).any()), gid
    assert long["report_candidate"].dtype == bool
    # rows that exist with value 0 must never be candidates
    zero_rows = long[long["value"] <= 0]
    if len(zero_rows):
        assert not bool(zero_rows["report_candidate"].any())
    # validate_contract catches injected bad candidate/status
    bad1 = long.copy()
    bad1["report_candidate"] = True
    idx = bad1.index[bad1["value"] <= 0][0]
    bad1.loc[idx, "report_candidate"] = True
    assert any("non-positive" in e or "mask" in e for e in mod.validate_contract(bad1))
    bad2 = long.copy()
    bad2.loc[bad2.index[0], "status"] = "reported_other"
    assert any("non-reportable status" in e for e in mod.validate_contract(bad2))

def test_china_only_explicit_reported_is_report_candidate():
    """Only explicit 'reported' rows may be report candidates; interpolated/backcast/predicted/
    estimated keep their provenance status (never upgraded) and stay non-candidates; unknown
    and no_data are prohibited as observations."""
    mod = _load("china_internal_contract")
    assert mod.REPORT_CANDIDATE_STATUSES == ("reported",)
    cols = ["year", "unit_code", "unit_name", "parent_code", "level_code", "region_group",
            "gdp_nominal", "gva_primary", "gva_secondary", "gva_tertiary", "deflator_2020",
            "quality_flag", "source_tag"]
    rows = [
        [2020, "R1", "Reported", "0", 1, "mainland", 100.0, 10.0, 30.0, 60.0, 100.0, "raw", "s"],
        [2020, "I1", "Interp", "0", 1, "mainland", 110.0, 11.0, 33.0, 66.0, 100.0, "interpolated", "s"],
        [2020, "B1", "Backcast", "0", 1, "mainland", 120.0, 12.0, 36.0, 72.0, 100.0, "parent_backcast", "s"],
        [2020, "P1", "Predicted", "0", 1, "mainland", 130.0, 13.0, 39.0, 78.0, 100.0, "predicted_growth", "s"],
        [2020, "E1", "Estimated", "0", 1, "mainland", 140.0, 14.0, 42.0, 84.0, 100.0, "estimated", "s"],
        [2020, "N1", "NoData", "0", 1, "mainland", 0.0, 0.0, 0.0, 0.0, 100.0, "no_data", "s"],
        [2020, "U1", "Unknown", "0", 1, "mainland", 150.0, 15.0, 45.0, 90.0, 100.0, "mystery", "s"],
    ]
    enr = mod.standardize_positions(pd.DataFrame(rows, columns=cols))
    enr = mod.attach_masks(enr, None)
    long = mod.build_long(enr)
    assert mod.validate_contract(long) == []
    # statuses preserved (no upgrading)
    got_status = long.groupby("geo_id")["status"].first().to_dict()
    assert got_status == {"R1": "reported", "I1": "interpolated", "B1": "parent_backcast",
                          "P1": "predicted_growth", "E1": "estimated"}
    # unknown / no_data prohibited as observations -> no rows at all
    assert not long["geo_id"].isin(["N1", "U1"]).any()
    # only explicit reported rows are candidates; all other provenance rows are not
    for gid in ("I1", "B1", "P1", "E1"):
        sub = long[long["geo_id"] == gid]
        assert len(sub) > 0
        assert not bool(sub["report_candidate"].any()), gid
    assert bool(long.loc[long["geo_id"] == "R1", "report_candidate"].all())
    assert set(long.loc[long["report_candidate"].astype(bool), "status"]) == {"reported"}
    # validator rejects promoting any non-reported provenance row to candidate
    for gid in ("I1", "B1", "P1", "E1"):
        bad = long.copy()
        idx = bad.index[bad["geo_id"] == gid][0]
        bad.loc[idx, "report_candidate"] = True
        errs = mod.validate_contract(bad)
        assert any("non-reported status" in e for e in errs), (gid, errs)

def test_china_mask_zero_string_and_numeric_equivalents():
    """China contract mask logic must treat string '0' and numeric 0 (and '0.0'/0.0) identically:
    such rows are never report_candidate, while non-zero/absent masks do not block."""
    mod = _load("china_internal_contract")
    for z in ("0", " 0 ", 0, 0.0, "0.0", "false", "False", "no"):
        assert mod._mask_zero(z) is True, repr(z)
    for nz in ("1", 1, 1.0, "1.0", None, pd.NA, float("nan"), ""):
        assert mod._mask_zero(nz) is False, repr(nz)
    assert mod.is_report_candidate("reported", 100.0, "1", "1") is True
    assert mod.is_report_candidate("reported", 100.0, None, None) is True
    for zero_mask in ("0", 0, 0.0, "0.0"):
        assert mod.is_report_candidate("reported", 100.0, zero_mask, "1") is False, repr(zero_mask)
        assert mod.is_report_candidate("reported", 100.0, "1", zero_mask) is False, repr(zero_mask)
    for st in ("interpolated", "parent_backcast", "predicted_growth", "estimated",
               "unknown", "no_data"):
        assert mod.is_report_candidate(st, 100.0, "1", "1") is False, st

    cols = ["year", "unit_code", "unit_name", "parent_code", "level_code", "region_group",
            "gdp_nominal", "gva_primary", "gva_secondary", "gva_tertiary", "deflator_2020",
            "quality_flag", "source_tag"]
    rows = [
        [2020, "S1", "StrZeroTotal", "0", 1, "mainland", 100.0, 10.0, 30.0, 60.0, 100.0, "raw", "s"],
        [2020, "N1", "NumZeroTotal", "0", 1, "mainland", 100.0, 10.0, 30.0, 60.0, 100.0, "raw", "s"],
        [2020, "S2", "StrZeroSector", "0", 1, "mainland", 100.0, 10.0, 30.0, 60.0, 100.0, "raw", "s"],
        [2020, "N2", "NumZeroSector", "0", 1, "mainland", 100.0, 10.0, 30.0, 60.0, 100.0, "raw", "s"],
        [2020, "OK", "Valid", "0", 1, "mainland", 100.0, 10.0, 30.0, 60.0, 100.0, "raw", "s"],
    ]
    masks = pd.DataFrame([
        {"year": 2020, "unit_code": "S1", "valid_total": "0", "valid_sector": "1", "sector_mask": "111"},
        {"year": 2020, "unit_code": "N1", "valid_total": 0, "valid_sector": "1", "sector_mask": "111"},
        {"year": 2020, "unit_code": "S2", "valid_total": "1", "valid_sector": "0", "sector_mask": "111"},
        {"year": 2020, "unit_code": "N2", "valid_total": 1, "valid_sector": 0, "sector_mask": "111"},
        {"year": 2020, "unit_code": "OK", "valid_total": "1", "valid_sector": 1, "sector_mask": "111"},
    ])
    enr = mod.attach_masks(mod.standardize_positions(pd.DataFrame(rows, columns=cols)), masks)
    long = mod.build_long(enr)
    assert mod.validate_contract(long) == []
    for gid in ("S1", "N1", "S2", "N2"):
        sub = long[long["geo_id"] == gid]
        assert len(sub) > 0 and not bool(sub["report_candidate"].any()), gid
    assert bool(long.loc[long["geo_id"] == "OK", "report_candidate"].all())
    bad = long.copy()
    idx = bad.index[bad["geo_id"] == "S1"][0]
    bad.loc[idx, "report_candidate"] = True
    assert any("native_valid_total == 0" in e for e in mod.validate_contract(bad))
