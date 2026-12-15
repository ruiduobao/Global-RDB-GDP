#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build the municipal candidate table from official IBGE and DANE workbooks.

This module ports the project's own cleaning rules only. It contains no raw
data, no downloaded code and no fixed machine-specific paths. Official workbook
inputs are supplied explicitly or resolved relative to --root.

Sources (public landing pages; verify exact file versions and terms before use):
  * IBGE PIB dos Municipios 2002-2009 and 2010-2023 workbooks (Brazil).
  * DANE Valor Agregado por Municipio 2011-2024p workbook (Colombia).
  * DANE DIVIPOLA municipality code dictionary JSON (for DANE type classification).

Licensing: both official statistics sources are marked
`official_public_terms_unverified` / `do_not_redistribute_until_verified`.
Inclusion here is not a redistribution licence; review provider terms separately.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import openpyxl
import pyarrow as pa
import pyarrow.parquet as pq

try:
    from .output_safety import ensure_safe_outputs
except ImportError:  # direct script execution, including python -I
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from output_safety import ensure_safe_outputs

CANDIDATE_OUTPUT_FILES = [
    "local_latam_level2_candidate.csv",
    "local_latam_level2_candidate.parquet",
    "local_latam_level2_candidate_extended.csv.gz",
    "colombia_isolation_review.csv",
    "colombia_isolation_review.parquet",
    "colombia_admin_isolation_manifest.csv",
    "candidate_metadata.json",
    "build_stats.json",
]

DEFAULT_IBGE_2002 = "raw/municipal/ibge_2002_2009.xlsx"
DEFAULT_IBGE_2010 = "raw/municipal/ibge_2010_2023.xlsx"
DEFAULT_DANE = "raw/municipal/dane_vam_2011_2024p.xlsx"
DEFAULT_DIVIPOLA = "evidence/municipal/dane_divipola_municipios.json"
DEFAULT_OUTPUT_DIR = "outputs/municipal_candidate"

BASE_COLS = [
    "source", "geo_id", "geo_name", "iso3", "level", "parent_id", "year",
    "sector", "measure", "price", "unit", "value", "status",
]
EXTRA_COLS = [
    "parent_name", "native_level", "source_dataset", "source_table",
    "source_geo_code_raw", "sector_name_raw", "sector_maps_to_isic", "unit_raw",
    "methodology_base", "license_status", "redistribution", "status_detail",
    "flag_preliminary", "flag_estimated", "flag_subject_to_revision",
    "flag_series_break", "flag_gva_not_published", "flag_special_geo",
    "qa_divipola_type", "isolation_reason", "flag_source_zero_pending",
    "qa_source_row",
]
COLS = BASE_COLS + EXTRA_COLS
CSV_COLS = BASE_COLS + [
    "parent_name", "native_level", "source_table", "sector_maps_to_isic", "unit_raw",
    "methodology_base", "license_status", "redistribution", "status_detail",
    "flag_preliminary", "flag_estimated", "flag_subject_to_revision",
    "flag_series_break", "flag_gva_not_published", "flag_special_geo",
    "qa_divipola_type", "isolation_reason", "flag_source_zero_pending", "qa_source_row",
]

LICENSE_STATUS = "official_public_terms_unverified"
REDISTRIBUTION = "do_not_redistribute_until_verified"

IBGE_URL = "https://www.ibge.gov.br/estatisticas/economicas/contas-nacionais/9088-produto-interno-bruto-dos-municipios.html"
DANE_URL = "https://www.dane.gov.co/index.php/estadisticas-por-tema/cuentas-nacionales/cuentas-nacionales-departamentales"

IBGE_COL_RAW = {
    "GVA_AGRI": "Valor adicionado bruto da Agropecuária, a preços correntes (R$ 1.000)",
    "GVA_INDUSTRY": "Valor adicionado bruto da Indústria, a preços correntes (R$ 1.000)",
    "GVA_SERVICES_EX_PUBLIC_ADMIN": "Valor adicionado bruto dos Serviços, a preços correntes - exceto Administração, defesa, educação e saúde públicas e seguridade social (R$ 1.000)",
    "GVA_PUBLIC_ADMIN": "Valor adicionado bruto da Administração, defesa, educação e saúde públicas e seguridade social, a preços correntes (R$ 1.000)",
    "GVA_TOTAL": "Valor adicionado bruto total, a preços correntes (R$ 1.000)",
    "NET_TAXES_ON_PRODUCTS": "Impostos, líquidos de subsídios, sobre produtos, a preços correntes (R$ 1.000)",
    "GDP": "Produto Interno Bruto, a preços correntes (R$ 1.000)",
    "GDP_PC": "Produto Interno Bruto per capita, a preços correntes (R$ 1,00)",
}

DANE_SECTOR_RAW = {
    "TOTAL": "Valor agregado",
    "DANE_PRIMARY": "Actividades primarias",
    "DANE_SECONDARY": "Actividades secundarias",
    "DANE_TERTIARY": "Actividades terciarias",
}
DANE_SECTOR_MAP = {
    "TOTAL": "total_aggregate",
    "DANE_PRIMARY": "not_single_ISIC_section_includes_agri_and_mining",
    "DANE_SECONDARY": "not_single_ISIC_section_manufacturing_and_construction",
    "DANE_TERTIARY": "not_single_ISIC_section_includes_utilities_and_public_admin",
}
DANE_SECTOR_MAP_SHORT = {
    "DANE_PRIMARY": "agg_primary_agri_mining",
    "DANE_SECONDARY": "agg_secondary_mfg_constr",
    "DANE_TERTIARY": "agg_tertiary_incl_util_pub",
}
BRAZIL_SPECIAL_CODES = {"2605459", "5300108"}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def clean_text(value) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def as_float(value):
    if value is None:
        return None
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip()
    if s == "":
        return None
    try:
        return float(s.replace(",", "."))
    except ValueError:
        return None


def row_dict(**kwargs) -> dict:
    row = {c: "" for c in COLS}
    row.update(kwargs)
    return row


def load_divipola(path: Path) -> dict:
    """Load the official DANE DIVIPOLA JSON list as {cod_mpio: record}."""
    path = Path(path)
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, dict):
        for key in ("rows", "data", "results", "records"):
            if isinstance(data.get(key), list):
                data = data[key]
                break
    if not isinstance(data, list):
        raise ValueError("DIVIPOLA JSON must be a list of records with cod_mpio")
    out = {}
    for rec in data:
        if isinstance(rec, dict) and rec.get("cod_mpio") is not None:
            out[str(rec["cod_mpio"]).strip()] = rec
    return out


def classify_dane_code(code: str, divipola: dict) -> tuple[str, str]:
    """Return (divipola_type, isolation_reason) for a DANE 5-digit code.

    Special cases retained from the project audit:
      * 11001 Bogota D.C.: same-domain department/municipality -> isolate.
      * 27493 Nuevo Belen de Bajira: new 2024 municipality, historical zeros -> isolate.
      * 94663 Mapiripana: absent from DIVIPOLA, unconfirmed -> isolate.
      * Non-Municipio DIVIPOLA types (Area no municipalizada, Isla) -> isolate.
    """
    code = str(code).strip()
    if code == "11001":
        return ("Municipio", "bogota_same_domain_department_city")
    if code == "27493":
        return ("Municipio", "new_municipality_2024_historical_structural_zeros")
    if code == "94663":
        return ("NOT_IN_DIVIPOLA", "not_in_DIVIPOLA_unconfirmed_non_municipalized")
    row = divipola.get(code)
    if row is None:
        return ("NOT_IN_DIVIPOLA", "not_in_DIVIPOLA_unconfirmed")
    typ = str(row.get("tipo_municipio", "")).strip()
    if typ == "Municipio":
        return (typ, "")
    if typ == "Area no municipalizada" or typ == "Área no municipalizada":
        return ("Área no municipalizada", "divipola_area_no_municipalizada")
    if typ == "Isla":
        return (typ, "divipola_type_Isla_special_island")
    return (typ or "UNKNOWN", "divipola_non_municipio_type")


def read_dane_sheet(ws, header_row: int = 11):
    """Read a DANE Cuadro sheet: header at row 11, 5-digit code in column A."""
    it = ws.iter_rows(min_row=header_row, values_only=True)
    header = next(it, None)
    if header is None:
        return (), []
    rows = []
    for row in it:
        if row is None or len(row) == 0 or row[0] is None:
            continue
        code = str(row[0]).strip()
        if code.isdigit() and len(code) == 5:
            rows.append(row)
    return header, rows


def read_ibge_workbook(path: Path, sheet_name: str, source_table: str, rows_out: list, stats: dict) -> None:
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    if sheet_name not in wb.sheetnames:
        wb.close()
        raise ValueError(f"IBGE sheet not found: {sheet_name}")
    ws = wb[sheet_name]
    it = ws.iter_rows(values_only=True)
    header = next(it, None)
    if header is None:
        wb.close()
        raise ValueError("IBGE workbook is empty")
    if header[0] != "Ano" or "Código do Município" not in str(header[6]) or "Produto Interno Bruto," not in str(header[38]):
        wb.close()
        raise ValueError("IBGE header does not match the expected municipal workbook layout")

    n_rows = 0
    per_year = Counter()
    sector_counts = Counter()
    null_series = 0
    for excel_row, r in enumerate(it, start=2):
        if r[0] is None:
            continue
        try:
            year = int(r[0])
        except (TypeError, ValueError):
            continue
        if year < 2002 or year > 2023:
            continue
        if len(r) <= 38 or r[6] is None or r[38] is None:
            null_series += 1
            continue
        code = str(int(r[6])).zfill(7)
        uf = str(int(r[3])).zfill(2) if r[3] is not None else ""
        geo_name = clean_text(r[7])
        parent_name = clean_text(r[5])
        base = "2002" if year <= 2009 else "2010"
        subject_to_revision = 1 if year >= 2022 else 0
        gva_not_published = 1 if year >= 2022 else 0
        common = dict(
            source="ibge_pib_municipios",
            geo_id=code,
            geo_name=geo_name,
            iso3="BRA",
            level=2,
            parent_id=uf,
            year=year,
            price="current",
            status="compilation",
            parent_name=parent_name,
            native_level="município",
            source_dataset="ibge_pib_municipios_2002_2023",
            source_table=source_table,
            source_geo_code_raw=str(r[6]),
            methodology_base=base,
            license_status=LICENSE_STATUS,
            redistribution=REDISTRIBUTION,
            flag_preliminary=0,
            flag_estimated=0,
            flag_subject_to_revision=subject_to_revision,
            flag_series_break=1,
            flag_gva_not_published=gva_not_published,
            flag_special_geo=1 if code in BRAZIL_SPECIAL_CODES else 0,
            qa_divipola_type="NA_BRAZIL",
            isolation_reason="",
            flag_source_zero_pending=0,
        )

        gdp = as_float(r[38])
        if gdp is not None:
            d = dict(common)
            d.update(
                sector="TOTAL", measure="GDP", unit="BRL_thousand", value=gdp,
                unit_raw="R$ 1.000", sector_name_raw=IBGE_COL_RAW["GDP"],
                sector_maps_to_isic="total",
                status_detail="official_compilation_revision" if subject_to_revision else "official_compilation",
                qa_source_row=f"row={excel_row};col=39",
            )
            rows_out.append(row_dict(**d))
            sector_counts["GDP"] += 1

        pc = as_float(r[39]) if len(r) > 39 else None
        if pc is not None:
            d = dict(common)
            d.update(
                sector="TOTAL", measure="GDP_PC", unit="BRL_unit", value=pc,
                unit_raw="R$ 1,00", sector_name_raw=IBGE_COL_RAW["GDP_PC"],
                sector_maps_to_isic="total",
                status_detail="official_compilation_revision" if subject_to_revision else "official_compilation",
                qa_source_row=f"row={excel_row};col=40",
            )
            rows_out.append(row_dict(**d))
            sector_counts["GDP_PC"] += 1

        if year <= 2021:
            gvas = [
                ("TOTAL", "GVA", r[36], "GVA_TOTAL", 37),
                ("GVA_AGRI", "GVA", r[32], "GVA_AGRI", 33),
                ("GVA_INDUSTRY", "GVA", r[33], "GVA_INDUSTRY", 34),
                ("GVA_SERVICES_EX_PUBLIC_ADMIN", "GVA", r[34], "GVA_SERVICES_EX_PUBLIC_ADMIN", 35),
                ("GVA_PUBLIC_ADMIN", "GVA", r[35], "GVA_PUBLIC_ADMIN", 36),
                ("TOTAL", "NET_TAXES_ON_PRODUCTS", r[37], "NET_TAXES_ON_PRODUCTS", 38),
            ]
            for sector, measure, rawv, key, colno in gvas:
                value = as_float(rawv)
                if value is None:
                    continue
                d = dict(common)
                d.update(
                    sector=sector, measure=measure, unit="BRL_thousand", value=value,
                    unit_raw="R$ 1.000", sector_name_raw=IBGE_COL_RAW[key],
                    sector_maps_to_isic="total" if sector == "TOTAL" else {
                        "GVA_AGRI": "isic_a_broad",
                        "GVA_INDUSTRY": "agg_b_f_industry",
                        "GVA_SERVICES_EX_PUBLIC_ADMIN": "agg_services_ex_public_admin",
                        "GVA_PUBLIC_ADMIN": "agg_public_admin_edu_health",
                    }.get(sector, "total"),
                    status_detail="official_compilation",
                    qa_source_row=f"row={excel_row};col={colno}",
                )
                rows_out.append(row_dict(**d))
                sector_counts[measure + ":" + sector] += 1
        else:
            if any(as_float(r[i]) is not None for i in range(32, 38)):
                raise ValueError(f"unexpected GVA value in {year} row {excel_row}")

        n_rows += 1
        per_year[year] += 1

    wb.close()
    stats["ibge"][source_table] = {
        "file": Path(path).name,
        "sheet": sheet_name,
        "raw_sha256": sha256_file(path),
        "municipality_year_rows": n_rows,
        "per_year_counts": {str(k): v for k, v in sorted(per_year.items())},
        "sector_measure_counts": dict(sector_counts),
        "rows_with_null_gdp_or_pc": null_series,
        "header": [clean_text(x) for x in header],
    }


def build_dane(dane_path: Path, divipola_path: Path, rows_out: list, rows_iso: list, stats: dict) -> dict:
    div = load_divipola(divipola_path)
    wb = openpyxl.load_workbook(dane_path, read_only=True, data_only=True)
    if "Cuadro 1" not in wb.sheetnames:
        wb.close()
        raise ValueError("DANE workbook is missing Cuadro 1")

    ws = wb["Cuadro 1"]
    hdr1, data1 = read_dane_sheet(ws)
    years1 = []
    for value in hdr1[4:18]:
        if value is None:
            continue
        s = str(value).strip()
        if s:
            years1.append(int(re.sub(r"\D", "", s)))
    if years1 != list(range(2011, 2025)):
        wb.close()
        raise ValueError(f"unexpected DANE Cuadro 1 years: {years1}")

    total_lookup = {}
    muni_info = {}
    for r in data1:
        code = str(r[0]).strip()
        if code not in muni_info:
            muni_info[code] = (clean_text(r[1]), str(r[2]).strip().zfill(2), clean_text(r[3]))
        for j, year in enumerate(years1, start=4):
            value = as_float(r[j]) if len(r) > j else None
            if value is not None:
                total_lookup[(code, year)] = value

    stats["dane"] = {
        "file": Path(dane_path).name,
        "raw_sha256": sha256_file(dane_path),
        "sheet_count": len(wb.sheetnames),
        "sheets": wb.sheetnames,
        "cuadro1_header": [clean_text(x) for x in hdr1],
        "cuadro1_years": years1,
        "municipality_rows_cuadro1": len(data1),
        "unique_municipality_codes": len(muni_info),
        "duplicate_codes_cuadro1": [k for k, v in Counter(str(r[0]).strip() for r in data1).items() if v > 1],
        "sector_checks": {},
        "divipola_codes": len(div),
        "isolation_counts": {},
    }

    per_year = Counter()
    sector_counts = Counter()
    iso_counts = Counter()
    for row_i, r in enumerate(data1, start=12):
        code = str(r[0]).strip()
        name, dept_code, dept_name = muni_info[code]
        div_type, reason = classify_dane_code(code, div)
        for j, year in enumerate(years1, start=4):
            value = as_float(r[j]) if len(r) > j else None
            if value is None:
                continue
            provisional = 1 if year == 2024 else 0
            src_zero_pending = 1 if (
                (code == "27493" and year < 2024)
                or (code == "94663" and year >= 2020 and value == 0)
            ) else 0
            d = dict(
                source="dane_vam_municipio",
                geo_id=code,
                geo_name=name,
                iso3="COL",
                level=-1 if reason else 2,
                parent_id=dept_code,
                year=year,
                sector="TOTAL",
                measure="GVA",
                price="current",
                unit="COP_billion",
                value=value,
                status="source_estimate",
                parent_name=dept_name,
                native_level="municipio" if not reason else "municipio_annex_unit_review",
                source_dataset="dane_valor_agregado_municipio_2011_2024p",
                source_table="DANE_C1",
                source_geo_code_raw=str(r[0]),
                sector_name_raw=DANE_SECTOR_RAW["TOTAL"],
                sector_maps_to_isic="total",
                unit_raw="Miles de millones de pesos",
                methodology_base="2015",
                license_status=LICENSE_STATUS,
                redistribution=REDISTRIBUTION,
                status_detail="official_topdown_estimate_provisional" if provisional else "official_topdown_estimate",
                flag_preliminary=provisional,
                flag_estimated=1,
                flag_subject_to_revision=provisional,
                flag_series_break=0,
                flag_gva_not_published=0,
                flag_special_geo=1 if (reason or code in ("11001", "27493", "94663")) else 0,
                qa_divipola_type=div_type,
                isolation_reason=reason,
                flag_source_zero_pending=src_zero_pending,
                qa_source_row=f"Cuadro 1;row={row_i};col={j+1}",
            )
            if reason:
                rows_iso.append(row_dict(**d))
                iso_counts[reason] += 1
            else:
                rows_out.append(row_dict(**d))
            per_year[year] += 1
            sector_counts["TOTAL"] += 1

    max_abs_diff = 0.0
    n_compare = 0
    mismatches = 0
    sector_per_year = defaultdict(Counter)
    for sheet_no, year in zip(range(2, 16), range(2011, 2025)):
        sheet_name = f"Cuadro {sheet_no}"
        if sheet_name not in wb.sheetnames:
            wb.close()
            raise ValueError(f"DANE workbook is missing {sheet_name}")
        hdr_s, data_s = read_dane_sheet(wb[sheet_name])
        provisional = 1 if year == 2024 else 0
        for idx, r in enumerate(data_s, start=12):
            code = str(r[0]).strip()
            if code not in muni_info:
                continue
            name, dept_code, dept_name = muni_info[code]
            div_type, reason = classify_dane_code(code, div)
            p = as_float(r[4]) if len(r) > 4 else None
            s = as_float(r[5]) if len(r) > 5 else None
            t = as_float(r[6]) if len(r) > 6 else None
            tot = as_float(r[7]) if len(r) > 7 else None
            if tot is not None and (code, year) in total_lookup:
                diff = abs(tot - total_lookup[(code, year)])
                max_abs_diff = max(max_abs_diff, diff)
                n_compare += 1
                if diff > 1e-6:
                    mismatches += 1
            for sector, value, colno in [
                ("DANE_PRIMARY", p, 5), ("DANE_SECONDARY", s, 6), ("DANE_TERTIARY", t, 7),
            ]:
                if value is None:
                    continue
                d = dict(
                    source="dane_vam_municipio",
                    geo_id=code,
                    geo_name=name,
                    iso3="COL",
                    level=-1 if reason else 2,
                    parent_id=dept_code,
                    year=year,
                    sector=sector,
                    measure="GVA",
                    price="current",
                    unit="COP_billion",
                    value=value,
                    status="source_estimate",
                    parent_name=dept_name,
                    native_level="municipio" if not reason else "municipio_annex_unit_review",
                    source_dataset="dane_valor_agregado_municipio_2011_2024p",
                    source_table=sheet_name.replace(" ", "_"),
                    source_geo_code_raw=str(r[0]),
                    sector_name_raw=DANE_SECTOR_RAW[sector],
                    sector_maps_to_isic=DANE_SECTOR_MAP_SHORT[sector],
                    unit_raw="Miles de millones de pesos",
                    methodology_base="2015",
                    license_status=LICENSE_STATUS,
                    redistribution=REDISTRIBUTION,
                    status_detail="official_topdown_estimate_provisional" if provisional else "official_topdown_estimate",
                    flag_preliminary=provisional,
                    flag_estimated=1,
                    flag_subject_to_revision=provisional,
                    flag_series_break=0,
                    flag_gva_not_published=0,
                    flag_special_geo=1 if (reason or code in ("11001", "27493", "94663")) else 0,
                    qa_divipola_type=div_type,
                    isolation_reason=reason,
                    flag_source_zero_pending=0,
                    qa_source_row=f"{sheet_name};row={idx};col={colno}",
                )
                if reason:
                    rows_iso.append(row_dict(**d))
                    iso_counts[reason] += 1
                else:
                    rows_out.append(row_dict(**d))
                sector_per_year[year][sector] += 1

    wb.close()
    stats["dane"]["sector_checks"] = {
        "sheets_compared": "Cuadro 2..15 total VA vs Cuadro 1 total VA",
        "n_compared": n_compare,
        "max_abs_diff": max_abs_diff,
        "mismatch_gt_1e-6": mismatches,
    }
    stats["dane"]["total_rows_by_year"] = {str(k): v for k, v in sorted(per_year.items())}
    stats["dane"]["sector_rows_by_year"] = {str(y): dict(sector_per_year[y]) for y in sorted(sector_per_year)}
    stats["dane"]["sector_counts_total"] = dict(sector_counts)
    stats["dane"]["isolation_counts"] = dict(iso_counts)
    stats["dane"]["rows_isolated"] = len(rows_iso)
    return div


def validate_rows(rows: list) -> tuple[Counter, list]:
    missing_required = Counter()
    key_counts = Counter()
    for row in rows:
        for col in BASE_COLS:
            if row[col] == "" or row[col] is None:
                missing_required[col] += 1
        key_counts[(row["source"], row["geo_id"], row["year"], row["sector"], row["measure"])] += 1
    duplicates = [k for k, v in key_counts.items() if v > 1]
    if missing_required:
        raise ValueError(f"missing required values: {dict(missing_required)}")
    if duplicates:
        raise ValueError(f"duplicate keys: {duplicates[:5]} count={len(duplicates)}")
    return missing_required, duplicates


def _write_table(rows: list, columns: list, path: Path) -> None:
    if rows:
        table = pa.Table.from_pylist([{c: r.get(c) for c in columns} for r in rows])
        if len(table.column_names) != len(columns):
            table = table.select(columns)
    else:
        table = pa.table({c: pa.array([], type=pa.string()) for c in columns})
    pq.write_table(table, path, compression="zstd")


def _resolve(root: Path, value: str) -> Path:
    p = Path(value)
    return p if p.is_absolute() else Path(root) / p


def build_all(
    root: Path,
    ibge_2002: str = DEFAULT_IBGE_2002,
    ibge_2010: str = DEFAULT_IBGE_2010,
    dane: str = DEFAULT_DANE,
    divipola: str = DEFAULT_DIVIPOLA,
    output_dir: str = DEFAULT_OUTPUT_DIR,
    out_root: str | None = None,
    overwrite: bool = False,
) -> dict:
    root = Path(root)
    ibge_2002_p = _resolve(root, ibge_2002)
    ibge_2010_p = _resolve(root, ibge_2010)
    dane_p = _resolve(root, dane)
    divipola_p = _resolve(root, divipola)
    out_base = Path(out_root) if out_root is not None else root
    out_dir = _resolve(out_base, output_dir)
    for label, path in (
        ("IBGE 2002-2009", ibge_2002_p), ("IBGE 2010-2023", ibge_2010_p),
        ("DANE", dane_p), ("DIVIPOLA", divipola_p),
    ):
        if not path.is_file():
            raise FileNotFoundError(f"{label} input not found: {path}")
    ensure_safe_outputs(
        out_dir, CANDIDATE_OUTPUT_FILES,
        [ibge_2002_p, ibge_2010_p, dane_p, divipola_p],
        overwrite=overwrite,
    )

    rows = []
    rows_iso = []
    stats = {"ibge": {}, "dane": {}}
    read_ibge_workbook(ibge_2002_p, "PIB_dos_Municípios", "IBGE_2002_2009", rows, stats)
    read_ibge_workbook(ibge_2010_p, "PIB dos Municípios", "IBGE_2010_2023", rows, stats)
    div = build_dane(dane_p, divipola_p, rows, rows_iso, stats)
    missing_required, duplicates = validate_rows(rows)

    out_dir.mkdir(parents=True, exist_ok=True)

    csv_path = out_dir / "local_latam_level2_candidate.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=BASE_COLS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)

    csv_gz_path = out_dir / "local_latam_level2_candidate_extended.csv.gz"
    with gzip.open(csv_gz_path, "wt", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_COLS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)

    pq_path = out_dir / "local_latam_level2_candidate.parquet"
    _write_table(rows, COLS, pq_path)

    iso_csv_path = out_dir / "colombia_isolation_review.csv"
    with iso_csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=COLS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows_iso)
    iso_pq_path = out_dir / "colombia_isolation_review.parquet"
    _write_table(rows_iso, COLS, iso_pq_path)

    # Admin verification manifest for every DANE code (main candidate or isolation).
    iso_by_geo = defaultdict(list)
    main_by_geo = defaultdict(list)
    for row in rows_iso:
        iso_by_geo[row["geo_id"]].append(row)
    for row in rows:
        if row["source"] == "dane_vam_municipio":
            main_by_geo[row["geo_id"]].append(row)
    all_dane_codes = sorted(set(iso_by_geo) | set(main_by_geo))
    manifest_path = out_dir / "colombia_admin_isolation_manifest.csv"
    manifest_cols = [
        "geo_id", "geo_name", "parent_id", "parent_name", "qa_divipola_type", "isolation_reason",
        "in_main_candidate", "in_isolation_review", "n_rows_main", "n_rows_isolation",
        "years_main", "years_isolation", "n_source_zero_pending",
    ]
    with manifest_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=manifest_cols)
        writer.writeheader()
        for code in all_dane_codes:
            rs = iso_by_geo.get(code, []) + main_by_geo.get(code, [])
            first = rs[0]
            typ, reason = classify_dane_code(code, div)
            writer.writerow({
                "geo_id": code, "geo_name": first["geo_name"], "parent_id": first["parent_id"],
                "parent_name": first["parent_name"], "qa_divipola_type": typ,
                "isolation_reason": reason,
                "in_main_candidate": 1 if code in main_by_geo else 0,
                "in_isolation_review": 1 if code in iso_by_geo else 0,
                "n_rows_main": len(main_by_geo.get(code, [])),
                "n_rows_isolation": len(iso_by_geo.get(code, [])),
                "years_main": ";".join(map(str, sorted({r["year"] for r in main_by_geo.get(code, [])}))),
                "years_isolation": ";".join(map(str, sorted({r["year"] for r in iso_by_geo.get(code, [])}))),
                "n_source_zero_pending": sum(1 for r in iso_by_geo.get(code, []) if r["flag_source_zero_pending"] == 1),
            })

    by_source = Counter(r["source"] for r in rows)
    by_source_year = defaultdict(Counter)
    by_measure = defaultdict(Counter)
    by_sector = defaultdict(Counter)
    by_status = defaultdict(Counter)
    for row in rows:
        by_source_year[row["source"]][str(row["year"])] += 1
        by_measure[row["source"]][row["measure"]] += 1
        by_sector[row["source"]][row["sector"]] += 1
        by_status[row["source"]][row["status"]] += 1

    stats["output"] = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "rows_total": len(rows),
        "parquet_columns": COLS,
        "required_columns": BASE_COLS,
        "missing_required": dict(missing_required),
        "duplicate_keys": len(duplicates),
        "by_source": dict(by_source),
        "by_source_year": {k: dict(v) for k, v in by_source_year.items()},
        "by_measure": {k: dict(v) for k, v in by_measure.items()},
        "by_sector": {k: dict(v) for k, v in by_sector.items()},
        "by_status": {k: dict(v) for k, v in by_status.items()},
        "rows_isolated_total": len(rows_iso),
        "isolated_geos": len(iso_by_geo),
        "isolation_counts": stats["dane"].get("isolation_counts", {}),
        "unique_geo_ids": {
            "ibge_pib_municipios": len({r["geo_id"] for r in rows if r["source"] == "ibge_pib_municipios"}),
            "dane_vam_municipio": len({r["geo_id"] for r in rows if r["source"] == "dane_vam_municipio"}),
        },
        "min_max_year": {
            source: [
                min(r["year"] for r in rows if r["source"] == source),
                max(r["year"] for r in rows if r["source"] == source),
            ]
            for source in sorted(by_source)
        },
    }
    (out_dir / "build_stats.json").write_text(
        json.dumps(stats, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    metadata = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "candidate_table": "local_latam_level2_candidate.parquet (13 required columns plus provenance/flags)",
        "scope_note": "Two official level-2 (municipal) source tables, kept separate by source; do not sum across sources or sectors without checking definitions.",
        "sources": {
            "ibge_pib_municipios": {
                "title": "PIB dos Municípios (Gross Domestic Product of Municipalities)",
                "publisher": "Instituto Brasileiro de Geografia e Estatística (IBGE), Brazil",
                "url": IBGE_URL,
                "license": {
                    "status": LICENSE_STATUS,
                    "evidence": "IBGE public statistics page; no explicit Creative Commons statement verified in this round. Quote the source and verify terms before redistribution.",
                    "redistribution": REDISTRIBUTION,
                },
                "level_definition": "7-digit IBGE municipality code = level 2 (municipio); parent_id = 2-digit UF (state) code.",
                "sector_definition": "IBGE industry is an aggregate (extractive + manufacturing + utilities + construction); services explicitly excludes public administration; public administration/defense/public education/health/social security is separate.",
                "units": {"GDP/GVA/taxes": "BRL thousand (R$ 1.000), current prices", "GDP per capita": "BRL unit (R$ 1.00), current prices"},
                "row_count": by_source["ibge_pib_municipios"],
                "geo_count": stats["output"]["unique_geo_ids"]["ibge_pib_municipios"],
                "year_range": stats["output"]["min_max_year"]["ibge_pib_municipios"],
                "special_geo": "flag_special_geo marks Fernando de Noronha (2605459) and Brasilia (5300108).",
                "version_notes": [
                    "2022-2023 release publishes GDP and GDP per capita only; GVA/activity columns are blank, not zero.",
                    "Population basis: 2010-2021 TCU population estimates; 2022-2023 Census 2022 / TCU population.",
                    "Methodology base differs: 2002-2009 workbook base 2002; 2010-2023 workbook reference 2010. Do not splice levels across 2009/2010 without harmonisation.",
                ],
            },
            "dane_vam_municipio": {
                "title": "Valor Agregado por Municipio (municipal gross value added)",
                "publisher": "Departamento Administrativo Nacional de Estadística (DANE), Colombia",
                "url": DANE_URL,
                "license": {
                    "status": LICENSE_STATUS,
                    "evidence": "DANE official statistical annex; no explicit Creative Commons/licence statement verified in this round. Quote DANE as source and verify terms before redistribution.",
                    "redistribution": REDISTRIBUTION,
                },
                "level_definition": "Main candidate keeps confirmed ordinary municipalities (DIVIPOLA tipo_municipio=Municipio, excluding Bogota D.C. same-domain and new 27493). Isolation review uses level=-1.",
                "sector_definition": "DANE primary/secondary/tertiary are NOT single ISIC sections: primary includes mining; secondary excludes utilities; tertiary includes utilities and public administration. GVA only; no GDP/taxes; relative weight (%) is excluded.",
                "units": {"GVA": "COP billion (Miles de millones de pesos), current prices, base 2015"},
                "estimation": "status=source_estimate for all DANE rows (official top-down disaggregation), flag_estimated=1; 2024p is provisional.",
                "dane_classification": "Special/unconfirmed units are isolated before writing the main candidate: 11001 Bogota D.C. (same-domain department/municipality), 27493 (new 2024 municipality with historical structural zeros), 94663 Mapiripana (absent from DIVIPOLA), 88001 San Andres (Isla), and 18 Area no municipalizada units in Amazonas/Guainia/Vaupes.",
                "row_count": by_source["dane_vam_municipio"],
                "geo_count": stats["output"]["unique_geo_ids"]["dane_vam_municipio"],
                "year_range": stats["output"]["min_max_year"]["dane_vam_municipio"],
            },
        },
    }
    (out_dir / "candidate_metadata.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    return {
        "rows_total": len(rows),
        "by_source": dict(by_source),
        "rows_isolated_total": len(rows_iso),
        "isolated_geos": len(iso_by_geo),
        "dane_check": stats["dane"].get("sector_checks"),
        "output_dir": str(output_dir),
    }


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Build the municipal candidate table from official IBGE/DANE workbooks")
    ap.add_argument("--root", default=".", help="base directory for relative input paths")
    ap.add_argument("--out-root", default=None, help="base directory for relative output paths (default: --root)")
    ap.add_argument("--ibge-2002", default=DEFAULT_IBGE_2002, help="IBGE 2002-2009 workbook, relative to --root")
    ap.add_argument("--ibge-2010", default=DEFAULT_IBGE_2010, help="IBGE 2010-2023 workbook, relative to --root")
    ap.add_argument("--dane", default=DEFAULT_DANE, help="DANE 2011-2024p workbook, relative to --root")
    ap.add_argument("--divipola", default=DEFAULT_DIVIPOLA, help="DANE DIVIPOLA code JSON, relative to --root")
    ap.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR, help="output directory, relative to --out-root")
    ap.add_argument("--overwrite", action="store_true", help="allow replacing existing output files (default: refuse)")
    return ap


def main(argv=None) -> int:
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        if hasattr(sys.stderr, "reconfigure"):
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    args = build_parser().parse_args(argv)
    result = build_all(
        Path(args.root),
        ibge_2002=args.ibge_2002,
        ibge_2010=args.ibge_2010,
        dane=args.dane,
        divipola=args.divipola,
        output_dir=args.output_dir,
        out_root=args.out_root,
        overwrite=args.overwrite,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
