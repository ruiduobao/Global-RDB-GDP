# Reproduction / 复现说明

## 1. Six original research clean tables and the release set / 六张原始研究清洗表与发布版

This document covers the offline reproduction of six **original research clean tables** and clarifies what the Release actually carries: four full tables with the same content as four of those research tables, plus two reduced derived tables (62 and 30 columns). It is not a one-command rebuild of the whole project. No raw inputs, downloaded archives or derived clean tables are distributed in this repository. Use a working directory `WORK` outside the repository; scripts reject a working directory inside the repository and never write to a research source directory.

本说明对应六张**原始研究清洗表**的复现，并清楚区分 Release 实际发布内容：四张与原始研究清洗表内容相同的完整表，加上两张精简派生表（62 列与 30 列）。本说明不声称完整一键重建，也不在仓库内分发原始文件或结果。工作目录必须在仓库外。

### 1.1 Six original research clean tables / 六张原始研究清洗表

| Source pipeline | Original research clean table | Rows | Columns | Release counterpart |
|---|---|---:|---:|---|
| `01_national` | `01_national/clean/wdi.parquet` | 102,403 | 50 | `wdi.parquet` (same content) |
| `01_national` | `01_national/clean/eurostat_na.parquet` | 85,439 | 50 | `eurostat_na.parquet` (same content) |
| `02_dose` | `02_dose/clean/dose_gsm_gdp_panel.parquet` | 1,083,436 | 61 | `dose_gsm_economy.parquet` (62-column reduced export) |
| `03_kummu` | `03_kummu/clean/kummu_2026_admin_gdp_pc.parquet` | 1,645,875 | 34 | `kummu_admin_gdp_pc.parquet` (30-column reduced export) |
| `04_eurostat` | `04_eurostat/clean/eurostat_gdp_long.parquet` | 296,322 | 39 | `eurostat_regional_gdp.parquet` (same content, attachment renamed) |
| `04_eurostat` | `04_eurostat/clean/eurostat_gva_long.parquet` | 1,470,548 | 39 | `eurostat_regional_gva.parquet` (same content, attachment renamed) |

All six original research tables were rebuilt offline in isolated working copies from archived public source snapshots. The comparator checked: unique seven-column key (`source, geo_id, year, sector, measure, price, unit`), equal row/key alignment, exact equality of the original `value`, every remaining field, schema order, and dtypes. Every table passed with **0 key mismatches, 0 value mismatches, 0 field mismatches, 0 dtype differences**. Data-free tests: **32 passed** (see section 6). This is stronger than a row-count check and does not use approximate matching.

六张原始研究清洗表均已在隔离副本中用归档的公开来源快照离线重建，并按七键、原值和全部其余字段逐项比较，全部精确一致；测试不依赖网络或数据。

### 1.2 What the Release actually carries: 4 + 2 / Release 实际发布：四张完整表与两张精简版

Authoritative attachment names, sizes, hashes and paths are the actual rows in `metadata/distribution.csv`; `metadata/release_policy.csv` records rights decisions separately.

**A. Four full clean tables with the same content as four original research tables / 四张与原始研究表内容相同的完整清洗表:**

| Release attachment | Same content as original research table | Rows | Columns |
|---|---|---:|---:|
| `wdi.parquet` | `01_national/clean/wdi.parquet` | 102,403 | 50 |
| `eurostat_na.parquet` | `01_national/clean/eurostat_na.parquet` | 85,439 | 50 |
| `eurostat_regional_gdp.parquet` | `04_eurostat/clean/eurostat_gdp_long.parquet` | 296,322 | 39 |
| `eurostat_regional_gva.parquet` | `04_eurostat/clean/eurostat_gva_long.parquet` | 1,470,548 | 39 |

The manifest records the same bytes/SHA-256 before and after packaging for these four (`sha256` equals `original_sha256`); the two regional files are renamed only in the release attachment name. They are not the two reduced exports.

**B. Two reduced derived tables (not the full 61/34-column research tables) / 两张精简派生表（不是原始 61/34 列全表）:**

| Release attachment | Derived from original research table | Rows | Columns | Reduction |
|---|---|---:|---:|---|
| `dose_gsm_economy.parquet` | `02_dose/clean/dose_gsm_gdp_panel.parquet` (61 columns) | 1,083,436 | 62 | Economy-key-only export: GADM-derived names/levels/evidence and GSM name fields blanked; `level=-1`; `geo_confirmation_status` added; values/status retained. The full mixed/GADM table is not distributed. |
| `kummu_admin_gdp_pc.parquet` | `03_kummu/clean/kummu_2026_admin_gdp_pc.parquet` (34 columns) | 1,645,875 | 30 | `parent_id` blanked in standard position; `parent_id_method`, `parent_id_raw`, `parent_id_reason`, `parent_id_source` dropped; all other fields/values retained. The restricted GADM workbook is not distributed. |

Thus the six original research tables and the six Release clean attachments are related but not identical sets: 4 full same-content attachments + 2 reduced exports (62/30 columns).

### 1.3 Offline reproduction entry points after obtaining attachments / 取得附件后的纯离线入口

**Four full tables / 四张完整表:** use the four-table offline entry [docs/from-archives.md](from-archives.md). It covers `wdi.parquet`, `eurostat_na.parquet`, `eurostat_regional_gdp.parquet` and `eurostat_regional_gva.parquet`, using the local raw release ZIP attachments and the manifests (`metadata/distribution.csv`, `metadata/members.csv`); no upstream network is needed once those attachments are local.

**Two reduced tables using only local attachments / 另两张精简表仅用附件:** place the downloaded release files under `ATTACH/` and run from a clone of this repository. `tools/restore.py` verifies the archive against the local manifests and writes the original panel-relative member paths under the fresh output directory. The commands below make **no network, upstream, intranet or token calls**; they only read local attachments, repository code and local manifests.

1. DOSE/GSM 62-column table — requires local `ATTACH/raw_DOSE_V2_18_b4d8b3efdd.zip` (raw DOSE v2.18 attachment) and the reviewed format-converted economic attachment `ATTACH/gsm_gdp_data_output.csv` (SHA-256 `9e520e7c233b511baccf524d020aac8fc4623f3033807476c34f5aafaa219d5b`; confirm its actual row in `metadata/distribution.csv` for your release package). No original workbook, GADM archive or upstream call is used:

```sh
mkdir -p ../c02_out
python -I tools/restore.py \
  --archive ATTACH/raw_DOSE_V2_18_b4d8b3efdd.zip \
  --manifest metadata/distribution.csv --members metadata/members.csv \
  --output ../c02_out/RESTORED_DOSE
# Actual restored path:
# ../c02_out/RESTORED_DOSE/02_dose/downloads/dose_v2.18_csv/DOSE_V2.18.csv
mkdir -p ../c02_out/WORK/02_dose/downloads/dose_v2.18_csv ../c02_out/WORK/02_dose/downloads/gsm_economy_csv ../c02_out/OUT_GSM
cp ../c02_out/RESTORED_DOSE/02_dose/downloads/dose_v2.18_csv/DOSE_V2.18.csv ../c02_out/WORK/02_dose/downloads/dose_v2.18_csv/DOSE_V2.18.csv
cp ATTACH/gsm_gdp_data_output.csv ../c02_out/WORK/02_dose/downloads/gsm_economy_csv/gsm_gdp_data_output.csv
python -I -B pipeline/dose_gsm/export_shareable.py \
  --base ../c02_out/WORK/02_dose \
  --output ../c02_out/OUT_GSM/dose_gsm_economy.parquet \
  --manifest ../c02_out/OUT_GSM/dose_gsm_economy_manifest.json
```

Actual output path: `../c02_out/OUT_GSM/dose_gsm_economy.parquet` (plus `../c02_out/OUT_GSM/dose_gsm_economy_manifest.json`). If a trusted reference main table is also available locally, append `--verify-main ARCHIVE/02_dose/clean/dose_gsm_gdp_panel.parquet`.

2. Kummu 30-column table — requires only local `ATTACH/raw_KUMMU_2025_18429133_aee4262fd1.zip` (raw Kummu v4 attachment). The fresh restore creates exactly these four CSV paths:

```text
../c02_out/RESTORED_KUMMU/03_kummu/downloads/z18429133_tabulated_adm0_gdp_perCapita/tabulated_adm0_gdp_perCapita.csv
../c02_out/RESTORED_KUMMU/03_kummu/downloads/z18429133_tabulated_adm1_gdp_perCapita/tabulated_adm1_gdp_perCapita.csv
../c02_out/RESTORED_KUMMU/03_kummu/downloads/z18429133_tabulated_adm2_gdp_perCapita/tabulated_adm2_gdp_perCapita.csv
../c02_out/RESTORED_KUMMU/03_kummu/downloads/z18429133_adm1_metaData/adm1_metaData.csv
```

Run:

```sh
python -I tools/restore.py \
  --archive ATTACH/raw_KUMMU_2025_18429133_aee4262fd1.zip \
  --manifest metadata/distribution.csv --members metadata/members.csv \
  --output ../c02_out/RESTORED_KUMMU
mkdir -p ../c02_out/OUT_KUMMU
python -I -B pipeline/kummu/build_kummu_no_parent.py \
  --base ../c02_out/RESTORED_KUMMU/03_kummu \
  --output ../c02_out/OUT_KUMMU/kummu_admin_gdp_pc.parquet \
  --manifest ../c02_out/OUT_KUMMU/kummu_admin_gdp_pc_manifest.json
```

Actual output path: `../c02_out/OUT_KUMMU/kummu_admin_gdp_pc.parquet` (plus `../c02_out/OUT_KUMMU/kummu_admin_gdp_pc_manifest.json`). If the Release attachment `ATTACH/kummu_admin_gdp_pc.parquet` is present, append `--verify-reference ATTACH/kummu_admin_gdp_pc.parquet`. The build uses only the four restored CSVs and never reads a GADM workbook, parent crosswalk or DOSE auxiliary member.

**Attachment acquisition / 附件获取授权:** if the GitHub repository/release is private, downloading these attachments first requires an authorized GitHub account with repository access (see `docs/downloads.md` for authenticated CLI download and offline `--verify-only` verification). That is a separate acquisition step: once `ATTACH/*` is local, every restore/rebuild command above is pure offline and needs no GitHub account, token, upstream provider access or intranet connection. Do not substitute an unreviewed workbook for the GSM CSV or use the held parent/GADM inputs.

## 2. Environment / 环境

Install the declared dependencies in a Python environment (for example a virtual environment):

```sh
python -m pip install -r requirements.txt
```

`requirements.txt` is a single file with clearly marked sections: build/runtime packages (`numpy`, `pandas`, `pyarrow`, `requests`, `pycountry`, `openpyxl`, `lxml`, `pyshp`), the legacy `.xls` reader `xlrd` (optional only if you do not use `.xls` inputs; used by GEDA workbooks), and the test tool `pytest` (needed only for tests). Installing the file installs all three groups, so a clean clone can run both the tests and the builders; a runtime-only user may omit the test section, and a CSV-only user may omit `xlrd`. `pyshp` is required for reading the GADM attribute DBF, and `openpyxl`/`lxml` for workbooks and the M49 reference table. The GID attribute extraction step additionally needs a `bsdtar`-compatible `tar` with RAR support (on Windows the system `tar.exe` is detected via `SystemRoot`; the `TAR` environment variable can override the path). The package works on a clean clone with no data; only the rebuild commands need inputs.

No CI, GitHub Actions, tokens, API keys or credentials are configured or needed. All commands use `python -I -B`; downloaded code is never imported or executed.

## 3. Working inputs and clean rebuild / 工作目录与离线重建

Keep this repository as the code root. Create one isolated working directory per pipeline, for example `WORK/01_national`, `WORK/02_dose`, `WORK/03_kummu`, `WORK/04_eurostat`. The builders read inputs and write outputs only under the `--base` directory passed to them.

### 3.1 Inputs obtained by the user from official providers

The repository intentionally contains no input files. Each downloader verifies an archived snapshot:

- National (20 files): `downloads/REF_UNSD_M49/overview.html`, `downloads/WDI_WBC/data.json`, 16 `downloads/WDI_<indicator>/data.json` files, `downloads/EUROSTAT_nama_10_a10/data.json`, `downloads/EUROSTAT_nama_10_gdp/data.json`. The 16 WDI codes are defined in `pipeline/national/build_clean.py` (`WDI_SPEC`).
- DOSE/GSM: `downloads/dose_v2.18_csv/DOSE_V2.18.csv`, the official GSM-GDP workbook in `downloads/gsm_v1.0_xlsx/` (official filename as served by Zenodo), `downloads/gsm_gid_shapfile_rar/GID_shapfile.rar`, plus the two Zenodo record metadata files. The downloader creates/checks the exact filenames; no model code, sample document or PDF is fetched.
- Kummu: four standalone CSV assets under `downloads/z18429133_*`: `tabulated_adm0_gdp_perCapita.csv`, `tabulated_adm1_gdp_perCapita.csv`, `tabulated_adm2_gdp_perCapita.csv`, `adm1_metaData.csv`. They are independently available from the record and usable on their own; they are not supplied in this repository. The parent-crosswalk evidence additionally requires the upstream archive member `gadm_level1_gdp_pc.xlsx` (extracted path `extracted/code_input_data/data_in/gadm_level1_gdp_pc.xlsx`) and the auxiliary `DOSE_V2.11.csv` member (`extracted/code_input_data/data_in/data_update_nov2025/DOSE_V2.11.csv`). The workbook was found to contain 3 `externalLinks` parts and external-relationship entries; it is **not** treated as an approved raw attachment and must be fetched by the user from the upstream record, with its external relationships inspected, before use. The four CSVs remain usable even if you choose not to use that workbook; the parent crosswalk cannot be regenerated without upstream input evidence.
- Regional Eurostat: `data/raw/nama_10r_3gdp/data.json`, `data/raw/nama_10r_3gva/data.json`, and the matching `metadata/source_manifest.json` containing their SHA-256 digests.

If official files are already archived by the user, copy them into the work directory preserving these relative paths; do not point a build at research source files. The downloaders reuse and verify already placed files when present. The categories of originals, bundled attachments and working snapshots are distinguished in section 5.

### 3.2 Acquisition commands / 下载命令

These commands make real HTTPS requests to the listed public endpoints, check dimensions/JSON and size/hash/MD5, refuse non-empty destination folders, and write into `WORK`. The 01 and 04 downloaders pin archived SHA-256 digests; 02 and 03 pin Zenodo size/MD5 (03 also verifies ZIP member CRC32 during extraction). A changed live vintage fails verification instead of silently changing the clean tables.

```sh
python -I -B pipeline/national/download_national.py --base WORK/01_national

python -I -B pipeline/dose_gsm/download_sources.py --base WORK/02_dose

python -I -B pipeline/kummu/download_kummu.py --base WORK/03_kummu
python -I -B pipeline/kummu/fetch_zenodo_zip_members.py \
  --record-json WORK/03_kummu/downloads/zenodo_18429133_full.json \
  --zip-url https://zenodo.org/api/records/18429133/files/code_input_data.zip/content \
  --downloads-dir WORK/03_kummu/downloads \
  --select data_update_nov2025/DOSE_V2.11.csv gadm_level1_gdp_pc.xlsx
python -I -B pipeline/kummu/extract_zenodo_zip_members.py \
  --downloads-dir WORK/03_kummu/downloads \
  --extracted-dir WORK/03_kummu/extracted

python -I -B pipeline/eurostat_regional/download_eurostat.py --base WORK/04_eurostat
```

The Kummu ZIP step downloads only selected compressed members using HTTP Range; it does not fetch the full 1.1 GB archive. It is only an acquisition helper for upstream members that the user chooses to retrieve; `gadm_level1_gdp_pc.xlsx` remains an upstream workbook with external links/relationships and is not supplied as a raw attachment, so inspect it first or supply the four standalone CSVs for the core observations. The GSM RAR step downloads the official archive because the GADM 3.6 attribute registry is embedded there; only the DBF/PRJ/CPG attributes are extracted locally.

### 3.3 Clean commands / 清洗命令

```sh
python -I -B pipeline/national/build_clean.py --base WORK/01_national

python -I -B pipeline/dose_gsm/build_gid_lookup.py --base WORK/02_dose
python -I -B pipeline/dose_gsm/build_panel.py --base WORK/02_dose

python -I -B pipeline/kummu/build_parent_crosswalk.py --base WORK/03_kummu
python -I -B pipeline/kummu/build_kummu_clean.py --base WORK/03_kummu

python -I -B pipeline/eurostat_regional/build_clean.py --base WORK/04_eurostat
```

Outputs are written under `WORK/<pipeline>/clean/` (plus auxiliary, audit, metadata or validation files produced by each builder). The 01 national builder writes `clean/wdi.parquet` and `clean/eurostat_na.parquet`; the 02 builder writes one combined DOSE/GSM panel; the 03 builder writes the Kummu main table and its separate DOSE v2.11 auxiliary view; the 04 builder writes regional GDP and GVA clean tables. The builders preserve the documented transformations: finite-value filtering, derived GVA sector arithmetic with flags, DOSE unit-normalisation and accounting-residual flags, derived sector amounts, model-filled versus observed GSM rows, and Kummu parent-key and downscaling metadata. No new economic method is introduced by this port.

### 3.4 GADM-free economy export / 无 GADM 经济表

`pipeline/dose_gsm/export_shareable.py` builds a separate economy-only variant from an isolated directory containing `downloads/dose_v2.18_csv/DOSE_V2.18.csv` and either the delivered economic CSV at `downloads/gsm_economy_csv/gsm_gdp_data_output.csv` (preferred) or the official GSM workbook under `downloads/gsm_v1.0_xlsx/`. It does not read `GID_shapfile.rar`, `extracted/gid_lookup.csv` or any other GADM-derived dictionary, and it does not modify the main DOSE/GSM panel:

```sh
python -I -B pipeline/dose_gsm/export_shareable.py \
  --base WORK/02_dose_economy \
  --output SHAREABLE/dose_gsm_economy.parquet \
  --manifest SHAREABLE/dose_gsm_economy_manifest.json \
  --verify-main ARCHIVE/02_dose/clean/dose_gsm_gdp_panel.parquet
```

The output preserves source-native statistical keys (`geo_id`, `parent_id`, `native_iso3`, `iso3`) and every economic/status field. All rows have `level=-1` and `geo_confirmation_status=unconfirmed_geography_source_statistical_keys_only`; `gadm_name`, `native_level` and `geo_level_evidence` are blank for every row. DOSE `geo_name`, `geo_name_source` and `parent_name` retain the raw DOSE `region`/`country` fields; GSM `geo_name`, `geo_name_source` and `parent_name` are blank because the GSM workbook provides no original names. The exporter records input/output SHA-256, row counts, columns and optional main-table verification in the manifest. The validated export has 1,083,436 rows and 62 columns (DOSE 736,836; GSM 346,600), with 0 seven-key, value, status or other shared-field mismatches against the main panel; the main panel is untouched. This path can be run on a user's machine without any GADM archive or private GID lookup.

### 3.5 Kummu no-parent-mapping export / Kummu 去父级映射导出

`pipeline/kummu/export_no_parent.py` converts an existing clean table to the no-parent-mapping release: `parent_id` remains in the standard 13-column prefix but is set to an empty string for every row; `parent_id_method`, `parent_id_raw`, `parent_id_reason` and `parent_id_source` are dropped; every other column, value and row is preserved. `pipeline/kummu/build_kummu_no_parent.py` rebuilds the same specification using only the four standalone Kummu v4 CSV assets (ADM0, ADM1, ADM2 and ADM1 metadata), without reading the restricted GADM workbook, parent crosswalk or DOSE auxiliary member. Both support a manifest and exact comparison against a reference release table:

```sh
python -I -B pipeline/kummu/export_no_parent.py \
  --source-main ARCHIVE/03_kummu/clean/kummu_2026_admin_gdp_pc.parquet \
  --output SHAREABLE/kummu_v4_admin_gdp_pc_no_gadm_parent.parquet \
  --manifest SHAREABLE/kummu_v4_from_main_manifest.json \
  --verify-reference REFERENCE/kummu_v4_admin_gdp_pc_no_gadm_parent.parquet

python -I -B pipeline/kummu/build_kummu_no_parent.py \
  --base WORK/03_kummu_four_csv_only \
  --output SHAREABLE/kummu_v4_from_csv.parquet \
  --manifest SHAREABLE/kummu_v4_from_csv_manifest.json \
  --verify-reference REFERENCE/kummu_v4_admin_gdp_pc_no_gadm_parent.parquet
```

The four-CSV base layout is `downloads/z18429133_tabulated_adm{0,1,2}_gdp_perCapita/tabulated_adm{0,1,2}_gdp_perCapita.csv` plus `downloads/z18429133_adm1_metaData/adm1_metaData.csv`. The validated export has 1,645,875 rows and 30 columns; all other values/fields are unchanged, and both the main-table-derived and four-CSV-derived exports match the release reference table exactly (SHA-256 `f030daefa47bf4c42f6d2a2a163dd69a18c58dac63c7ccab3d78d0835a92bbb6` for the byte-identical export). This path does not require the restricted workbook or any parent dictionary on the user's machine.

### 3.6 GSM economic worksheet CSV / GSM 经济工作表 CSV

The original GSM-GDP workbook is provided only by its upstream Zenodo record and is not circulated as a release attachment. Its `docProps/core.xml` contains editor properties, `docProps/custom.xml` exists, and the uncompressed economic worksheet part (`xl/worksheets/sheet1.xml`, about 161 MB) exceeds the packaging threshold; other path-like package properties were also flagged in audit. The earlier `sanitize_xlsx_core.py` helper only removes `creator`/`lastModifiedBy` elements from `docProps/core.xml`; it does **not** guarantee removal of other private, path or custom workbook properties and is therefore a local diagnostic only, not a distribution path or a packaging-gate exception.

The preferred exchange input is a complete CSV conversion of the economic worksheet `data_output`, produced by `pipeline/dose_gsm/export_gsm_csv.py`:

```sh
python -I -B pipeline/dose_gsm/export_gsm_csv.py \
  --input GSM_ORIGINAL.xlsx \
  --output SEND/gsm_gdp_data_output.csv \
  --report SEND/gsm_gdp_data_output_report.json
```

**Format-change disclosure:** this is a format conversion from XLSX to UTF-8 CSV, not a byte-identical workbook copy. It exports only the `data_output` worksheet, complete with its header and all 86,650 data rows × 53 columns; it excludes every workbook container part, including `docProps/core.xml`, `docProps/app.xml`, `docProps/custom.xml`, styles, themes, relationships and the other worksheet (`variable_dictionary`). Formatting, formulas, hyperlinks, macros and all document metadata are not carried. Missing cells become empty CSV fields; strings such as `NA` remain strings (loaded with `keep_default_na=False, na_values=[""]`); finite floats use Python shortest round-trip representation; the reader is the documented `load_gsm_economy_csv` (`dtype GID_0/GID_1=str`, `float_precision="round_trip"`). The tool fails closed on formulas, non-finite numbers, empty-string cells, dates or unsupported cell types.

The validated CSV has 86,650 data rows + header, 53 columns, 44,652,827 bytes, and SHA-256 `9e520e7c233b511baccf524d020aac8fc4623f3033807476c34f5aafaa219d5b`; original workbook input SHA-256 is `8481a01cb5663c9f02123a244796867ad8a5deada7c7b315946e0153ec1a2103`. CSV round-trip against the original worksheet gives 0 dtype differences, 0 value mismatches and 0 null mismatches. Rebuilding from this CSV reproduces the original main panel exactly (1,083,436 rows; 61 columns; 0 value/field/dtype differences across all 54 compared fields using the seven-key alignment) and, with only DOSE `DOSE_V2.18.csv` plus this CSV and no workbook/GADM dictionary, reproduces the approved shareable table byte-for-byte (SHA-256 `1195e60f90fb36586907281a647491780f7ab55bc04cd4b85a92ad46e472e2fd`). Offline verification records are delivered as `gsm_gdp_data_output_report.json` (CSV conversion/round-trip) and `rebuild_verification.json` (main and shareable rebuild checks).

The complete local-attachment sequence for this table, including `tools/restore.py` for the raw DOSE ZIP, actual restored CSV path, staging paths and actual output paths (`OUT_GSM/dose_gsm_economy.parquet` and manifest), is in section 1.3. `pipeline/dose_gsm/export_shareable.py` prefers `downloads/gsm_economy_csv/gsm_gdp_data_output.csv` and never requires the original workbook when that CSV is present; it does not need GADM or a private GID lookup. If a trusted main reference panel is available locally, pass `--verify-main` to compare seven-key alignment, `value`, `status` and all shared non-geography fields.

## 4. Exact comparison with reference clean tables / 与参考清洗表逐项比较

`pipeline/compare_clean.py` performs the comparison: it requires the seven-column key to be unique, sorts by that key, verifies key/row alignment, compares `value` with exact equality, compares every other field (NaN equals NaN), and reports schema/dtype differences. It never modifies either parquet. Run it with `ARCHIVE` pointing to a trusted user-supplied directory containing the six reference clean files in the same relative layout (`01_national/clean/...`, `02_dose/clean/...`, `03_kummu/clean/...`, `04_eurostat/clean/...`):

```sh
python -I -B pipeline/compare_clean.py --reference ARCHIVE/01_national/clean/wdi.parquet --actual WORK/01_national/clean/wdi.parquet --report WORK/reports/01_wdi.json
python -I -B pipeline/compare_clean.py --reference ARCHIVE/01_national/clean/eurostat_na.parquet --actual WORK/01_national/clean/eurostat_na.parquet --report WORK/reports/01_eurostat_na.json
python -I -B pipeline/compare_clean.py --reference ARCHIVE/02_dose/clean/dose_gsm_gdp_panel.parquet --actual WORK/02_dose/clean/dose_gsm_gdp_panel.parquet --report WORK/reports/02_dose_gsm.json
python -I -B pipeline/compare_clean.py --reference ARCHIVE/03_kummu/clean/kummu_2026_admin_gdp_pc.parquet --actual WORK/03_kummu/clean/kummu_2026_admin_gdp_pc.parquet --report WORK/reports/03_kummu.json
python -I -B pipeline/compare_clean.py --reference ARCHIVE/04_eurostat/clean/eurostat_gdp_long.parquet --actual WORK/04_eurostat/clean/eurostat_gdp_long.parquet --report WORK/reports/04_eurostat_gdp.json
python -I -B pipeline/compare_clean.py --reference ARCHIVE/04_eurostat/clean/eurostat_gva_long.parquet --actual WORK/04_eurostat/clean/eurostat_gva_long.parquet --report WORK/reports/04_eurostat_gva.json
```

Exit status is 0 only when the table matches. The six-table validation recorded for this release: all six exit 0 with the counts in section 1. Exact comparison requires matching archived source vintages; a later live vintage or a different software stack can fail hash or source checks and is not expected to reproduce historical values byte-for-byte. Reference clean tables supplied through `ARCHIVE` are not part of the repository.

## 5. Sources, checks, access and licences / 来源、校验、取得方式与授权

| Input | Public source | Integrity check | Access / licence notes |
|---|---|---|---|
| WDI indicators + country directory | `https://api.worldbank.org/v2/` (World Bank WDI API, `source=2`) | archived SHA-256 and byte size pinned in `download_national.py` | Public download; World Bank-produced open data are CC BY 4.0 subject to the World Bank Terms of Use / Open Data additional terms. No token needed. |
| Eurostat national accounts / regional GDP and GVA | `https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/<dataset>` | archived SHA-256 pinned for 01 and 04; JSON-stat dimensions validated | Statistical data and metadata are reusable under the Eurostat reuse policy with source acknowledgement; website content has its own CC BY 4.0 terms. See 5.1. No token needed. |
| UNSD M49 reference page | `https://unstats.un.org/unsd/methodology/m49/overview/` | archived SHA-256 pinned in `download_national.py` | Public UN page used only for ISO mapping; UN Terms of Use apply. Obtain from UN if redistributing. |
| DOSE v2.18 | `https://doi.org/10.5281/zenodo.24525752` (record `24525752`) | byte size and MD5 pinned in `download_sources.py`; SHA-256 recorded after download | Public Zenodo record; deposit licence indicated as CC-BY-4.0, attribution required. Verify the record and embedded components yourself. |
| GSM-GDP v1.0 and GADM attribute archive | `https://doi.org/10.5281/zenodo.25039427` (record `25039427`) | byte size and MD5 pinned; archive attributes verified before extraction | GSM record terms apply; the original workbook is upstream-only and not a circulating attachment. The attached `gsm_gdp_data_output.csv` is a format-converted economic worksheet without workbook metadata (see 3.6). The embedded GADM 3.6 attributes have a separate no-redistribution restriction. See 5.1 and 5.2. |
| Kummu v4 tables + upstream ZIP members | `https://doi.org/10.5281/zenodo.18429133` (record `18429133`) | CSV MD5 and Zenodo checksums in `download_kummu.py`; ZIP member size, CRC32 and SHA-256 in the fetch/extract scripts | Four CSVs are standalone public record assets; deposit licence indicated as CC-BY-4.0, attribution required. `gadm_level1_gdp_pc.xlsx` is an upstream ZIP workbook with external links/relationships, fetched by the user only from upstream and not treated as an approved raw attachment; bundled `DOSE_V2.11.csv` is an auxiliary upstream attachment. See 5.1 and 5.2. |

### 5.1 Rights distinctions / 许可与再分发区别

- **Eurostat statistical data vs website content.** Eurostat's statistical data, metadata and dissemination tools are reusable for commercial and non-commercial purposes under the Eurostat reuse policy, provided the source is acknowledged; individual product copyright notices can impose additional conditions. Editorial content on the Eurostat website is separately licensed CC BY 4.0 (attribution, indicate changes), with possible third-party or personal-data rights. The website-content CC BY licence is not a blanket replacement for the statistical-data reuse policy or dataset-specific notices. Check the product notice and acknowledge Eurostat.
- **World Bank additional terms.** For World Bank-produced open datasets the default CC BY 4.0 licence does not stand alone: the World Bank Open Data terms add mandatory attribution as specified in the dataset metadata, a requirement not to imply World Bank endorsement and not to use Bank names/logos without consent, and a dispute-resolution mechanism. Some content may belong to third parties and require separate permission; dataset-specific licence metadata takes precedence. Verify the exact dataset terms and do not treat CC BY as removing these additional conditions.
- **GADM redistribution is prohibited without permission.** GADM's licence allows academic and other non-commercial use but prohibits redistribution and commercial use without prior permission, with country-specific exceptions (for example Austria uses a different licence). The GSM archive's `GID_shapfile.rar` contains GADM-derived level-1 attributes; that restriction applies independently of the GSM/CC-BY notice. Do not publish or redistribute the RAR, extracted DBF/PRJ/CPG attributes, or a generated GID lookup without checking GADM's terms and obtaining permission where required. The portable code only fetches the archive from its provider and extracts attributes into the user's private `WORK`.
- **Third-party inputs must be obtained by the user.** All raw tables, API snapshots, archive members, mapping workbooks and geospatial attributes remain the property of their providers and are subject to their own access, attribution, commercial-use and redistribution rules. This repository grants no licence or permission of its own. No provider needs a token for these public endpoints, but access does not imply redistribution rights. If a licence is unclear or requires authorization, obtain it from the provider; otherwise distribute only the transformation code and your own compliant outputs.

### 5.2 Unshipped originals, bundled attachments and working snapshots / 未发原件、已打包附件与工作快照

- **Unshipped originals / 未发原件:** no source original, API response, raw table, downloaded archive, clean output or reference clean table is included in this repository. This covers WDI JSON/WBC/M49 HTML, Eurostat JSON-stat, DOSE CSV/PDFs, GSM workbook, GADM RAR, Kummu CSVs and reference Parquet files. The repository contains code, checksums and reviewed text/rule tables only.
- **Upstream-bundled attachments / 已打包附件:** some required inputs are members of provider archives rather than separate standalone downloads. Kummu `code_input_data.zip` contains `DOSE_V2.11.csv` (an auxiliary upstream view, not the v2.18 clean DOSE panel; fetched only into `WORK` and never committed) and `gadm_level1_gdp_pc.xlsx`. The workbook contains 3 `externalLinks` parts and external relationships; it is not accepted as a raw attachment or distributed here, and must be obtained by the user from the upstream record and inspected before use. The four Kummu CSVs are standalone assets and remain usable by themselves. GSM `GID_shapfile.rar` contains GADM attributes; it is fetched/extracted only into `WORK`, verified, and never committed. Incoming archive terms and embedded third-party rights continue to apply to every upstream member.
- **Working snapshots / 工作快照:** the pinned SHA-256/MD5 values describe one archived provider vintage used for the recorded six-table verification (working snapshot checksums recorded 2026-12-15; WDI `lastupdated` 2026-11-11, Eurostat `updated` 2026-12-09, plus the stated DOSE/GSM/Kummu releases). A working snapshot lives only in the user's `WORK` and is not distributed. A fresh run against a changed upstream vintage is expected to fail pinned checks; reproduce historical values only with a matching archived vintage. `ARCHIVE` reference tables are likewise user-supplied working snapshots, not repository contents.

## 6. Data-free tests / 无数据测试

Run in a clean clone after installing dependencies:

```sh
python -I -B -m unittest discover -s tests/pipeline -v
python -I -B -m pytest tests/pipeline -q
```

The suite (32 tests, no data or network) covers:

- JSON-stat decoding of value-bearing and status-only regional cells; geo classification and status flags; repository-as-workdir rejection.
- Comparator positive and negative cases: changed value, changed field, changed key, duplicate key, missing column.
- Acquisition guards: pinned public URL/hash shapes, corrupt national snapshot rejection, wrong DOSE size/MD5 rejection, repository-as-workdir rejection.
- Repository hygiene: the five reviewed integration rule CSVs and six exact reviewed root metadata CSVs are explicitly allowed, arbitrary other CSVs and data formats remain blocked under the global `*.csv`/binary rules, and every other review-required exclusion (private folders, keys, tokens, caches, logs) remains in place; LF rules in `.gitattributes`.
- Shareable economy export: `strip_gadm_geography` clears GADM-derived fields and forces `level=-1`; the verifier rejects changed value, status or key; the module has no GID lookup call. The real export/verification is exercised in the documented isolated run.
- Kummu no-parent export: parent_id blanking, dropping the four parent metadata columns, preservation of all other columns/dtypes/values, and exact-reference mismatch rejection.
- GSM economic worksheet CSV export: complete-sheet round-trip equality, `NA` string versus missing preservation, rejection of unsupported cells/missing sheets, reader parity with `build_panel`, absence of workbook metadata in CSV/reports, and explicit negative tests rejecting changed prediction precision and changed missingness.
- Diagnostic workbook core sanitizer (not a release path): only `creator`/`lastModifiedBy` removal, other core property preservation, non-core byte identity, entry order, absent-file/invalid-XML/overwrite failures, and absence of metadata values from reports.
- The same unit tests can be launched with pytest from the single requirements file; `xlrd` is declared for legacy `.xls` reading in the broader source scripts even though the six-table smoke tests do not open `.xls`.

The real offline rebuild and comparison are separate from these unit tests and require the archived inputs described above. No CI is configured.

## 7. Repository hygiene and scope limits / 仓库卫生与范围

`.gitignore` excludes raw/downloaded data, clean outputs, local work directories, caches, archives, spreadsheets, private folders, keys, tokens, logs and typical local configuration. Global `*.csv` excludes arbitrary CSV data; only the seven exact reviewed root metadata files (`metadata/coverage.csv`, `metadata/distribution.csv`, `metadata/members.csv`, `metadata/release_policy.csv`, `metadata/sources.csv`, `metadata/tables.csv`, `metadata/upstream_edges.csv`) and the five exact files `pipeline/integration/rules/entity_catalog_schema.csv`, `pipeline/integration/rules/field_dictionary.csv`, `pipeline/integration/rules/level_cautions.csv`, `pipeline/integration/rules/license_policy.csv`, `pipeline/integration/rules/source_priority.csv` are exempted, with no directory-wide or wildcard CSV exception. `.gitattributes` enforces LF for source code, documentation and text metadata and marks binary data formats. The repository contains no original author code, downloaded archives, research papers, logs, internal endpoints or absolute local paths in the six-table code and documentation. Source code remains in `pipeline/`, tests in `tests/pipeline/`, dependency pins in `requirements.txt`, and these instructions in `docs/reproduce.md`.

Other sources, the integrated release, coverage and distribution pipelines are outside this work package and are not claimed to be ported or verified here.
