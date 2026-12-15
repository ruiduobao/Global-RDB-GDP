#!/usr/bin/env python3
"""Build a traceable ADM2 -> ADM1 parent crosswalk from author-supplied tables.

Evidence used (all from the already-acquired Kummu v4 archive / release):
  1) extracted/.../gadm_level1_gdp_pc.xlsx sheet 'gadm_level1_meta' (GID_0, GID_1, NAME_1)
  2) downloads/.../tabulated_adm1_gdp_perCapita.csv (numeric GID_nmbr, Subnat)
  3) downloads/.../tabulated_adm2_gdp_perCapita.csv (GID_2, NAME_2, year values)

Matching rule is strict: Unicode NFC + whitespace normalization, then exact
ISO3 + name equality. No fuzzy/name approximation is used. One-to-one matches
become parent_id = main ADM1 geo_id; everything else is blank with a reason.

Run with `python -I`. Writes:
  metadata/adm1_gid1_crosswalk.csv
  metadata/adm2_parent_crosswalk.csv
  metadata/parent_crosswalk_summary.json
"""
from __future__ import annotations

import argparse
import json
import re
import unicodedata
from pathlib import Path

import pandas as pd


def norm_name(s) -> str:
    if pd.isna(s):
        return ""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", str(s)).strip())


def gid_level_info(gid) -> tuple[int, str]:
    if not isinstance(gid, str) or not gid.strip():
        return -1, "MISSING"
    g = gid.strip()
    if g == "?":
        return -1, "UNKNOWN_QUESTION_MARK"
    if "." not in g:
        if re.fullmatch(r"[A-Z]{3}", g):
            return 0, "ISO3_PLACEHOLDER"
        return -1, "OTHER"
    if g.count(".") >= 2:
        if g.endswith("_1"):
            return 2, "GADM41_GID2"
        if g.endswith("_2"):
            return 2, "GADM3X_GID2_SUFFIX2"
        if re.fullmatch(r"[A-Z]{3}\.\d+\.\d+", g):
            return 2, "TWO_DOT_NO_SUFFIX"
        return -1, "IRREGULAR_MULTI_DOT"
    if g.endswith("_2"):
        return 2, "GADM3X_GID2_SUFFIX2"
    if g.endswith("_1") and re.fullmatch(r"[A-Z]{3}\.\d+_1", g):
        return 1, "GADM41_GID1"
    return -1, "IRREGULAR_ONE_DOT"


def raw_parent_gid(gid: str, ctype: str) -> tuple[str, str]:
    """Return (raw parent GID_1, derivation method) from an ADM2 GID_2 string."""
    if not isinstance(gid, str) or not gid:
        return "", "missing_gid2"
    if ctype == "GADM41_GID2":
        m = re.fullmatch(r"([A-Z]{3})\.(\d+)\.(\d+)_1", gid)
        if m:
            return f"{m.group(1)}.{m.group(2)}_1", "derived_from_GADM41_GID2"
        return "", "raw_parent_not_derivable_nonstandard_gid2"
    if ctype == "GADM3X_GID2_SUFFIX2":
        m = re.fullmatch(r"([A-Z]{3})\.(\d+)\.(\d+)_2", gid)
        if m:
            return f"{m.group(1)}.{m.group(2)}_1", "derived_from_suffix2_two_dot_gid2"
        m = re.fullmatch(r"([A-Z]{3})(\d+)\.(\d+)_2", gid)
        if m:
            return f"{m.group(1)}.{m.group(2)}_1", "derived_from_suffix2_country_digit_prefix_gid2"
        m = re.fullmatch(r"([A-Z]{3})\.(\d+)_2", gid)
        if m:
            return f"{m.group(1)}.{m.group(2)}_1", "derived_from_suffix2_single_dot_gid2"
        return "", "raw_parent_not_derivable_unrecognized_suffix2_gid2"
    if ctype == "TWO_DOT_NO_SUFFIX":
        m = re.fullmatch(r"([A-Z]{3})\.(\d+)\.(\d+)", gid)
        if m:
            return f"{m.group(1)}.{m.group(2)}_1", "derived_from_two_dot_no_suffix_gid2"
        return "", "raw_parent_not_derivable_unrecognized_two_dot_gid2"
    return "", "not_level2_code"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    args = ap.parse_args()
    base = Path(args.base).resolve()
    repo = Path(__file__).resolve().parents[2]
    if base == repo or repo in base.parents:
        raise ValueError("Working directory must be outside the code repository")
    dl = base / "downloads"
    out_dir = base / "metadata"
    out_dir.mkdir(exist_ok=True)

    a1 = pd.read_csv(dl / "z18429133_tabulated_adm1_gdp_perCapita" / "tabulated_adm1_gdp_perCapita.csv", low_memory=False)
    a2 = pd.read_csv(dl / "z18429133_tabulated_adm2_gdp_perCapita" / "tabulated_adm2_gdp_perCapita.csv", low_memory=False)
    wb = pd.read_excel(
        base / "extracted" / "code_input_data" / "data_in" / "gadm_level1_gdp_pc.xlsx",
        sheet_name="gadm_level1_meta",
    )
    year_cols = [c for c in a2.columns if re.fullmatch(r"(19|20)\d{2}", str(c))]

    # Main-table ADM1 numeric units (the 146 country-held rows are not ADM1).
    a1s = a1[a1["Subnat"].notna()].copy()
    a1s["adm1_geo_id"] = a1s["GID_nmbr"].astype("int64").astype(str)
    a1s["iso3_source"] = a1s["iso3"].astype(str).str.strip()
    a1s["name_norm"] = a1s["Subnat"].map(norm_name)

    # Main-table ADM1 GID1 placeholders from the ADM2 output table (e.g. AIA.1_1).
    a2["_level_info"] = a2["GID_2"].map(lambda x: gid_level_info(x) if pd.notna(x) else (-1, "MISSING"))
    a2[["_lvl", "_ctype"]] = pd.DataFrame(a2["_level_info"].tolist(), index=a2.index)
    gid1_placeholders = a2[(a2["_lvl"] == 1) & (a2["_ctype"] == "GADM41_GID1")].copy()
    gid1_placeholders["geo_id"] = gid1_placeholders["GID_2"].astype(str)
    gid1_placeholders["geo_name"] = gid1_placeholders["NAME_2"].fillna("").astype(str)
    direct_placeholder_map = {}
    for gid, grp in gid1_placeholders.groupby("geo_id"):
        if grp["geo_id"].nunique() == 1:
            direct_placeholder_map[gid] = grp.iloc[0]["geo_name"]

    # Author GID_1 -> main ADM1 numeric geo_id, only exact ISO3 + name equality.
    w = wb[["GID_0", "NAME_0", "GID_1", "NAME_1"]].copy()
    w = w.dropna(subset=["GID_0", "GID_1"])
    w["iso3"] = w["GID_0"].astype(str).str.strip()
    w["gid1"] = w["GID_1"].astype(str).str.strip()
    w["name_norm"] = w["NAME_1"].map(norm_name)
    w = w.drop_duplicates(subset=["gid1"]).copy()

    joined = w.merge(
        a1s[["adm1_geo_id", "iso3_source", "name_norm", "Subnat"]],
        left_on=["iso3", "name_norm"], right_on=["iso3_source", "name_norm"], how="left",
    )
    gid1_rows = []
    gid1_map: dict[str, str] = {}
    gid1_ambiguous: dict[str, list[str]] = {}
    gid1_no_match: set[str] = set()
    for _, grp in joined.groupby("gid1", sort=False):
        cand = grp.dropna(subset=["adm1_geo_id"]).drop_duplicates("adm1_geo_id")
        ids = cand["adm1_geo_id"].astype(str).tolist()
        names = cand["Subnat"].astype(str).tolist()
        if len(ids) == 1:
            status = "matched_1to1_exact_iso3_name"
            gid1_map[grp.iloc[0]["gid1"]] = ids[0]
        elif len(ids) > 1:
            status = "ambiguous_multiple_adm1_candidates"
            gid1_ambiguous[grp.iloc[0]["gid1"]] = ids
        else:
            status = "no_exact_name_match_in_main_adm1"
            gid1_no_match.add(grp.iloc[0]["gid1"])
        gid1_rows.append({
            "iso3": grp.iloc[0]["iso3"],
            "gid1": grp.iloc[0]["gid1"],
            "gadm_name_1": grp.iloc[0]["NAME_1"],
            "gadm_name_0": grp.iloc[0]["NAME_0"],
            "adm1_geo_id": "|".join(ids) if ids else "",
            "adm1_geo_name": "|".join(names) if names else "",
            "candidate_count": len(ids),
            "match_status": status,
            "evidence_source": "gadm_level1_gdp_pc.xlsx[gadm_level1_meta] + tabulated_adm1_gdp_perCapita.csv",
        })
    adm1_crosswalk = pd.DataFrame(gid1_rows)

    # If one ADM1 numeric unit were claimed by multiple GID_1, those would also be many-to-one; detect it.
    id_to_gids: dict[str, list[str]] = {}
    for gid, aid in gid1_map.items():
        id_to_gids.setdefault(aid, []).append(gid)
    for aid, gids in id_to_gids.items():
        if len(gids) > 1:
            for gid in gids:
                gid1_map.pop(gid, None)
                gid1_ambiguous[gid] = [aid]

    # Country -> number of main ADM1 candidates (numeric or GID1 placeholder)
    adm1_country_counts = a1s.groupby("iso3_source")["adm1_geo_id"].nunique().to_dict()
    placeholder_country_counts = gid1_placeholders.groupby("iso3")["geo_id"].nunique().to_dict()

    rows = []
    a2_true = a2[a2["_lvl"] == 2].copy()
    for _, r in a2_true.iterrows():
        gid2 = str(r["GID_2"]).strip()
        ctype = r["_ctype"]
        raw, raw_method = raw_parent_gid(gid2, ctype)
        iso_src = str(r["iso3"]).strip() if pd.notna(r["iso3"]) else ""
        n_adm1_country = int(adm1_country_counts.get(iso_src, 0)) + int(placeholder_country_counts.get(iso_src, 0))

        parent_id = ""
        parent_name = ""
        status = ""
        evidence = ""
        detail = ""
        if not raw:
            status = "raw_parent_not_derivable_from_gid2"
            evidence = "GID_2 string has no standard 3-letter country prefix / recognized parent pattern"
            detail = f"GID_2={gid2}; geo_code_type={ctype}"
        elif raw in direct_placeholder_map:
            parent_id = raw
            parent_name = direct_placeholder_map[raw]
            status = "matched_direct_adm1_gid1_placeholder"
            evidence = "tabulated_adm2_gdp_perCapita.csv GID_1 placeholder row (level 1 in main table)"
            detail = f"parent_id_raw={raw} equals main ADM1 GID1 geo_id"
        elif raw in gid1_ambiguous:
            status = "ambiguous_multiple_adm1_candidates"
            evidence = "gadm_level1_gdp_pc.xlsx exact name matched multiple main ADM1 rows"
            detail = f"GID_1={raw}; candidate_adm1_geo_ids={'|'.join(gid1_ambiguous[raw])}"
        elif raw in gid1_map:
            parent_id = gid1_map[raw]
            # get matched main name/GID_1 from the crosswalk
            xr = adm1_crosswalk[adm1_crosswalk["gid1"] == raw].iloc[0]
            parent_name = str(xr["adm1_geo_name"])
            status = "matched_1to1_exact_iso3_name"
            evidence = "gadm_level1_gdp_pc.xlsx[gadm_level1_meta] + tabulated_adm1_gdp_perCapita.csv exact iso3+name"
            detail = f"GID_1={raw}; NAME_1={xr['gadm_name_1']}; adm1_geo_id={parent_id}; adm1_name={parent_name}"
        elif n_adm1_country == 0:
            status = "no_adm1_units_in_main_for_country"
            evidence = "no numeric or GID1-placeholder ADM1 rows in main table for this iso3_source"
            detail = f"iso3_source={iso_src}; GID_1={raw}"
        elif raw in gid1_no_match:
            status = "author_gid1_found_but_no_exact_name_match_in_main_adm1"
            evidence = "GID_1 exists in gadm_level1_gdp_pc.xlsx but its exact NAME_1 has no main ADM1 row"
            detail = f"GID_1={raw}"
        else:
            status = "raw_parent_gid1_not_in_author_adm1_workbook"
            evidence = "GID_1 not present in gadm_level1_gdp_pc.xlsx[gadm_level1_meta]"
            detail = f"GID_1={raw}"

        rows.append({
            "adm2_geo_id": gid2,
            "adm2_geo_name": str(r["NAME_2"]) if pd.notna(r["NAME_2"]) else "",
            "iso3_source": iso_src,
            "geo_code_type": ctype,
            "parent_id_raw": raw,
            "parent_id_raw_method": raw_method,
            "parent_id": parent_id,
            "parent_geo_name": parent_name,
            "match_status": status,
            "evidence_source": evidence,
            "evidence_detail": detail,
            "in_clean": bool(any(pd.notna(r[c]) for c in year_cols)),
        })
    xw = pd.DataFrame(rows)

    xw.to_csv(out_dir / "adm2_parent_crosswalk.csv", index=False, encoding="utf-8")
    adm1_crosswalk.to_csv(out_dir / "adm1_gid1_crosswalk.csv", index=False, encoding="utf-8")

    def summarize(df: pd.DataFrame) -> dict:
        return {
            "units": int(len(df)),
            "matched_units": int((df["parent_id"] != "").sum()),
            "unmatched_units": int((df["parent_id"] == "").sum()),
            "by_status": {str(k): int(v) for k, v in df["match_status"].value_counts().sort_index().items()},
        }

    summary = {
        "evidence_note": "All inputs are from the Kummu v4 Zenodo release / already-acquired code_input_data.zip members; no new external source was used.",
        "matching_rule": "Unicode NFC + whitespace normalization, then exact iso3 + name equality; only 1:1 matches get a parent_id.",
        "adm1_gid1_crosswalk": {
            "author_workbook_rows": int(len(w)),
            "matched_1to1": int((adm1_crosswalk["match_status"] == "matched_1to1_exact_iso3_name").sum()),
            "ambiguous": int((adm1_crosswalk["match_status"] == "ambiguous_multiple_adm1_candidates").sum()),
            "no_exact_name_match": int((adm1_crosswalk["match_status"] == "no_exact_name_match_in_main_adm1").sum()),
            "main_numeric_adm1_units_total": int(a1s["adm1_geo_id"].nunique()),
            "main_numeric_adm1_units_with_any_author_gid1_match": int(a1s["adm1_geo_id"].isin(set(gid1_map.values()) | {x for v in gid1_ambiguous.values() for x in v}).sum()),
        },
        "adm2_crosswalk_all_structural": summarize(xw),
        "adm2_crosswalk_in_clean": summarize(xw[xw["in_clean"]]),
        "unmatched_examples_by_status": {
            st: xw.loc[(xw["match_status"] == st) & (xw["parent_id"] == ""), ["adm2_geo_id", "iso3_source", "parent_id_raw"]].head(5).to_dict("records")
            for st in sorted(xw.loc[xw["parent_id"] == "", "match_status"].unique())
        },
    }
    (out_dir / "parent_crosswalk_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
