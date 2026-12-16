# Field dictionary / 字段字典

This guide describes the clean tables and repository metadata. Schemas differ by source; [metadata/tables.csv](../metadata/tables.csv) and each source's field notes are authoritative for available columns. A column name does not remove the need to check `measure`, `price`, `unit`, `status`, `level` and source-specific flags.

## 1. Common clean-table fields

| Field | Meaning | Interpretation |
|---|---|---|
| `source` | Source/compiler name | Distinguishes source rows; a single parquet can contain more than one `source`. |
| `geo_id` | Source geography code | String; namespace, code length and boundary vintage matter. |
| `geo_name` | Source geography name | Display label, not a stable key. |
| `iso3` | Country/economy reference | May be empty, a working code or a source-specific historical mapping; not proof of sovereignty or whole-country scope. |
| `level` | Evidenced geographic level | `0` confirmed country/economy; `1`–`3` supported subnational levels; `-1` unconfirmed/statistical/special. Keep `native_level` and evidence. |
| `parent_id` | Parent identifier | Usually source parent or country anchor, but semantics differ by source; may be blank when evidence is missing or refer to a code outside the table. |
| `year` | Reference year | Not publication year; check actual table coverage. |
| `sector` | Industry total/detail | `TOTAL`, canonical `A`/`I`/`S`, or native code such as `ISIC_*`, `NACE_*`, `BTE`, `GTI`. Use with `measure` and sector scheme. |
| `measure` | Economic indicator | `GDP`, `GVA`, `GDP_PC`, `GVA_PC`, `GDP_PW`, source-specific ratios. `_PC` is per person; `_PW` is per worker. |
| `price` | Valuation basis | Current, constant with reference year, PPP, previous-year prices or unspecified. Never equate price bases. |
| `unit` | Currency, scale and denominator | Examples: `USD_billion_current`, `LCU_million_current`, `intl$_constant_2021`, `EUR_million_current`, `USD PPP million`. Check factor and price. |
| `value` | Numeric value | Finite value in stated unit/price; published zeros and negatives are retained where flagged. Missing usually means no row, not zero. |
| `status` | Provenance/quality status | Source-specific vocabulary; compiled, reported, derived, estimated, filled, backcast and projection differ. |

## 2. Frequently used optional fields

| Field(s) | Meaning and source scope |
|---|---|
| `native_level`, `geo_level_evidence`, `geo_type`, `geo_version`, `native_level_code` | Original territorial hierarchy and classification evidence; availability varies. |
| `entity_key` | Integrated audit entity key; distinct from source clean `geo_id`. |
| `sector_scheme`, `sector_native`, `native_sector_code`, `sector_name`, `sector_group`, `sector_role`, `sector_is_detail`, `sector_additive_standard` | Original sector code/name and role. Native detail and derived canonical groups may coexist. |
| `sector_components`, `derivation`, `derived_formula`, `derived_components`, `is_derived`, `is_canonical_sector`, `sector_triplet_complete` | Derivation formula and completeness flags where populated. An empty optional flag in another source is not automatically false. |
| `obs_status_native`, `raw_status`, `status_basis`, `status_is_inferred`, `status_inherited`, `is_estimate`, `is_forecast`, `is_backcast`, `component_proxy_allowed` | Native status and how a status or derived row was inferred/inherited; names vary by source. |
| `flag_estimate`, `flag_preliminary`, `flag_provisional`, `flag_special_geography`, `flag_classification_overlap`, `flag_availability`, `flag_statistical_discrepancy` | CEPALSTAT row/year note flags; they qualify the value but do not replace it. |
| `raw_value`, `raw_unit`, `raw_to_value_multiplier`, `unit_mult_raw` | Original value/unit and conversion scale where retained. DOSE's inferred Kyrgyzstan multiplier and offsetting status are under review; do not treat as source-documented. |
| `price_ref_year`, `currency`, `scale`, `base_year`, `methodology_base` | Price bases and currency/scale; ARDECO constant prices refer to 2020, IBGE bases change between 2009 and 2010. |
| `additivity_status` | Eurostat/UNSD national-table additivity flag; chain-linked derived sums are not additive component proxies. |
| `shared_upstream_eurostat`, `upstream_block`, `upstream_source`, `source_version`, `source_updated`, `source_note` | Provenance and vintage; a provider field is not a row-level independent observation. |
| `redistribution`, `license_status` | Source rights metadata where present; inclusion does not clear public redistribution. |
| `model_prediction_used`, `gsm_source_flag`, `value_observed`, `value_predicted`, `value_filled` | GSM observation vs model fill fields. |
| `flag_series_break`, `flag_gva_not_published`, `flag_special_geo` | Municipal candidate flags: base break, genuinely unpublished GVA, special geographic units. |
| `quality_flag`, `flag_unconfirmed_geo`, `isolated_reason` | Candidate/audit flags where present; preserve them rather than dropping rows silently. |

For exact source-specific column spellings, keep each source's schema notes alongside the data. Do not assume every table has 50 columns or the same optional columns.

## 3. Source identifiers used in metadata

These are not clean-data fields; they are keys in [metadata/sources.csv](../metadata/sources.csv), [metadata/tables.csv](../metadata/tables.csv), [metadata/coverage.csv](../metadata/coverage.csv), [metadata/release_policy.csv](../metadata/release_policy.csv), [metadata/distribution.csv](../metadata/distribution.csv), [metadata/members.csv](../metadata/members.csv) and [metadata/upstream_edges.csv](../metadata/upstream_edges.csv).

### sources.csv
`source_id` is unique. `citation_key` is the citation label used in docs. `citation`, `title`, `provider`, `version`, `source_years`, `official_url`, `doi`, `access_date`, `source_kind`, `data_scope`, `version_note`, `evidence_basis`, `license_status`, `rights_url`, `redistribution_status`, `clean_tables` and `record_note` document the source. Blank DOI, URL or access date means not established in the snapshot; it is not evidence that none exists. A DOI may identify an article or a related deposit rather than the data; read `version_note` and `record_note`.

### tables.csv
One row per clean table: `table_id`, file basename, `snapshot_path` (relative path within the archived clean-data snapshot), title, citation keys, source IDs, citation, DOI and scope, other IDs, official URLs, observed year range, levels, `geo_level_note`, rows, `measure_counts`, `status_counts`, zero/negative value counts, `forecast_rule`, `overlap_edge_ids`, `overlap_note`, `evidence_basis`, rights status/URL, and coverage file. `status_counts` and `measure_counts` use `name:count` semicolon pairs. `observed_year_min`/`observed_year_max` are inclusive; discrete years are in `coverage.csv`. The `doi` field can include more than one semicolon-separated DOI; `doi_scope` states what they identify. This catalog file describes the 16 reference tables, including restricted/full versions (for example GADM-parent Kummu, full GEDA, full KIDB); it is **not** a downloadability list. Rights status here is table/catalog-level and does not override file-specific [release_policy.csv](../metadata/release_policy.csv).

### coverage.csv
One row per `(table_id, source)` present in the clean `source` column. `rows`, `year_min`, `year_max`, `year_count`, `years_present` (semicolon-separated actual years), `levels`, `measures`, `statuses`, `zero_value_rows` and `negative_value_rows` are measured from the archived clean parquet. Here `source` is the parquet's `source` value, which may differ from `source_id` (for example `RDB_GDP_CN` vs `CN_INTERNAL_PANELS`, `kummu2026` vs `KUMMU_2025_18429133`). Coverage is not data availability: a covered source, level or year may be restricted, on hold, or absent from the release manifest. The separate project coverage flag export likewise records presence flags only.

### release_policy.csv
Public-safe snapshot of the file-level rights decisions: `release_item_id`, `relative_path`, `path_prefix`, `decision`, `source_id`, `scope`, `license`, `license_url`, `source_url`, `version`, `attribution`, `original_sha256`, `original_bytes`, `note`. It contains both `allow` and `hold` decisions; only `allow` rows are eligible for packaging. `scope` may distinguish `raw`, `clean_table`, `derived_clean_table`, `format_converted_raw` (for example GSM XLSX→CSV), `project_generated_material` and other reviewed classes; scope does not change the data licence. `path_prefix` is used where an exact source filename is represented only in the manifest (the GSM workbook). An eligible item is still not downloadable until its actual attachment appears in `distribution.csv`. Policy `source_id` may be a group alias (`WDI`, `EUROSTAT_NA`, `DOSE_GSM_PANEL`, `GSM_GDP_V1_0_CSV`, `PURR_IDN_PDRB_TOTAL`, `PROJECT_COVERAGE_FLAGS`) resolved by the verifier. The machine-readable member map is [metadata/source_id_resolution.json](../metadata/source_id_resolution.json); `GROUP_CODE` is the project-code key and is also listed there. These umbrella keys are not additional upstream sources and do not change the 66-row `sources.csv` registry.

### distribution.csv and members.csv
`distribution.csv` is the actual release manifest consumed by the downloader. One clean asset has exactly one row; one raw ZIP attachment has one row per member, all sharing the same outer `asset`, `kind=raw`, `bytes`, `sha256` and `member_count`, while each row records its own `relative_path`, `original_bytes`, `original_sha256`, `source_id`, `scope`, `license`, `license_url`, `source_url`, `attribution` and `version`. `cleaning_changes` is required and non-empty for clean tables and must be empty for raw members. `members.csv` has `asset`, `member_path`, `member_bytes`, `member_sha256`, `source_id`, `scope`, `license`, `license_url`, `source_url`, `attribution`, `version` and must match each raw manifest row. An asset may have multiple raw member rows; distinct attachment count and member record count are different. Only rows in `distribution.csv` with matching actual release attachments are downloadable.

### upstream_edges.csv
`edge_id`, `from_source_id`, `to_source_id`, `relation`, `evidence`, `confidence`, `from_tables`, `to_tables`. The `relation` name defines the direction (for example supersession, input, overlap or reference). `confidence` is a working evidence assessment, not a statistical probability; absence of an edge is not proof of independence.

## 4. Zero and missing values

A clean `value==0` row is a numeric zero present in the source. Missing values are generally no row. Formal QA independently flags 36,839 amount rows as `zero_value_review` (GDP 479; GVA 36,360); those include source zeros and placeholder-like zeros that should not be used as reported amounts. The per-table `zero_value_rows` count in `tables.csv` and `coverage.csv` is a raw measured `value==0` count across all rows. It should not be substituted for the formal QA zero-review count or interpreted as missing data. Consult provider notes for special-area zeros, unpublished values, or structural placeholders.

## 5. Measure and status semantics checked by the verifier

Amount and model/industry rows are not interchangeable. The verifier rejects (in optional real-data checks and in synthetic negative tests) cases where a non-GEDA GDP amount is attached to a non-`TOTAL` industry sector, a GEDA GDP row has an unexpected non-`ID*` sector, or a GSM-GDP/Kummu per-capita/model row is represented as a GDP amount. It also checks that IMF 2025/2026 rows are not labelled compiled/reported, and ARDECO 2025–2026/1992–1999 rows retain forecast/estimate or backcast status. Industry GVA is not GDP total, and model-filled values are not observations.
