# ADB-only KIDB subset: portable validation and reproduction / ADB-only 子集便携校验与复现

## 1. Scope and attachments

This page documents the portable validation/reproduction logic in [`pipeline/adb_subset/adb_subset.py`](../pipeline/adb_subset/adb_subset.py) and its tests in [`tests/adb_subset/`](../tests/adb_subset/).

The public attachments are expected under `ASSETS/`:

- `ASSETS/raw_subset_adb_only.csv` — **original-column extract**: 77 qualifying rows, only the 15 original KIDB SDMX columns. It is **not** a complete original KIDB CSV and contains no `source_file` or `source_row` columns.
- `ASSETS/clean_subset_adb_only.csv` — standard 34-column cleaned subset (77 rows).
- `ASSETS/clean_subset_adb_only.parquet` — same cleaned subset in Parquet, used for consistency checks.

Optional attachment, only if separately provided:

- `ASSETS/raw_subset_index.csv` — row-index map for exact `source_file` / `source_row` validation and reproduction.

The 77 rows are selected from the 105 KIDB records whose `DATA_SOURCE` is `Asian Development Bank`:

- included 77: `AFG` 30 (`GDP` 10, `GVA` 10, `GDP_PC` 10), `MYA` 24 (`GDP_PC`), `TKM` 16 (`GDP_PC`), `PLW` 6 (`GDP_PC`), `TAJ` 1 (`GDP_PC`);
- excluded 28: `PHI` 26 GVA rows (footnote references the *National Accounts of the Philippines* series) and `PNG` 2 rows (GDP_PC footnote names the Department of Treasury/National Budget Volume/NSO; GVA same economy-year with an empty footnote is rejected indirectly as unknown);
- all other KIDB providers (the remaining 19,756 clean-table rows) are outside this subset.

The portable logic does **not** require the complete KIDB source, other third-party data, the full clean table, or network access. It validates the 77-row raw extract and optionally compares it with the standard clean CSV. It never uses a cleaned value to infer an expected raw value.

## 2. Screening basis: provider, terms and footnotes

Terms evidence: ADB KIDB Terms of Use, official URL <https://kidb.adb.org/terms>, accessed **2026-12-15**.

Key clauses used:

1. Permission subject to exception: *"Unless otherwise indicated, all data and metadata provided in ADB's Key Indicators Database System (KIDB) Online may be copied, downloaded, distributed, adapted, duplicated, linked, displayed or included in other products for commercial and noncommercial purposes at no cost."*
2. Third-party exception: *"However, sections of the KIDB may link to or contain content which may originate from third parties and use of this content may be subject to different copyright and terms of use. Users who wish to use content from third-party providers should refer to the source material for the relevant terms of use before such use."*
3. Attribution format: *"Asian Development Bank: Key Indicators Database Online (https://kidb.adb.org). Accessed on [insert date of access]."*
4. Sub-licence acknowledgement and no-endorsement/logo clauses are checked by the optional terms helper when the caller supplies a local terms snapshot; no terms file is required for attachment validation.

Implemented screening rules (constants in `adb_subset.py`):

- **Provider flag**: `DATA_SOURCE` must equal `Asian Development Bank` exactly (after trimming surrounding whitespace). If changed in raw, reject with `PROVIDER_NOT_ALLOWED`; if clean `data_source`/`source` is changed, reject with `PROVIDER_FLAG_MISMATCH`.
- **Dataflow/indicator**: `DATAFLOW` must be `ADB:DF_NA(1.0)`; `INDICATOR` must map to `NGDP_XDC→GDP`, `NGDPVA_XDC→GVA`, `NGDPPC_XDC→GDP_PC`.
- **Economy allowlist**: only the five allowed economies (`AFG`, `MYA`, `PLW`, `TAJ`, `TKM`) are accepted; any other/unknown economy is rejected (`ECONOMY_NOT_VETTED`). This plus the footnote rules excludes `PHI`, `PNG` and any unknown party.
- **Direct third-party footnote**: reject if `FOOTNOTE` matches any rule, including:
  - `National Accounts of the Philippines` (PHI);
  - `Department of Treasury` (PNG);
  - `National Budget Volume` (PNG);
  - `NSO` (PNG);
  - `data are taken from` (PNG);
  - generic `third-party` wording.
- **Indirect same-economy/year warning**: if any row in a `(ECONOMY_CODE, TIME_PERIOD)` group has a direct third-party footnote, every other row in that group is rejected with `THIRD_PARTY_INDIRECT_SAME_ECONOMY_YEAR`, even when its own footnote is empty. This excludes PNG 2025 GVA alongside PNG 2025 GDP_PC. The rule also applies to an allowed economy if its sibling has a third-party marker (covered in synthetic tests).
- **Units/multipliers/years**: `UNIT` must be a 3-letter code; `UNIT_MULT` in `{0,3,6,9,12}`; `OBS_VALUE` finite and positive; `TIME_PERIOD` integer in 1992–2026; `OBS_STATUS` in `{A,B,P}`.
- **No restricted dictionary**: the screened dictionaries were searched for `restricted|confidential|not for redistribution|do not redistribute|embargo` with zero hits; the portable module keeps this policy constant without bundling any dictionary data.

## 3. Clean keys, status, multiplier and value validation

Forward rules implemented in `reproduce_clean_rows()` (raw → clean, never clean → raw):

| Clean field | Rule from raw / policy |
|---|---|
| `source` | `kidb` |
| `geo_id` | `ECONOMY_CODE` |
| `geo_name`, `iso3` | static allowed reference table: `AFG→Afghanistan/AFG`, `MYA→Myanmar/MMR`, `PLW→Palau/PLW`, `TAJ→Tajikistan/TJK`, `TKM→Turkmenistan/TKM` |
| `level`, `parent_id`, `ancestor_id`, `native_level`, `geo_type`, `is_aggregate`, `is_component` | `0`, `""`, `""`, `country/economy`, `country`, `0`, `0` |
| `year` | integer `TIME_PERIOD` |
| `sector`, `price` | `TOTAL`, `current` |
| `measure` | indicator mapping above |
| `unit`, `unit_mult_raw` | raw `UNIT`, raw `UNIT_MULT` |
| `value` | forward computed `float(OBS_VALUE) * 10**UNIT_MULT` for reproduction; validation also checks exact `Decimal(OBS_VALUE) * 10**UNIT_MULT` within relative `1e-12` |
| `status` | `estimate_provisional` when provider is ADB and raw `OBS_STATUS=P`, else `estimate_adb` |
| `redistribution` | `permitted_with_attribution` (ADB-only subset) |
| `obs_status_raw`, `data_source`, `footnote`, `methodology`, `ref_year`, `base_year` | copied raw fields |
| `source_file` | derived from indicator (`raw/kidb_<INDICATOR>/<INDICATOR>.csv`) |
| `source_row` | only from optional raw index CSV; blank and skipped when no index is supplied |

Key matching is `(geo_id, year, measure)`. Validation rejects duplicate clean keys, missing keys, extra keys, and any field mismatch. Values are checked row by row, so swapping amounts between two rows is rejected even when their sum is unchanged. For the 77-row attachments: 76 values equal the exact Decimal product and 1 (PLW 2020 GDP_PC) differs only by binary float rounding within tolerance (`max_rel_diff_decimal ≈ 6.8e-17`); forward binary-float scaling matches all 77 clean values.

`MYA→MMR` and `TAJ→TJK` are checked in the synthetic tests and against the 77-row attachments: all 24 `MYA` rows have `geo_name=Myanmar`, `iso3=MMR`; the single `TAJ` row has `geo_name=Tajikistan`, `iso3=TJK`.

## 4. Commands using real attachments

Commands below use paths relative to the repository root while reading attachments from `ASSETS/` (or explicit paths via `--raw`, `--clean`, `--parquet`). To run from an external directory that contains `ASSETS/`, invoke the same scripts by their repository path/absolute path.

### 4.1 Validate the two CSV attachments without an index

```bash
python -I -X utf8 pipeline/adb_subset/adb_subset.py \
  --raw ASSETS/raw_subset_adb_only.csv \
  --clean ASSETS/clean_subset_adb_only.csv
```

This validates all 33 clean columns derivable from the raw columns (everything except `source_row`). On the 77-row attachments it reports `passed: true`, `errors: 0`, `raw_rows: 77`, `accepted: 77`, `reproduced_rows: 77`, `clean_rows_checked: 77`.

### 4.2 Validate and reproduce with the optional index

If `ASSETS/raw_subset_index.csv` is available, add it to validate and reconstruct `source_row` exactly:

```bash
python -I -X utf8 pipeline/adb_subset/adb_subset.py \
  --raw ASSETS/raw_subset_adb_only.csv \
  --clean ASSETS/clean_subset_adb_only.csv \
  --raw-index ASSETS/raw_subset_index.csv
```

With the index, all 34 clean columns (including `source_row`) are checked and reproduced.

### 4.3 Write a reproduced clean CSV or JSON report

```bash
python -I -X utf8 pipeline/adb_subset/adb_subset.py \
  --raw ASSETS/raw_subset_adb_only.csv \
  --clean ASSETS/clean_subset_adb_only.csv \
  --write-clean reproduced_clean.csv \
  --report validation_report.json
```

Add `--raw-index ASSETS/raw_subset_index.csv` to the command when the optional index is available. `--write-clean` and `--report` write only to the paths supplied by the caller; the input attachments are read-only. An optional `--terms PATH` flag can verify the required phrases if the caller has a local terms snapshot; it is not needed for the attachment checks above.

### 4.4 Run the tests

Synthetic tests (no real data; temporary fixtures only):

```bash
python -I -X utf8 tests/adb_subset/test_adb_subset.py
```

Attachment check (external directory only needs the two CSVs and the Parquet file):

```bash
python -I -X utf8 tests/adb_subset/test_attachments.py --assets-dir ASSETS
python -I -X utf8 tests/adb_subset/test_attachments.py \
  --assets-dir ASSETS --raw-index ASSETS/raw_subset_index.csv
```

`test_attachments.py` accepts `--assets-dir` pointing to any external directory and can be invoked by its repository path/absolute path from that directory; it requires only `raw_subset_adb_only.csv`, `clean_subset_adb_only.csv`, and `clean_subset_adb_only.parquet` there. The index is optional.

## 5. No-index `source_row` difference and extract scope

Because `raw_subset_adb_only.csv` contains only the 15 original KIDB columns, it does not carry `source_file` or `source_row`. `source_file` is derivable from `INDICATOR` and matches the clean attachment. `source_row` is the original line number in the source KIDB CSV and cannot be derived from the 15 columns alone:

- without `--raw-index`, validation skips `source_row` and compares the remaining **33 of 34** clean columns; it still fully validates keys, provider/footnote screening, status, units, multipliers, and forward values;
- forward reproduction without an index writes `source_row` as an empty string;
- compared with `ASSETS/clean_subset_adb_only.csv`, the reproduced output has **only one differing field, `source_row`, in 77/77 rows** (reproduced blank vs clean original row numbers, e.g. 16 and 6705 for the first/last rows); all other 33 columns match row by row;
- with `--raw-index ASSETS/raw_subset_index.csv`, all 34 columns including `source_row` match and reproduce exactly.

The raw attachment is therefore an extracted, original-column-only sample of the 77 qualifying records, not a full source CSV or a substitute for the complete KIDB files.

## 6. Tests and limits

`tests/adb_subset/test_adb_subset.py` contains 20 data-free synthetic tests covering: forward reproduction and roundtrip (including a float-ULP edge), forged provider/source flags in raw and clean, swapped row amounts with unchanged sum, PHI and PNG third-party footnotes, indirect same-economy/year warnings (PNG sibling and allowed-economy sibling), forged status/multiplier/value, raw authority (changed raw value with old clean value), missing/extra/duplicate clean keys, `MYA→MMR` / `TAJ→TJK` mapping, and terms phrase checking.

`tests/adb_subset/test_attachments.py` checks the actual attachments only: 77-row no-index validation, exact field-diff accounting (`source_row` only), Parquet-vs-CSV consistency across all 34 columns, and optional index-backed exact `source_row` reproduction.

The logic covers only this 77-row ADB-only subset. It does not clear the 28 excluded rows, the other 19,756 KIDB rows, or third-party providers; it verifies constraints expressible from the supplied raw columns and policy constants and cannot prove provenance if both raw and clean files were forged consistently outside the source. No network access is performed.
