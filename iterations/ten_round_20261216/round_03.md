# Round 03 — subnational data collection: US BEA and Kenya KNBS

Date: 2026-12-16. All outputs are new internal candidates in the separate internal iteration-collection extension; frozen v2 and `v0.1.0` are unchanged.

## Newly built candidates

### United States: BEA CAGDP1 state and county GDP

- Official batch ZIP `https://apps.bea.gov/regional/zip/CAGDP1.zip`, downloaded 2026-12-16; archived SHA-256 `d11d1d42…acbae9`; 2,000,541 bytes. BEA FAQ 147 states the data are in the public domain unless otherwise stated and a citation is appreciated.
- Parsed `CAGDP1__ALL_AREAS_2001_2025.csv` inside the ZIP as data only (CP1252 text; ZIP member `(NA)` cells recorded as missing).
- Candidate `bea_cagdp1_admin_gdp_total.parquet`: **158,184 rows**, **51 state/DC geographies (level 1)** and **3,127 county-equivalent GeoFIPS (level 2)**, years **2001–2025**, two price bases (current USD thousand; real chained 2017 USD thousand), both total GDP. `status=official_estimate`; 0 duplicate keys, 0 null values; 716 `(NA)` cells omitted; line 2 quantity index excluded because it is not an amount.
- Raw CAGDP2 detailed-industry ZIP archived as reference only (SHA-256 `d7972231…`), not converted because detailed NAICS mapping and suppressions need separate review.
- Caveats recorded in metadata: Connecticut has 8 legacy counties through 2023 and 9 planning regions from 2024, so do not sum across boundary vintages; 3,127 source county codes are not the commonly cited 3,143 county total; no Puerto Rico.
- Existing frozen v2 had 7 level-2 strict countries; this is a separate US candidate source to be evaluated in coverage delta, not merged automatically.

### Kenya: KNBS Gross County Product via HDX

- Three KNBS XLSX files (HDX package `license_id=cc-by`), archived with resource URLs and SHA-256 in `kenya_knbs/metadata.json`.
- `kenya_knbs_county_gcp_total.parquet`: **282 rows** — 47 counties × 2013–2017 current-price GCP plus 47 counties × 2017 constant-price total; KSh million; integer county codes 1–47; 0 duplicate keys.
- `kenya_knbs_county_gcp_activities_2017.parquet`: **1,692 rows** — 47 counties × 2 price bases × **18** canonical activity categories; source hyphen line-break spellings normalised, raw labels preserved.
- Measure is stored as **GCP**, not GDP: county GVA-type components sum to GCP; taxes less subsidies on products are separate national items (the workbook gives county GCP total, product taxes and national GDP). Never sum county GCP directly to national GDP without a bridge.
- Component sums differ from printed total by at most 3 KSh million due to rounding; no values changed. County-name spacing variants between tables are reconciled by county code, with raw names preserved.

## Validation and tests

- Every input copied into new raw directories with hash verification; no third-party executable code was run or imported.
- Candidate files read back from Parquet: BEA 158,184 rows, 51 level-1 and 3,127 level-2 geographies, 2025 has values for all 51 states and 3,115 counties; Kenya 282 total rows, 47 counties, 1,692 activity rows, 18 canonical labels, 0 duplicate keys.
- Both candidates remain outside frozen v2 and outside the published release. Need future integration QA, source registry and licence documentation before any distribution.

## Remaining work sent to later rounds

- Match missing county-equivalent coverage, handle Connecticut transition notes in any longitudinal use, and decide whether to convert CAGDP2 detail after NAICS-to-broad-sector review (round 04/06).
- Do not mistake Eurostat `metroreg` or Japanese designated cities for NUTS/ADM units; keep them in a separate statistical geography class if added.
- Thailand 77-province bulk download and licence clarification remain open; only one verified sample exists.
