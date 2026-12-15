# -*- coding: utf-8 -*-
"""Pure inclusion/exclusion rules for the derived Brazil municipal GVA A/I/S view.

The rules are independent of the source-worksheet parser and contain no data.
They are used by both the builder and the synthetic tests.
"""
from __future__ import annotations

import math

# Special non-ordinary municipal units in the IBGE municipal product.
# 2605459: Fernando de Noronha, a state district rather than an ordinary municipality.
# 5300108: Brasilia, the federal capital / Distrito Federal special case.
SPECIAL_CODES = {
    "2605459": "fernando_de_noronha_state_district_not_municipality",
    "5300108": "brasilia_federal_capital_special_case",
}

MAX_RESIDUAL_RATIO = 0.01


def is_missing(value) -> bool:
    return value is None or (isinstance(value, float) and math.isnan(value))


def evaluate_geoyear(
    geo_id,
    year,
    gva_total,
    gva_agri,
    gva_industry,
    gva_services_ex_public_admin,
    gva_public_admin,
    is_special=False,
):
    """Evaluate one municipality-year for the three-sector GVA view.

    Inclusion requires all of:
      * year 2002-2021 (no industry/GVA breakdown is published for 2022-2023);
      * not a special non-ordinary municipal district;
      * total, agriculture, industry, services-ex-public-admin and public-admin
        components all present in the same geo-year;
      * GVA total > 0;
      * A/I/S not all zero, where S = services_ex_public_admin + public_admin;
      * abs(GVA_TOTAL - (A+I+S)) / GVA_TOTAL <= 0.01.

    Negative or zero individual components are retained if the geo-year passes;
    they are not clipped or zero-filled.
    """
    reasons = []

    if year >= 2022:
        reasons.append("no_industry_gva_published_2022_2023")
    if str(geo_id) in SPECIAL_CODES or is_special:
        reasons.append("special_non_ordinary_municipal_district")

    comps = [
        gva_total,
        gva_agri,
        gva_industry,
        gva_services_ex_public_admin,
        gva_public_admin,
    ]
    complete = not any(is_missing(x) for x in comps)
    s_val = None
    residual = None
    ratio = None

    if not complete:
        reasons.append("missing_component_same_geo_year")
    else:
        s_val = gva_services_ex_public_admin + gva_public_admin
        residual = abs(gva_total - (gva_agri + gva_industry + s_val))
        if gva_total > 0:
            ratio = residual / gva_total
        if gva_total <= 0:
            reasons.append("gva_total_not_positive")
        if gva_agri == 0 and gva_industry == 0 and s_val == 0:
            reasons.append("all_three_sectors_zero")
        if gva_total > 0 and ratio is not None and ratio > MAX_RESIDUAL_RATIO:
            reasons.append("residual_ratio_gt_1pct")

    return {
        "included": len(reasons) == 0,
        "reasons": reasons,
        "components_complete": complete,
        "s_val": s_val,
        "residual_abs": residual,
        "residual_ratio": ratio,
    }
