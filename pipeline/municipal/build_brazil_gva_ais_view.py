#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build an independent Brazil municipal current-price GVA A/I/S view.

The input is the project-maintained municipal candidate parquet/CSV with IBGE
original industry categories. Raw source workbooks are not read here.

Rules:
  * Keep only IBGE years 2002-2021 where the GVA/activity breakdown exists.
  * Exclude special non-ordinary units 2605459 Fernando de Noronha and
    5300108 Brasilia from the ordinary-municipality view.
  * Require GVA total > 0, complete same geo-year components, A/I/S not all zero,
    and abs(GVA_TOTAL - (A+I+S)) / GVA_TOTAL <= 0.01.
  * A = GVA_AGRI; I = GVA_INDUSTRY;
    S = GVA_SERVICES_EX_PUBLIC_ADMIN + GVA_PUBLIC_ADMIN.
  * Retain negative/zero components as published; never zero-fill.
  * Output three rows (A, I, S) per included geo-year, plus the complete
    exclusion list and audit fields.

The derived view is restricted: it is not covered by a project-wide licence and
must not be merged into the 90/93 release/coverage tables without separate review.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

try:
    from .view_rules import SPECIAL_CODES, evaluate_geoyear
    from .output_safety import ensure_safe_outputs
except ImportError:  # direct script execution, including python -I
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from view_rules import SPECIAL_CODES, evaluate_geoyear
    from output_safety import ensure_safe_outputs

DEFAULT_CANDIDATE = "candidate/local_latam_level2_candidate.parquet"
DEFAULT_OUTPUT_DIR = "views"
VIEW_OUTPUT_FILES = [
    "brazil_current_gva_ais.parquet",
    "brazil_current_gva_ais_audit.csv",
    "brazil_current_gva_ais_exclusions.csv",
    "brazil_current_gva_ais_metadata.json",
    "brazil_field_descriptions_bilingual.csv",
    "brazil_footnotes_bilingual.csv",
]

SPECIAL_LABELS = {
    "2605459": "Fernando de Noronha (state district, not an ordinary municipality; IBGE statistical geography)",
    "5300108": "Brasilia (federal capital / Distrito Federal special case)",
}

REQUIRED_CANDIDATE_COLUMNS = [
    "source", "geo_id", "geo_name", "parent_id", "year", "measure", "sector", "value",
]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def parse_source_row(value) -> str:
    """Extract a row number from compact provenance strings such as 'row=12;col=5'."""
    row = ""
    if isinstance(value, str):
        for part in value.split(";"):
            if part.startswith("row="):
                row = part.split("=", 1)[1]
    return row


def _as_bool_int(value) -> int:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return 0
    try:
        return 1 if int(value) == 1 else 0
    except (TypeError, ValueError):
        return 1 if str(value).strip().lower() in {"1", "true", "yes"} else 0


def build_view(candidate_path: Path, output_dir: Path, expect_view_rows: int | None = None,
               overwrite: bool = False) -> dict:
    candidate_path = Path(candidate_path)
    output_dir = Path(output_dir)
    if not candidate_path.is_file():
        raise FileNotFoundError(f"candidate table not found: {candidate_path}")
    ensure_safe_outputs(output_dir, VIEW_OUTPUT_FILES, [candidate_path], overwrite=overwrite)

    df = pd.read_parquet(candidate_path)
    missing = [c for c in REQUIRED_CANDIDATE_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError("candidate table is missing columns: " + ",".join(missing))

    b = df[df["source"] == "ibge_pib_municipios"].copy()
    if b.empty:
        raise ValueError("candidate table contains no ibge_pib_municipios rows")

    for optional in ("parent_name", "flag_special_geo", "flag_gva_not_published", "qa_source_row", "source_table"):
        if optional not in b.columns:
            b[optional] = "" if optional not in {"flag_special_geo", "flag_gva_not_published"} else 0

    key_cols = ["geo_id", "geo_name", "parent_id", "parent_name", "year"]
    val = b.pivot_table(
        index=key_cols, columns=["measure", "sector"], values="value", aggfunc="first"
    ).reset_index()
    val.columns = [
        "_".join([str(x) for x in c if str(x) != ""]) if isinstance(c, tuple) else c
        for c in val.columns
    ]

    meta = b.groupby(key_cols, dropna=False).agg(
        source_table=("source_table", "first"),
        qa_source_row=("qa_source_row", "first"),
        any_special=("flag_special_geo", "max"),
        gva_not_published=("flag_gva_not_published", "max"),
    ).reset_index()

    b["_raw_row"] = b["qa_source_row"].map(parse_source_row)
    row_nunique = b.groupby(key_cols, dropna=False)["_raw_row"].nunique()
    if not (row_nunique <= 1).all():
        raise ValueError("component rows for one geo-year do not share the same source row")
    val = val.merge(meta, on=key_cols, how="left")

    needed = [
        "GVA_TOTAL", "GVA_GVA_AGRI", "GVA_GVA_INDUSTRY",
        "GVA_GVA_SERVICES_EX_PUBLIC_ADMIN", "GVA_GVA_PUBLIC_ADMIN",
        "GDP_TOTAL", "GDP_PC_TOTAL", "NET_TAXES_ON_PRODUCTS_TOTAL",
    ]
    for col in needed:
        if col not in val.columns:
            val[col] = float("nan")

    audit_rows = []
    exclusions = []
    included_geoyears = []
    for _, r in val.iterrows():
        geo_id = str(r["geo_id"]).zfill(7)
        year = int(r["year"])
        tot = r.get("GVA_TOTAL")
        agri = r.get("GVA_GVA_AGRI")
        industry = r.get("GVA_GVA_INDUSTRY")
        services_ex = r.get("GVA_GVA_SERVICES_EX_PUBLIC_ADMIN")
        public_admin = r.get("GVA_GVA_PUBLIC_ADMIN")
        gdp = r.get("GDP_TOTAL")
        gdp_pc = r.get("GDP_PC_TOTAL")
        taxes = r.get("NET_TAXES_ON_PRODUCTS_TOTAL")

        ev = evaluate_geoyear(
            geo_id, year, tot, agri, industry, services_ex, public_admin,
            is_special=bool(_as_bool_int(r.get("any_special")) == 1),
        )
        complete = ev["components_complete"]
        s_val = ev["s_val"]
        rec = {
            "geo_id": geo_id,
            "geo_name": r["geo_name"],
            "parent_id": str(r["parent_id"]).zfill(2) if pd.notna(r["parent_id"]) else "",
            "parent_name": r.get("parent_name", ""),
            "year": year,
            "source_table": r.get("source_table", ""),
            "source_row_ref": parse_source_row(r.get("qa_source_row", "")),
            "qa_source_row": r.get("qa_source_row", ""),
            "gva_total": tot,
            "gva_agri": agri,
            "gva_industry": industry,
            "gva_services_ex_public_admin": services_ex,
            "gva_public_admin": public_admin,
            "gva_s_combined": s_val,
            "gva_sum_ais": (agri + industry + s_val) if complete else None,
            "residual_abs": ev["residual_abs"],
            "residual_ratio": ev["residual_ratio"],
            "gdp": gdp,
            "gdp_pc": gdp_pc,
            "net_taxes": taxes,
            "diff_gdp_minus_gva_total": (gdp - tot) if pd.notna(gdp) and pd.notna(tot) else None,
            "diff_gdp_minus_sum_ais_minus_net_taxes": (
                (gdp - (agri + industry + s_val) - taxes)
                if (complete and pd.notna(gdp) and pd.notna(taxes)) else None
            ),
            "diff_gva_total_minus_sum_ais": (tot - (agri + industry + s_val)) if complete else None,
            "special_geo": 1 if (geo_id in SPECIAL_LABELS or _as_bool_int(r.get("any_special")) == 1) else 0,
            "exclusion_reasons": ";".join(ev["reasons"]),
        }
        if ev["reasons"]:
            exclusions.append(rec)
        else:
            included_geoyears.append(rec)
            audit_rows.append(rec)

    audit = pd.DataFrame(audit_rows)
    excl = pd.DataFrame(exclusions)
    output_dir.mkdir(parents=True, exist_ok=True)

    audit.to_csv(output_dir / "brazil_current_gva_ais_audit.csv", index=False, encoding="utf-8-sig")
    excl.to_csv(output_dir / "brazil_current_gva_ais_exclusions.csv", index=False, encoding="utf-8-sig")

    view_rows = []
    for rec in included_geoyears:
        agri = rec["gva_agri"]
        industry = rec["gva_industry"]
        services_ex = rec["gva_services_ex_public_admin"]
        public_admin = rec["gva_public_admin"]
        s_val = rec["gva_s_combined"]
        base = {
            "source": "ibge_pib_municipios_ais_view",
            "geo_id": rec["geo_id"],
            "geo_name": rec["geo_name"],
            "iso3": "BRA",
            "level": 2,
            "parent_id": rec["parent_id"],
            "year": rec["year"],
            "measure": "GVA",
            "price": "current",
            "unit": "BRL_thousand",
            "status": "derived_view_from_official_compilation",
            "parent_name": rec["parent_name"],
            "native_level": "municipio",
            "source_table": rec["source_table"],
            "source_row_ref": rec["source_row_ref"],
            "gva_agri_raw": agri,
            "gva_industry_raw": industry,
            "gva_services_ex_public_admin_raw": services_ex,
            "gva_public_admin_raw": public_admin,
            "gva_total_raw": rec["gva_total"],
            "gva_s_combined_raw": s_val,
            "gdp_raw": rec["gdp"],
            "gdp_pc_raw": rec["gdp_pc"],
            "net_taxes_raw": rec["net_taxes"],
            "residual_abs": rec["residual_abs"],
            "residual_ratio": rec["residual_ratio"],
            "diff_gva_total_minus_sum_ais": rec["diff_gva_total_minus_sum_ais"],
            "diff_gdp_minus_gva_total": rec["diff_gdp_minus_gva_total"],
            "diff_gdp_minus_sum_ais_minus_net_taxes": rec["diff_gdp_minus_sum_ais_minus_net_taxes"],
            "derived_restricted_flag": 1,
            "not_for_90_93_flag": 1,
            "redistribution": "restricted_derived_no_redistribution_no_90_93_merge",
            "license_status": "official_public_terms_unverified",
            "status_detail": "derived_AIS_view_restricted",
            "flag_source_zero_pending": 0,
        }
        for sector, value, formula, padm_in_s in [
            ("A", agri, "A = GVA_AGRI (IBGE Agropecuária)", 0),
            ("I", industry, "I = GVA_INDUSTRY (IBGE Indústria)", 0),
            ("S", s_val, "S = GVA_SERVICES_EX_PUBLIC_ADMIN + GVA_PUBLIC_ADMIN", 1),
        ]:
            row = dict(base)
            row.update({
                "sector": sector,
                "value": value,
                "sector_label": {
                    "A": "Agriculture (Agropecuária)",
                    "I": "Industry (Indústria)",
                    "S": "Services excluding public administration + public administration (total services)",
                }[sector],
                "derived_formula": formula,
                "public_admin_included_in_s": padm_in_s,
                "flag_negative_component": 1 if value < 0 else 0,
                "flag_zero_component": 1 if value == 0 else 0,
            })
            view_rows.append(row)

    cols = [
        "source", "geo_id", "geo_name", "iso3", "level", "parent_id", "year",
        "sector", "measure", "price", "unit", "value", "status",
        "parent_name", "native_level", "source_table", "source_row_ref",
        "sector_label", "derived_formula", "public_admin_included_in_s",
        "gva_agri_raw", "gva_industry_raw", "gva_services_ex_public_admin_raw",
        "gva_public_admin_raw", "gva_s_combined_raw", "gva_total_raw",
        "gdp_raw", "gdp_pc_raw", "net_taxes_raw",
        "residual_abs", "residual_ratio", "diff_gva_total_minus_sum_ais",
        "diff_gdp_minus_gva_total", "diff_gdp_minus_sum_ais_minus_net_taxes",
        "derived_restricted_flag", "not_for_90_93_flag", "redistribution",
        "license_status", "status_detail", "flag_negative_component",
        "flag_zero_component", "flag_source_zero_pending",
    ]
    view_pq = output_dir / "brazil_current_gva_ais.parquet"
    pq.write_table(
        pa.Table.from_pylist([{c: row.get(c) for c in cols} for row in view_rows]),
        view_pq,
        compression="zstd",
    )

    if expect_view_rows is not None and len(view_rows) != int(expect_view_rows):
        raise AssertionError(f"expected {expect_view_rows} view rows, got {len(view_rows)}")
    if len(view_rows) % 3 != 0:
        raise AssertionError("view rows are not a multiple of three sectors")
    if view_rows:
        vdf = pd.DataFrame(view_rows)
        if set(vdf["sector"].unique()) != {"A", "I", "S"}:
            raise AssertionError("unexpected sectors in view")
        grouped = vdf.groupby(["geo_id", "year"]).size()
        if not (grouped == 3).all():
            raise AssertionError("every included geo-year must have exactly A/I/S rows")
        if not (vdf["residual_ratio"].astype(float) <= 0.01).all():
            raise AssertionError("residual ratio exceeds 1%")
        neg = vdf[vdf["value"] < 0]
        zero = vdf[vdf["value"] == 0]
    else:
        vdf = pd.DataFrame(columns=cols)
        neg = vdf
        zero = vdf

    meta = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "view": "brazil_current_gva_ais.parquet",
        "source": "ibge_pib_municipios (municipal candidate parquet)",
        "status": "derived_restricted_view_not_for_90_93",
        "restricted": True,
        "not_merged_into_90_93": True,
        "currency_unit": "BRL_thousand (R$ 1.000), current prices",
        "price": "current",
        "years_included": "2002-2021 only; 2022-2023 have no industry/GVA breakdown in the IBGE release (excluded, no zero fill)",
        "sector_definitions": {
            "A": "Agriculture = IBGE 'Valor adicionado bruto da Agropecuaria' (GVA_GVA_AGRI).",
            "I": "Industry = IBGE 'Valor adicionado bruto da Industria' (GVA_GVA_INDUSTRY): extractive + manufacturing + electricity/gas/water + construction; not a single ISIC section.",
            "S": "Services excluding public administration (GVA_GVA_SERVICES_EX_PUBLIC_ADMIN) + public administration (GVA_GVA_PUBLIC_ADMIN), reported separately by the source. Public administration is included in S and disclosed in gva_public_admin_raw and public_admin_included_in_s=1.",
        },
        "scope_basis": "IBGE PIB dos Municipios raw headers separate services excluding public administration from public administration/defense/public education/health/social security. S combines both to sum to GVA total; original components remain in columns.",
        "inclusion_rules": [
            "GVA TOTAL > 0",
            "three sectors A/I/S not all zero",
            "abs(GVA_TOTAL - (A+I+S)) / GVA_TOTAL <= 0.01",
            "components from the same geo_id and year (same raw Excel row verified)",
            "exclude special non-ordinary municipal districts: 2605459 Fernando de Noronha and 5300108 Brasilia",
        ],
        "exclusions_breakdown": dict(Counter(
            reason for s in (excl["exclusion_reasons"] if not excl.empty else [])
            if isinstance(s, str) and s for reason in s.split(";")
        )),
        "excluded_geoyears_total": int(len(excl)),
        "included_geoyears": int(len(audit)),
        "included_rows": int(len(view_rows)),
        "negative_value_rows_in_view": int(len(neg)),
        "zero_value_rows_in_view": int(len(zero)),
        "negative_by_sector": {k: int(v) for k, v in neg["sector"].value_counts().items()} if not neg.empty else {},
        "zero_by_sector": {k: int(v) for k, v in zero["sector"].value_counts().items()} if not zero.empty else {},
        "max_residual_ratio": float(audit["residual_ratio"].max()) if not audit.empty else None,
        "max_residual_abs": float(audit["residual_abs"].max()) if not audit.empty else None,
        "diff_vs_gdp": {
            "note": "GDP = GVA total + net taxes on products; diffs are retained per geo-year in audit and view rows.",
            "max_abs_gdp_minus_gva_total_minus_net_taxes": _safe_max_abs(audit, "gdp", "gva_total", "net_taxes"),
            "max_abs_gdp_minus_sum_ais_minus_net_taxes": _safe_max_abs(audit, "gdp", "gva_sum_ais", "net_taxes"),
        },
        "files": {
            "view": "brazil_current_gva_ais.parquet",
            "audit": "brazil_current_gva_ais_audit.csv",
            "exclusions": "brazil_current_gva_ais_exclusions.csv",
            "field_descriptions_bilingual": "brazil_field_descriptions_bilingual.csv",
            "footnotes_bilingual": "brazil_footnotes_bilingual.csv",
        },
        "hash_view_parquet": sha256_file(view_pq),
        "hash_audit_csv": sha256_file(output_dir / "brazil_current_gva_ais_audit.csv"),
        "hash_exclusions_csv": sha256_file(output_dir / "brazil_current_gva_ais_exclusions.csv"),
    }
    (output_dir / "brazil_current_gva_ais_metadata.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    fields = [
        ("source", "派生视图来源标识（非原始主表来源）", "Derived view source identifier (not raw source table id)"),
        ("geo_id", "IBGE 7位市代码", "IBGE 7-digit municipality code"),
        ("geo_name", "市名（源表）", "Municipality name (source)"),
        ("iso3", "国家代码 BRA", "Country code BRA"),
        ("level", "行政层级，2=市级（IBGE 统计市镇）", "Administrative level, 2 = municipal (IBGE statistical municipality)"),
        ("parent_id", "父级州代码（UF 2位）", "Parent state code (2-digit UF)"),
        ("year", "年份（视图仅 2002-2021）", "Year (view contains 2002-2021 only)"),
        ("sector", "标准三产业 A/I/S", "Standard three sectors A/I/S"),
        ("measure", "GVA（增加值，不是 GDP）", "GVA (gross value added, NOT GDP)"),
        ("price", "现价 current", "Current prices"),
        ("unit", "原币千雷亚尔 BRL_thousand", "Original currency thousand BRL (R$ 1.000)"),
        ("value", "视图值（A/I/S；保留负值与零）", "View value (A/I/S; negative and zero retained)"),
        ("status", "派生视图状态，受限不并入90/93", "Derived view status; restricted, not merged into 90/93"),
        ("sector_label", "行业英文标签", "Sector label in English"),
        ("derived_formula", "派生公式（A/I/S）", "Derivation formula (A/I/S)"),
        ("public_admin_included_in_s", "S 行是否含公共管理：1=是", "Whether S includes public administration: 1=yes"),
        ("gva_agri_raw", "原表农业 GVA（R$ 1.000）", "Raw agriculture GVA (R$ 1.000)"),
        ("gva_industry_raw", "原表工业 GVA（R$ 1.000）", "Raw industry GVA (R$ 1.000)"),
        ("gva_services_ex_public_admin_raw", "原表不含公共管理服务 GVA", "Raw services excluding public administration GVA"),
        ("gva_public_admin_raw", "原表单列公共管理 GVA", "Raw separately reported public administration GVA"),
        ("gva_s_combined_raw", "S=A服务(ex公共管理)+公共管理之和", "S = services ex public admin + public admin"),
        ("gva_total_raw", "原表 GVA TOTAL", "Raw GVA TOTAL"),
        ("gdp_raw", "原表 GDP（与GVA口径不同，仅供差额核对）", "Raw GDP (different aggregate; for difference audit only)"),
        ("net_taxes_raw", "原表产品净税", "Raw net taxes on products"),
        ("residual_abs", "|GVA TOTAL-(A+I+S)|", "Absolute residual |GVA TOTAL-(A+I+S)|"),
        ("residual_ratio", "残差/GVA TOTAL", "Residual / GVA TOTAL"),
        ("diff_gva_total_minus_sum_ais", "GVA TOTAL-(A+I+S)（带符号）", "GVA TOTAL-(A+I+S) signed"),
        ("diff_gdp_minus_gva_total", "GDP-GVA TOTAL 差额", "GDP minus GVA TOTAL difference"),
        ("diff_gdp_minus_sum_ais_minus_net_taxes", "GDP-(A+I+S)-净税差额", "GDP minus (A+I+S) minus net taxes difference"),
        ("derived_restricted_flag", "派生受限标记=1", "Derived restricted flag = 1"),
        ("not_for_90_93_flag", "不得并入90/93=1", "Do not merge into 90/93 = 1"),
        ("source_table", "来源分段（IBGE_2002_2009/IBGE_2010_2023）", "Source segment (IBGE_2002_2009 / IBGE_2010_2023)"),
        ("source_row_ref", "原始 Excel 行号", "Raw Excel row number"),
        ("flag_negative_component", "分量为负=1（保留原值）", "Negative component flag = 1 (value kept)"),
        ("flag_zero_component", "分量为零=1（保留原值）", "Zero component flag = 1 (value kept)"),
    ]
    with (output_dir / "brazil_field_descriptions_bilingual.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["field", "zh", "en"])
        writer.writerows(fields)

    footnotes = [
        ["1", "A=农业（原表 Agropecuária）；I=工业（原表 Indústria，含采矿、制造、电力燃气水、建筑，不是单一ISIC门类）；S=原表不含公共管理的服务 + 单列公共管理，合计为总服务。", "A=agriculture (Agropecuaria); I=industry (Industria: mining, manufacturing, utilities, construction; not a single ISIC section); S=services excluding public administration + separately reported public administration (total services)."],
        ["2", "公共管理在原表为独立分项，未包含在服务分项中；本视图将公共管理并入 S 并在 gva_public_admin_raw 与 public_admin_included_in_s 中保留披露。", "Public administration is a separate source component excluded from source services; the view adds it into S and discloses it in gva_public_admin_raw and public_admin_included_in_s=1."],
        ["3", "2022-2023 年 IBGE 仅发布 GDP 与人均 GDP，无 GVA/行业分项；本视图不包含该两年，也不补零。", "IBGE released only GDP and GDP per capita for 2022-2023; no GVA/industry breakdown. The view excludes these years and does not zero-fill."],
        ["4", "巴西 2002-2009 与 2010-2023 为不同参考基期（2002 vs 2010），跨 2009/2010 不可直接拼接；视图保留 source_table 供分段识别。", "Brazil 2002-2009 and 2010-2023 use different reference bases (2002 vs 2010); do not splice 2009/2010 blindly; source_table is kept."],
        ["5", "费尔南多·迪诺罗尼亚（2605459）为州辖地区，非普通市；巴西利亚（5300108）为联邦首都特殊市，均从普通市视图排除。", "Fernando de Noronha (2605459) is a state district, not an ordinary municipality; Brasilia (5300108) is the federal capital special case; both are excluded from the ordinary-municipality view."],
        ["6", "负值与零分项按源表保留，不裁剪也不补零；每行保留对 GVA TOTAL、GDP 与净产品税的差额。", "Negative and zero components are retained as published, not clipped or zero-filled; each row keeps differences to GVA TOTAL, GDP and net taxes."],
        ["7", "本视图为受限派生产物，不得再分发，不得并入 90_release 或 93_coverage 统计；原始候选表保留原行业不变。", "This is a restricted derived product: do not redistribute and do not merge into 90_release or 93_coverage; the original candidate table keeps original industries unchanged."],
    ]
    with (output_dir / "brazil_footnotes_bilingual.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["footnote_id", "zh", "en"])
        writer.writerows(footnotes)

    return {
        "included_geoyears": len(audit),
        "view_rows": len(view_rows),
        "excluded_geoyears": len(excl),
        "exclusion_breakdown": meta["exclusions_breakdown"],
        "negative_rows_view": len(neg),
        "zero_rows_view": len(zero),
        "max_residual_ratio": meta["max_residual_ratio"],
        "view_sha256": meta["hash_view_parquet"],
    }


def _safe_max_abs(df: pd.DataFrame, a: str, b: str, c: str):
    if df.empty:
        return None
    return float((df[a] - df[b] - df[c]).abs().max())


def _resolve(root: Path, value: str) -> Path:
    p = Path(value)
    return p if p.is_absolute() else Path(root) / p


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Build the restricted Brazil municipal GVA A/I/S derived view")
    ap.add_argument("--root", default=".", help="base directory for relative input paths (default: current directory)")
    ap.add_argument("--out-root", default=None, help="base directory for relative output paths (default: --root)")
    ap.add_argument("--candidate", default=DEFAULT_CANDIDATE, help="municipal candidate parquet, relative to --root")
    ap.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR, help="output directory, relative to --out-root")
    ap.add_argument("--expect-view-rows", type=int, default=None, help="optional expected number of output rows")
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
    root = Path(args.root)
    out_base = Path(args.out_root) if args.out_root is not None else root
    result = build_view(
        _resolve(root, args.candidate),
        _resolve(out_base, args.output_dir),
        expect_view_rows=args.expect_view_rows,
        overwrite=args.overwrite,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
