# Download and verification / 下载与校验

`metadata/distribution.csv` is authoritative for the listed assets. Check its asset rows and checksums before downloading; the source inventory is not a download list. The repository `ruiduobao/Global-RDB-GDP` is public; downloading the public release requires no authentication.

## Using the downloader

Run from the repository root with Python 3.9 or newer:

```text
python -I tools/download.py --output downloads
python -I tools/download.py --output downloads --asset wdi.parquet
python -I tools/download.py --output downloads --verify-only
```

The built-in target is `ruiduobao/Global-RDB-GDP` at tag `v0.2.0`; pass `--repo OWNER/REPO --tag TAG` to override them. `--asset` can be repeated. The direct downloader uses HTTPS, validates manifest asset names, byte sizes and SHA-256 digests, writes to a temporary file, and replaces a destination only after checks pass. ZIP archives are checked against `metadata/members.csv`; ZIPs are never extracted automatically. Each approved clean Parquet table and each approved standalone summary/coverage CSV is a separate direct attachment.

## Public repository

The repository is public, so the direct HTTPS downloader works without authentication and without GitHub CLI. Optional GitHub CLI equivalents (run from the repository root) are:

```text
gh release download v0.2.0 --repo ruiduobao/Global-RDB-GDP --dir downloads
python -I tools/download.py --repo ruiduobao/Global-RDB-GDP --tag v0.2.0 --output downloads --verify-only
```

To fetch or verify one direct attachment, pass its actual manifest asset name:

```text
gh release download v0.2.0 --repo ruiduobao/Global-RDB-GDP --dir downloads --pattern wdi.parquet
python -I tools/download.py --repo ruiduobao/Global-RDB-GDP --tag v0.2.0 --output downloads --verify-only --asset wdi.parquet
```

`--verify-only` performs no network access. It checks local file size and SHA-256, and for ZIP assets checks every member against `metadata/members.csv` (or `--members`) and cross-checks that table with the per-member rows in `metadata/distribution.csv`. It verifies bytes against the supplied manifests, not the manifests' authenticity or the files' rights status.

## Release versions

- **`v0.2.0` is the latest data release.** It carries 33 release assets = 26 direct clean tables + 7 raw ZIP archives, 55 rows in `metadata/distribution.csv` (one row per attachment/member mapping) and 29 rows in `metadata/members.csv`. Its release policy has 99 rows: 55 allow and 44 hold.
- **`v0.1.0` is superseded and retained only as a historical version.** The fixed-2000-boundary PURR candidate in `v0.1.0` contained district-name-derived alias overlaps; `v0.2.0` withdraws that old normalization candidate and publishes the corrected PURR v2 table instead, so historical `v0.1.0` is no longer recommended for new work. `v0.2.0` is published under its own tag and never overwrites, edits or deletes `v0.1.0` or its assets.

## Additional materials

These materials are listed in the local distribution manifest for `v0.2.0`. The seven raw ZIP archives remain the same original archives as before; the new data in this release adds no extra raw ZIP archive (`raw_WDI_b99d117232.zip`, `raw_EUROSTAT_NA_3b63363609.zip`, `raw_EUROSTAT_REGIONAL_36c07fd8eb.zip`, `raw_DOSE_V2_18_b4d8b3efdd.zip`, `raw_KUMMU_2025_18429133_aee4262fd1.zip`, `raw_PURR_IDN_PDRB_TOTAL_1e8d15e6a0.zip` and `raw_COLL_DIVIPOLA_GDX_W37W_d52b061a7e.zip`, the DIVIPOLA directory ZIP). `national_gaps` is not publicly released because its reuse licence is not cleared / remains restricted; it stays internal only.

- `gsm_gdp_data_output.csv` is a format conversion of the complete `data_output` worksheet (86,650 data rows × 53 columns) from the GSM-GDP workbook to UTF-8 CSV. It excludes the workbook container, document properties and other sheets, including `variable_dictionary`. Preserve observed, predicted and filled labels and cite the dataset and conversion.
- `raw_subset_adb_only.csv` is a 77-row selection retaining the original 15 columns, not a complete source file. `clean_subset_adb_only.csv` and `clean_subset_adb_only.parquet` contain the corresponding standardized records. The separate `raw_subset_index.csv` identifies source files and row positions for these 77 rows and contains no economic amounts. All 77 are estimates, including one provisional estimate; 28 other rows with third-party footnote concerns were excluded. Cite Asian Development Bank: Key Indicators Database Online (`https://kidb.adb.org`), accessed 2026-12-15; retain the acknowledgement requirement in any sublicence, the terms URL `https://kidb.adb.org/terms`, and do not imply endorsement or use the ADB logo without permission.
- **PURR v2 (Indonesia, corrected fixed-boundary candidate):** `idn_purr_pdrb_total_2000bounds_candidate_v2.csv` and `.parquet` contain 23,691 rows, down from 23,742 after isolating and quarantining 51 ambiguous same-year alias-overlap rows (11 district-years across four overlapping `bps_code` groups `1304`, `2102`, `7103`, `7602`). Non-quarantined values are unchanged, no duplicate `bps_code×year×sector×price×unit` or `geo_id×year×sector×price×unit` keys remain, and all retained flags are preserved. The old un-repaired fixed-boundary normalization candidate published in `v0.1.0` is withdrawn and not recommended; the corrected v2 direct tables replace it in `v0.2.0`. The native-boundary candidate files are unchanged. Cite the PURR dataset and BPS sources below.
- **US BEA CAGDP1 state and county GDP totals:** `us_bea_cagdp1_admin_gdp_total.csv` and `.parquet` contain 158,184 rows covering 51 state/DC entities and 3,127 county-equivalent GeoFIPS entries (3,178 geographies), 2001–2025. They provide current-dollar and chained 2017 USD official estimates (`status=official_estimate`; BEA `CAGDP1`); the quantity index (line 2) is excluded and 716 `(NA)` cells remain as missing. Connecticut legacy counties (through 2023) and planning regions (from 2024) must not be summed across definitions; Puerto Rico is not included. BEA information is public domain unless stated otherwise; citation is appreciated. These official estimates are not integrated into the frozen formal v2 and must not be added to DOSE/OECD US rows.
- **Kenya KNBS Gross County Product (GCP):** `ke_knbs_county_gcp_total.csv`/`.parquet` contain 282 rows for 47 counties (2013–2017 current-price totals plus 2017 constant-price total), and `ke_knbs_county_gcp_activities_2017.csv`/`.parquet` contain 1,692 rows for 47 counties × 2 price bases × 18 native activity categories. The unit is KSh million; printed component sums may differ from printed totals by up to 3 million KSh due to rounding and values are unaltered. GCP is a Gross County Product / county GVA-type measure and is not GDP at market prices: national taxes less subsidies on products are separate and are not allocated, so do not sum county GCP to national GDP without an explicit bridge. Distributed by KNBS via HDX under CC BY (accessed 2026-12-16); retain attribution. This candidate is not integrated into the frozen formal v2.
- The DIVIPOLA municipality directory is a separate ZIP containing only the unmodified JSON response (1,122 records), with no management metadata or municipal economic values. Attribute DANE and Portal de Datos Abiertos, dataset `gdxc-w37w`: reference date 2024-12-30, resource update 2025-01-24, view modification 2026-09-24, accessed 2026-12-15. Retain CC BY-SA 4.0 and state that the file is unchanged. The directory alone does not establish historical administrative status.

The DOSE/GSM economy-key table is a separate derived product from the GSM worksheet conversion. It removes or blanks GADM lookup-derived information, sets `level=-1`, and retains the observed/predicted/filled status; see `DATA_LICENSES.md`. The existing Eurostat direct assets are `eurostat_na.parquet`, `eurostat_regional_gdp.parquet` and `eurostat_regional_gva.parquet`; their original inputs are in `raw_EUROSTAT_NA_3b63363609.zip` and `raw_EUROSTAT_REGIONAL_36c07fd8eb.zip`. Kosovo (XK) data in the national and regional GVA products are for non-commercial reuse only without Eurostat permission; retain attribution, access date, change disclosure and disclaimer.

## Restoring raw inputs

A raw archive stores original source files as-is in a ZIP (原样整理), at their panel-relative paths under the original source directory structure. After obtaining the archive and reviewed manifests, restore it into a new or empty directory:

```text
python -I tools/restore.py --archive downloads/raw_WDI_b99d117232.zip --manifest metadata/distribution.csv --members metadata/members.csv --output restored
```

The restore tool verifies the archive checksum, enumerates every member against the member table, rejects unsafe paths, links, duplicates and extra members, checks each member's size and SHA-256, and refuses a non-empty destination.

## PURR Indonesia citations and BPS publication table

The Indonesia PURR assets are the two original replication-output CSVs inside the raw ZIP (`panel_pdrb_total_2000bounds.csv` and `panel_pdrb_total_native.csv`), the corrected fixed-boundary direct tables (`idn_purr_pdrb_total_2000bounds_candidate_v2.csv/.parquet`, 23,691 rows after quarantining 51 alias-overlap rows) and the two native-boundary candidate direct tables (`idn_purr_pdrb_total_native_candidate.csv/.parquet`). The old `v0.1.0` fixed-boundary candidate is historical only and is not distributed in `v0.2.0`. Cite the dataset as:

- Johan, N., & Hillberry, R. (2026). *Subnational GDP for Indonesia: A District-Level Panel, 1996-2025* (v1.0) [Data set]. Purdue University Research Repository. `https://doi.org/10.4231/FWEQ-VE94`. PURR deposit licence: CC BY 4.0 (`https://creativecommons.org/licenses/by/4.0/legalcode`).
- BPS Terms of Use clause 13 requires per-publication citation (title, author where applicable, access date, and a direct `bps.go.id` link). The 21 source files map to 11 distinct archival BPS publications. All 11 citations, with BPS-Statistics Indonesia as institutional author, are transcribed in [indonesia-sources.md](indonesia-sources.md) from the PURR data guide, **Appendix A2, Table 4**; Tables 2–3 map source files to publications.
- No BPS or Purdue endorsement is implied. The 2000-boundary and native tables are not interchangeable; retain price/base-year/provisional/pre-split/oil flags. Do not redistribute the PURR bundle ZIP, PDFs, scripts or rejected-row sidecar.

## Per-file fields and review

`metadata/distribution.csv` records each attachment/member's asset name, kind, byte size, SHA-256, relative path, original byte size and SHA-256, source ID, scope, licence, official licence URL, source URL, attribution, version, change/derivation description and member count. A direct table has one row with a non-empty `cleaning_changes` description. For a raw ZIP, rows for the same asset share the outer byte size and SHA-256, while member fields and provenance describe each member; `metadata/members.csv` consolidates the audited member paths, original sizes, original digests and provenance.

Before an asset is listed, the packaging workflow checks rights separately from technical content. Technical screening of raw and standalone XLSX/OOXML and UTF-8 text looks for blocking risks such as macros, external links, embedded objects/media, private paths, personal identifiers, credentials, unsafe archive members, DTDs, and oversized or malformed parts. Passing technical screening cannot prove the absence of all personal or confidential information, and it does not grant permission to redistribute. Direct tables also require an explicit change/derivation description.

See `DATA_LICENSES.md` for source-specific conditions. No project-level open-source licence is added by these distribution files.
