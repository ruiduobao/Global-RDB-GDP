# -*- coding: utf-8 -*-
"""Smoke, import and hygiene tests for pipeline/additional_sources.

Run with:  python -I tests/additional_sources/test_smoke.py
- sets sys.dont_write_bytecode before importing project modules;
- compiles every module to a temp cfile and imports it;
- builds synthetic minimal licensed-input replacements in isolated temp roots
  (never touches repository inputs, never reads real third-party data, no network);
- runs each module's CLI entry point via --root into the temp root and asserts
  outputs and core algorithm invariants;
- scans pipeline sources for personal paths / tokens / internal identifiers.
Exit code 0 iff all checks pass. Prints nothing sensitive.
"""
from __future__ import annotations

import importlib.util
import json
import os
import py_compile
import re
import shutil
import sys
import tempfile
import traceback
from pathlib import Path

sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
PIPE = REPO / "pipeline" / "additional_sources"
if str(PIPE) not in sys.path:
    sys.path.insert(0, str(PIPE))

RESULTS = []
MODULE_NAMES = ["common", "unsd_imf_clean", "oecd_regional_clean", "gennaioli2014_clean",
                "ardeco_clean", "cepalstat_latam_clean", "asia_kidb_geda_clean",
                "china_internal_contract"]

try:
    import pytest
except Exception:  # standalone mode without pytest
    pytest = None


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    if not cond:
        print("FAIL %s: %s" % (name, detail))


def _assert_section(start, name):
    bad = [r for r in RESULTS[start:] if not r[1]]
    assert not bad, "%s failed: %s" % (name, "; ".join("%s:%s" % (b[0], b[2]) for b in bad[:3]))


def _build_mods():
    mods = {}
    for n in MODULE_NAMES:
        mods[n] = load_module(n)
    return mods


if pytest is not None:
    @pytest.fixture(scope="session")
    def mods():
        return _build_mods()

    @pytest.fixture
    def tmp(tmp_path):
        return str(tmp_path)


def load_module(name):
    spec = importlib.util.spec_from_file_location("a05_" + name, PIPE / (name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_compile_import(tmp):
    names = ["common", "unsd_imf_clean", "oecd_regional_clean", "gennaioli2014_clean",
             "ardeco_clean", "cepalstat_latam_clean", "asia_kidb_geda_clean",
             "china_internal_contract"]
    start = len(RESULTS)
    mods = {}
    for n in names:
        cfile = Path(tmp) / (n + ".pyc")
        try:
            py_compile.compile(str(PIPE / (n + ".py")), cfile=str(cfile), doraise=True)
        except Exception as exc:
            check("compile:" + n, False, repr(exc))
            return {}
        try:
            mod = load_module(n)
            check("import:" + n, mod is not None, "")
            mods[n] = mod
        except Exception as exc:
            check("import:" + n, False, repr(exc))
    _assert_section(start, "test_compile_import")
    return None


def test_hygiene():
    start = len(RESULTS)
    bad_patterns = [
        (r"[A-Za-z]:[\\/]", "drive-letter absolute path"),
        (r"(?i)(?:^|[\\/])(?:users|home|documents and settings)[\\/]", "user/home directory path"),
        (r"(?i)^\\\\[A-Za-z0-9._-]+\\\\", "UNC network path"),
        (r"(?i)file://", "file URL"),
        (r"(?i)https?://", "URL present"),
        (r"(?i)(?:^|[\\/])\.\.(?:[\\/]|\.\.)", "parent-directory traversal path"),
        (r"(?i)\b(?:api[_-]?key|access[_-]?token|secret[_-]?key|password)\b", "credential-like token"),
    ]
    hits = []
    for f in sorted(PIPE.glob("*.py")):
        text = f.read_text(encoding="utf-8", errors="ignore")
        for pat, label in bad_patterns:
            for m in re.finditer(pat, text, flags=re.I):
                hits.append("%s:%s:%s" % (f.name, label, m.group(0)[:40]))
    check("hygiene_no_paths_tokens", len(hits) == 0, "; ".join(hits[:5]))
    _assert_section(start, "test_hygiene")


def test_unsd_imf(mods, tmp):
    start = len(RESULTS)
    mod = mods["unsd_imf_clean"]
    root = Path(tmp) / "unsd_imf"
    nat = root / "inputs" / "national"
    (nat / "REF_UNSD_M49").mkdir(parents=True)
    (nat / "REF_UNSD_M49" / "m49.csv").write_text(
        "M49 Code,ISO-alpha3 Code,ISO-alpha2 Code,Country or Area\n"
        "004,AFG,AF,Afghanistan\n840,USA,US,United States of America\n"
        "156,CHN,CN,China\n834,TZA,TZ,United Republic of Tanzania\n", encoding="utf-8")
    items = {
        "Gross Domestic Product (GDP)": 1000.0,
        "Total Value Added": 900.0,
        "Agriculture, hunting, forestry, fishing (ISIC A-B)": 100.0,
        "Mining, Manufacturing, Utilities (ISIC C-E)": 300.0,
        "Manufacturing (ISIC D)": 150.0,
        "Construction (ISIC F)": 100.0,
        "Wholesale, retail trade, restaurants and hotels (ISIC G-H)": 200.0,
        "Transport, storage and communication (ISIC I)": 100.0,
        "Other Activities (ISIC J-P)": 200.0,
    }
    for tab in ("UNSD_AMA_UN2", "UNSD_AMA_UN6"):
        d = nat / tab
        d.mkdir(parents=True)
        with __import__("pandas").ExcelWriter(d / "data.xlsx", engine="openpyxl") as xw:
            rows = []
            for cid, cname in [("840", "United States"), ("835", "Tanzania Mainland"), ("836", "Zanzibar")]:
                for item, val in items.items():
                    rows.append({"CountryID": int(cid), "Country": cname, "IndicatorName": item,
                                 "2020": val, "2021": val * 1.05})
            __import__("pandas").DataFrame(rows).to_excel(
                xw, index=False, sheet_name="data", startrow=2)
            fn = __import__("pandas").DataFrame(
                [{"CountryID": 840, "Item": "Gross Domestic Product (GDP)", "Footnote": "2020 Preliminary",
                  "2020": "x", "2021": ""}])
            fn.to_excel(xw, index=False, sheet_name="footnotes", startrow=0)
    imf = nat / "IMF_WEO"
    imf.mkdir(parents=True)
    (imf / "countries.json").write_text(json.dumps({"countries": {
        "USA": {"label": "United States"}, "WBG": {"label": "West Bank and Gaza"},
        "KOS": {"label": "Kosovo"}, "TZA": {"label": "Tanzania"}}}), encoding="utf-8")
    for ind in ("NGDPD", "NGDPDPC", "PPPGDP", "PPPPC"):
        base = 20000.0 if ind in ("NGDPD", "PPPGDP") else 50000.0
        vals = {"USA": {"2020": base, "2024": base * 1.2, "2025": base * 1.25, "2026": base * 1.3},
                "WBG": {"2020": 10.0}, "KOS": {"2020": 5.0}, "TZA": {"2020": 60.0}}
        (imf / (ind + ".json")).write_text(json.dumps({"values": {ind: vals}}), encoding="utf-8")
    rc = mod.main(["--root", str(root)])
    p = __import__("pandas").read_parquet(root / "clean" / "unsd_ama.parquet")
    i = __import__("pandas").read_parquet(root / "clean" / "imf_weo.parquet")
    check("unsd_imf:exit0", rc == 0)
    check("unsd:derived_I_S", ((p.measure == "GVA") & (p.sector.isin(["I", "S"])) & (p.status == "derived")).sum() >= 4)
    parts = p[p.geo_id.isin(["835", "836"])]
    check("unsd:835_836_isolated", len(parts) > 0 and (parts.is_whole_country == "0").all()
          and (parts.level == -1).all())
    check("unsd:footnote_year_aware", int(p[p.source_note.str.contains("Preliminary")].year.iloc[0]) == 2020
          and p[p.source_note.str.contains("Preliminary")].footnote_flag.astype(str).eq("1").all())
    st = i[i.measure == "GDP"].groupby("year")["status"].first()
    check("imf:status_by_year", st.get(2024) == "compiled" and st.get(2025) == "inferred_estimate"
          and st.get(2026) == "inferred_projection")
    check("imf:WBG_to_PSE", (i[(i.geo_id == "WBG")].iso3 == "PSE").all())
    check("imf:KOS_blank_iso3", (i[(i.geo_id == "KOS")].iso3 == "").all())
    check("unsd:output_parquet", (root / "clean" / "imf_weo.parquet").exists())
    _assert_section(start, "test_unsd_imf")


def test_oecd(mods, tmp):
    start = len(RESULTS)
    mod = mods["oecd_regional_clean"]
    pd = __import__("pandas")
    root = Path(tmp) / "oecd"
    inp = root / "inputs" / "oecd"
    for d in ("gdp_v24", "gva_v24", "meta_codelist_regional", "meta_codelist_activity"):
        (inp / d).mkdir(parents=True)
    codelist_reg = {"data": {"codelists": [{"codes": [
        {"id": "AUS", "name": "Australia", "parent": "WXOECD",
         "annotations": [{"type": "COMPLEMENT", "title": "CTRY"}]},
        {"id": "AUS_R1", "name": "Region One", "parent": "AUS",
         "annotations": [{"type": "COMPLEMENT", "title": "L2"}]},
    ]}]}}
    (inp / "meta_codelist_regional" / "codelist.json").write_text(json.dumps(codelist_reg), encoding="utf-8")
    acts = ["_T", "A", "BTE", "C", "F", "GTI", "J", "K", "L", "M_N", "OTQ", "RTU"]
    codelist_act = {"data": {"codelists": [{"codes": [{"id": a, "name": a} for a in acts]}]}}
    (inp / "meta_codelist_activity" / "codelist.json").write_text(json.dumps(codelist_act), encoding="utf-8")
    cols = ["FREQ", "TERRITORIAL_LEVEL", "REF_AREA", "TERRITORIAL_TYPE", "MEASURE",
            "ACTIVITY", "PRICES", "UNIT_MEASURE", "TIME_PERIOD", "OBS_VALUE",
            "COUNTRY", "OBS_STATUS", "REF_YEAR_PRICE", "UNIT_MULT", "CURRENCY"]

    def row(area, level, measure, activity, prices, value, ref=None, mult=6, country="AUS"):
        return ["A", level, area, "_Z", measure, activity, prices, "USD_PPP", 2020, value,
                country, "A", ref if ref is not None else 2020, mult, "USD"]
    gdp_rows = [row("AUS", "CTRY", "GDP", "_T", "V", 100.0),
                row("AUS", "CTRY", "GDP", "_T", "Q", 95.0, ref=2020),
                row("AUS_R1", "L2", "GDP", "_T", "V", 60.0),
                row("EUR", "CTRY", "GDP", "_T", "V", 999.0, country="EU27")]
    gva_vals = {"A": 10.0, "_T": 75.0, "BTE": 20.0, "C": 15.0, "F": 5.0, "GTI": 10.0,
                "J": 5.0, "K": 5.0, "L": 5.0, "M_N": 5.0, "OTQ": 5.0, "RTU": 5.0}
    gva_rows = [row("AUS", "CTRY", "GVA", a, "V", v) for a, v in gva_vals.items()]
    gva_rows += [row("AUS_R1", "L2", "GVA", a, "V", v * 0.6) for a, v in gva_vals.items()]
    pd.DataFrame(gdp_rows, columns=cols).to_csv(inp / "gdp_v24" / "data.csv", index=False)
    pd.DataFrame(gva_rows, columns=cols).to_csv(inp / "gva_v24" / "data.csv", index=False)
    meta = pd.DataFrame([{"Dataflow": "Gross domestic product - Regions", "ISO": "AUS",
                          "Country": "Australia", "Source": "ABS"}])
    with pd.ExcelWriter(inp / "oecd_regional_metadata.xlsx", engine="openpyxl") as xw:
        meta.to_excel(xw, sheet_name="regional_data_source", index=False)
    summary = mod.build_all(root)
    out = pd.read_parquet(root / "clean" / "oecd_regional_gdp_gva_1992_2025.parquet")
    der = out[out.is_derived.astype(bool)]
    check("oecd:derived_I_S", set(der.sector.unique()) == {"I", "S"} and len(der) == 4,
          str(summary.get("derived_groups")))
    check("oecd:derived_values", float(der[(der.sector == "I") & (der.geo_id == "AUS")].value.iloc[0]) == 25.0
          and float(der[(der.sector == "S") & (der.geo_id == "AUS")].value.iloc[0]) == 40.0)
    const_der = out[(out.price == "constant_2020") & (out.is_derived.astype(bool))]
    check("oecd:no_constant_derivation", len(const_der) == 0)
    check("oecd:EU_aggregate_dropped", "EUR" not in set(out.geo_id.astype(str)))
    check("oecd:levels", int(out[out.geo_id == "AUS"].level.iloc[0]) == 0
          and int(out[out.geo_id == "AUS_R1"].level.iloc[0]) == -1)
    _assert_section(start, "test_oecd")


def test_gennaioli(mods, tmp):
    start = len(RESULTS)
    mod = mods["gennaioli2014_clean"]
    pd = __import__("pandas")
    root = Path(tmp) / "gennaioli"
    inp = root / "inputs" / "github" / "gennaioli2014"
    inp.mkdir(parents=True)
    with pd.ExcelWriter(inp / "gennaioli2014.xlsx", engine="openpyxl") as xw:
        pd.DataFrame([
            {"Country": "USA", "Code": "USA", "Region": "R1", "year": 2000,
             "GDP pc Region": 50000.0, "GDP pc Country": 40000.0},
            {"Country": "USA", "Code": "USA", "Region": "R1", "year": 2001,
             "GDP pc Region": 51000.0, "GDP pc Country": 41000.0},
            {"Country": "DEU", "Code": "BRD", "Region": "R2", "year": 2000,
             "GDP pc Region": 48000.0, "GDP pc Country": 38000.0},
            {"Country": "DEU", "Code": "BRD", "Region": "R2", "year": 1980,
             "GDP pc Region": 1.0, "GDP pc Country": 1.0},
        ]).to_excel(xw, sheet_name="Data Regional Level", index=False)
        pd.DataFrame([
            {"Code": "USA", "Region": "R1", "year": 2000, "Regional GDPpc": 40000.0},
            {"Code": "USA", "Region": "R1", "year": 2001, "Regional GDPpc": 41000.0},
            {"Code": "BRD", "Region": "R2", "year": 2000, "Regional GDPpc": 38000.0},
        ]).to_excel(xw, sheet_name="Data Table 9", index=False)
        pd.DataFrame([
            {"Code": "USA", "year": 2000, "GDP pc Country": 50000.0},
            {"Code": "USA", "year": 2001, "GDP pc Country": 51000.0},
        ]).to_excel(xw, sheet_name="Data Country Level", index=False)
    rc = mod.main(["--root", str(root), "--expected-rows", "3"])
    out = pd.read_parquet(root / "clean" / "gennaioli2014.parquet")
    check("gennaioli:exit0_rows", rc == 0 and len(out) == 3)
    check("gennaioli:price_label", (out.price == "PPP_base_unspecified").all())
    check("gennaioli:BRD_to_DEU", set(out[out.geo_id.str.startswith("BRD")].iso3) == {"DEU"})
    check("gennaioli:header_swap_qa", (out.qa_repair_flag == "source_header_swap_corrected").all()
          and (out.qa_table9_endpoint_ok == 1).all())
    check("gennaioli:year_window", out.year.between(1992, 2010).all())
    _assert_section(start, "test_gennaioli")


def test_ardeco(mods, tmp):
    start = len(RESULTS)
    mod = mods["ardeco_clean"]
    pd = __import__("pandas")
    root = Path(tmp) / "ardeco"
    inp = root / "inputs" / "ardeco"
    raw = inp / "raw"
    raw.mkdir(parents=True)

    def write_csv(name, rows):
        pd.DataFrame(rows).to_csv(raw / name, index=False)

    write_csv("gdp_de.csv", [{"TERRITORY_ID": "DE", "YEAR": 2020, "LEVEL_ID": 0,
                              "NAME_HTML": "Germany", "VALUE": 100.0, "SECTOR": "TOTAL"}])
    write_csv("gva_tot_de.csv", [{"TERRITORY_ID": "DE", "YEAR": 2020, "LEVEL_ID": 0,
                                  "NAME_HTML": "Germany", "VALUE": 75.0, "SECTOR": "TOTAL"}])
    write_csv("tot_eu.csv", [{"TERRITORY_ID": "EU27_2020", "YEAR": 2020, "LEVEL_ID": 9,
                              "NAME_HTML": "EU27", "VALUE": 400.0, "SECTOR": "TOTAL"}])
    write_csv("xr_de.csv", [{"TERRITORY_ID": "DEZ", "YEAR": 2020, "LEVEL_ID": 1,
                             "NAME_HTML": "Extra-Regio DE", "VALUE": 5.0, "SECTOR": "TOTAL"}])
    sectors = {"A": 10.0, "B-E": 20.0, "C": 15.0, "B_D_E": 5.0, "F": 5.0, "G-I": 10.0,
               "J": 5.0, "K": 5.0, "L": 5.0, "M_N": 5.0, "O-Q": 5.0, "R-U": 5.0}
    man = [{"file": "gdp_de.csv", "variable": "SUVGD", "unit": "MIO_EUR", "nuts_version": 2024, "sector": "TOTAL"},
           {"file": "gva_tot_de.csv", "variable": "SUVGE", "unit": "MIO_EUR", "nuts_version": 2024, "sector": "TOTAL"},
           {"file": "tot_eu.csv", "variable": "SUVGE", "unit": "MIO_EUR", "nuts_version": 2024, "sector": "TOTAL"},
           {"file": "xr_de.csv", "variable": "SUVGE", "unit": "MIO_EUR", "nuts_version": 2024, "sector": "TOTAL"}]
    for sec, v in sectors.items():
        fn = "sec_%s.csv" % sec.replace("-", "m").replace("_", "u")
        write_csv(fn, [{"TERRITORY_ID": "DE", "YEAR": 2020, "LEVEL_ID": 0, "NAME_HTML": "Germany",
                        "VALUE": v, "SECTOR": sec}])
        man.append({"file": fn, "variable": "SUVGZ", "unit": "MIO_EUR", "nuts_version": 2024,
                    "sector": sec})
    pd.DataFrame(man).to_csv(inp / "manifest.csv", index=False)
    summary = mod.build_all(root)
    total = pd.read_parquet(root / "clean" / "ardeco_gdp_gva_total_nuts.parquet")
    sector = pd.read_parquet(root / "clean" / "ardeco_gva_sector_nuts.parquet")
    aux = pd.read_parquet(root / "auxiliary" / "ardeco_gdp_gva_aggregates_extra_regio.parquet")
    der = sector[sector.is_derived.astype(bool)]
    check("ardeco:derived_I_S", len(der) == 2 and set(der.sector.unique()) == {"I", "S"},
          json.dumps(summary.get("row_counts")))
    check("ardeco:derived_values", float(der[der.sector == "I"].value.iloc[0]) == 25.0
          and float(der[der.sector == "S"].value.iloc[0]) == 40.0)
    check("ardeco:level_rule", int(total[total.geo_id == "DE"].level.iloc[0]) == 0
          and bool(total[total.geo_id == "EU27_2020"].empty))
    check("ardeco:aux_isolated", set(aux.geo_id.unique()) == {"EU27_2020", "DEZ"}
          and (aux.level == -1).all())
    gdp_row = total[(total.geo_id == "DE") & (total.source_variable == "SUVGD")].iloc[0]
    check("ardeco:status_block", str(gdp_row["status"]) == "ardeco_compiled_official_estimate_mixed")
    _assert_section(start, "test_ardeco")


def test_cepalstat(mods, tmp):
    start = len(RESULTS)
    mod = mods["cepalstat_latam_clean"]
    pd = __import__("pandas")
    root = Path(tmp) / "latam"
    inp = root / "inputs" / "latam"
    inp.mkdir(parents=True)
    config = {"country_tokens": {"CHL": "CHL"}, "country_names": {"CHL": "Chile"},
              "local_currency": {"CHL": "CLP"}, "root_geo_id": 84443,
              "conflict_pairs": [[101, 102]], "conflict_year": 2018,
              "native_level": {"CHL": "region"}, "excluded_indicators": {}}
    (inp / "config.json").write_text(json.dumps(config), encoding="utf-8")
    (inp / "catalog.json").write_text(json.dumps({"indicators": [
        {"indicator_id": 101, "country_token": "CHL"},
        {"indicator_id": 102, "country_token": "CHL"}]}), encoding="utf-8")

    def payload(title, unit, acts, geos, years, data, footnotes, notes_ids="", value_scale=1.0):
        dims = [
            {"name": "Subnational administrative division", "id": "geo",
             "members": [{"id": g, "name": n, "parent": p} for g, n, p in geos]},
            {"name": "Years__ESTANDAR", "id": "year",
             "members": [{"id": y, "name": str(y)} for y in years]},
            {"name": "Economic activity", "id": "act",
             "members": [{"id": a, "name": n} for a, n in acts]},
        ]
        rows = []
        for (g, y, a, v) in data:
            rows.append({"dim_geo": g, "dim_year": y, "dim_act": a, "value": v,
                         "notes_ids": notes_ids})
        return {"body": {"metadata": {"indicator_name": title, "unit": unit, "note": "", "calculation_methodology": ""},
                         "dimensions": dims, "data": rows, "footnotes": footnotes},
                "footer": {"records": len(rows)}}
    geos = [(90000, "Chile", 84443), (90001, "Region A", 90000)]
    acts = [(1, "[B1GQ] Gross domestic product"), (2, "[B1g] Value added, gross"),
            (3, "[A] Agriculture"), (4, "[B] Mining"), (5, "[D21] Taxes on products")]
    p101 = payload("Gross domestic product, current prices (US dollars)", "Millions of dollars", acts, geos,
                   [2020, 2018, 1991],
                   [(90000, 2020, 1, 1000.0), (90001, 2020, 1, 500.0), (90001, 2020, 3, 100.0),
                    (90001, 2020, 4, 200.0), (90001, 2020, 5, 20.0), (90001, 2020, 2, 800.0),
                    (90000, 2018, 1, 1000.0), (90001, 2018, 1, 500.0), (90001, 1991, 1, 1.0)],
                   [{"id": 1, "description": "2020 Preliminary estimate"}], notes_ids="1")
    p102 = payload("Gross domestic product, current prices (US dollars)", "Millions of dollars", acts, geos,
                   [2018], [(90000, 2018, 1, 1000.0), (90001, 2018, 1, 499.0)], [])
    for iid, p in [(101, p101), (102, p102)]:
        d = inp / ("cepalstat_ind_%d" % iid)
        d.mkdir(parents=True)
        (d / ("indicator_%d.json" % iid)).write_text(json.dumps(p), encoding="utf-8")
    summary = mod.build_all(root)
    main = pd.read_parquet(root / "clean" / "cepalstat_latam_subnational_gdp_1992_latest.parquet")
    aux = pd.read_parquet(root / "auxiliary" / "cepalstat_taxes_fisim.parquet")
    frozen = pd.read_parquet(root / "auxiliary" / "cepalstat_qa_frozen_conflicts.parquet")
    check("cepalstat:n_counts", summary["clean_rows"] > 0 and summary["frozen_rows"] == 1
          and summary["auxiliary_rows"] == 1, json.dumps(summary))
    check("cepalstat:sector_classification",
          "ISIC_A" in set(main.sector.astype(str)) and "B1GQ" not in set(main.sector.astype(str))
          and ((main.sector_code_raw == "B1g") & (main.measure == "GVA")).any()
          and ((main.sector_code_raw == "B1GQ") & (main.measure == "GDP")).any())
    check("cepalstat:year_filter", int(main.year.min()) >= 1992 and 1991 not in set(main.year.astype(int)))
    check("cepalstat:note_estimate_flag", bool(main.loc[(main.year == 2020) & (main.indicator_id == 101), "flag_estimate"].iloc[0]))
    check("cepalstat:frozen_conflict", len(frozen) == 1 and "value_mismatch_vs_102" in str(frozen.freeze_reason.iloc[0])
          and bool(main[(main.geo_id == "90001") & (main.indicator_id == 101) & (main.year == 2018)].empty))
    check("cepalstat:hierarchy", main.loc[main.geo_id == "90001", "level"].iloc[0] == 1
          and main.loc[main.geo_id == "90001", "parent_id"].iloc[0] == "90000")
    check("cepalstat:aux_rows", len(aux) == 1 and aux.measure.iloc[0] == "TAXES_ON_PRODUCTS")
    _assert_section(start, "test_cepalstat")


def test_asia(mods, tmp):
    start = len(RESULTS)
    mod = mods["asia_kidb_geda_clean"]
    pd = __import__("pandas")
    root = Path(tmp) / "asia"
    inp = root / "inputs" / "asia"
    (inp / "geda_test").mkdir(parents=True)
    (inp / "kidb_test").mkdir(parents=True)
    (inp / "kidb_codelist_economy").mkdir(parents=True)
    pd.DataFrame([
        {"Country": "Thailand", "Region": "Bangkok", "GDP": 100.0, "Population": 10.0, "Area": 2.0, "Percapita GDP": 10.0},
        {"Country": "Thailand", "Region": "Chiang Mai", "GDP": 20.0, "Population": 2.0, "Area": 1.0, "Percapita GDP": 10.0},
        {"Country": "Thailand", "Region": "Footnote", "GDP": "NA", "Population": "", "Area": "", "Percapita GDP": ""},
    ]).to_csv(inp / "geda_test" / "thai.csv", index=False)
    kidb_cols = ["ECONOMY_CODE", "TIME_PERIOD", "OBS_VALUE", "UNIT", "UNIT_MULT", "OBS_STATUS",
                 "FOOTNOTE", "DATA_SOURCE", "METHODOLOGY", "REF_YEAR", "BASE_YEAR"]
    pd.DataFrame([
        ["THA", "2020", "100.0", "LCU", "6", "A", "", "National statistics office", "", "2020", ""],
        ["THA_10", "2020", "25.0", "LCU", "6", "P", "", "National statistics office", "", "2020", ""],
        ["MAL", "2020", "50.0", "LCU", "6", "A", "", "Asian Development Bank", "", "2020", ""],
        ["MAL_170", "2020", "1.0", "LCU", "6", "A", "", "Asian Development Bank", "", "2020", ""],
        ["THA", "1990", "1.0", "LCU", "6", "A", "", "NSO", "", "1990", ""],
    ], columns=kidb_cols).to_csv(inp / "kidb_test" / "NGDP_XDC.csv", index=False)
    eco = {"data": {"codelists": [{"codes": [
        {"id": "THA", "name": "Thailand"}, {"id": "THA_10", "name": "Bangkok"},
        {"id": "MAL", "name": "Malaysia"}, {"id": "MAL_170", "name": "Supra"}]}]}}
    (inp / "kidb_codelist_economy" / "CL_ECONOMY_CODES.json").write_text(json.dumps(eco), encoding="utf-8")
    manifest = {"files": [
        {"source": "geda", "directory": "geda_test", "filename": "thai.csv",
         "iso3": "THA", "country_or_area": "Thailand"},
        {"source": "kidb", "directory": "kidb_test", "filename": "NGDP_XDC.csv",
         "iso3": "THA", "country_or_area": "Thailand"},
    ]}
    (inp / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    summary = mod.build_all(root)
    geda = pd.read_parquet(root / "clean" / "geda_regional_gdp_2005.parquet")
    kidb = pd.read_parquet(root / "clean" / "kidb_national_subnational_2000_2025.parquet")
    check("asia:geda_rows", len(geda) == 2 and (geda.level == 1).all()
          and (geda.redistribution == "prohibited").all() and summary["geda"]["exclusions"] == 1)
    check("asia:geda_geo", str(geda.geo_id.iloc[0]) == "Thailand/Bangkok" and int(geda.year.iloc[0]) == 2005)
    check("asia:kidb_scaling", abs(float(kidb[kidb.geo_id == "THA"].value.iloc[0]) - 1e8) < 1e-6)
    check("asia:kidb_status", kidb[kidb.geo_id == "THA_10"].status.iloc[0] == "provisional"
          and kidb[kidb.geo_id == "MAL"].status.iloc[0] == "estimate_adb")
    check("asia:kidb_special_sub", int(kidb[kidb.geo_id == "MAL_170"].level.iloc[0]) == -1
          and kidb[kidb.geo_id == "MAL_170"].geo_type.iloc[0] == "special_aggregate")
    check("asia:kidb_year_filter", (kidb.geo_id == "THA").sum() == 1)
    _assert_section(start, "test_asia")


def test_china(mods, tmp):
    start = len(RESULTS)
    mod = mods["china_internal_contract"]
    rc = mod.demo()
    check("china:demo", rc == 0)
    # contract-level checks with two-parent hierarchy
    pd = __import__("pandas")
    syn = pd.DataFrame({
        "year": [2020, 2020], "unit_code": ["01", "0101"], "unit_name": ["P", "C"],
        "parent_code": ["0", "01"], "level_code": [1, 2], "region_group": ["mainland", "mainland"],
        "gdp_nominal": [100.0, 40.0], "gva_primary": [10.0, 4.0], "gva_secondary": [30.0, 12.0],
        "gva_tertiary": [60.0, 24.0], "deflator_2020": [100.0, 200.0],
        "quality_flag": ["raw", "predicted_growth"], "source_tag": ["s", "s"]})
    enr = mod.standardize_positions(syn)
    long = mod.build_long(mod.attach_masks(enr, None))
    errs = mod.validate_contract(long)
    check("china:contract_valid", len(errs) == 0, str(errs))
    check("china:deflator_derivation",
          abs(float(long[(long.geo_id == "0101") & (long.sector == "TOTAL") &
                         (long.price == "constant_2020") & (long.measure == "GDP")].value.iloc[0]) - 20.0) < 1e-9)
    check("china:sector_deviation_flag",
          bool(enr.loc[enr.unit_code == "01", "sector_triplet_complete"].iloc[0]) is True)
    _assert_section(start, "test_china")


def main():
    """Standalone runner (same checks as pytest collection)."""
    tmp = tempfile.mkdtemp(prefix="a05_additional_sources_test_")
    try:
        test_compile_import(tmp)
        test_hygiene()
        try:
            mods = _build_mods()
        except Exception:
            mods = {}
            traceback.print_exc()
        for fn in (test_unsd_imf, test_oecd, test_gennaioli, test_ardeco,
                   test_cepalstat, test_asia, test_china):
            try:
                fn(mods, tmp)
            except Exception as exc:
                check("exception:" + fn.__name__, False, "%s: %s" % (type(exc).__name__, exc))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    npass = sum(1 for _, ok, _ in RESULTS if ok)
    print("SMOKE TESTS: %d/%d PASS" % (npass, len(RESULTS)))
    if npass != len(RESULTS):
        for name, ok, detail in RESULTS:
            if not ok:
                print(" - FAIL %s: %s" % (name, detail))
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
