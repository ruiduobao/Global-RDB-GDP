# Integration pipeline / 整合发布与覆盖审计代码

This directory provides the core code for the multi-source GDP/GVA integration release, query CLI, post-build verification and coverage audit. It contains **code and rule tables only**. No raw data, no cleaned source tables, no third-party reference dictionaries and no query results are included. Nothing here grants redistribution rights for any underlying source.

本目录只包含本项目自编的整合发布、查询、验收与覆盖审计代码及自编规则表；
不包含任何原始数据、清洗表、第三方原始字典或查询结果，也不构成任何第三方
数据的再分发授权。

## 1. Files / 文件

| Path | Role |
|---|---|
| `pipeline/integration/release_lib.py` | Shared schema, conservative status/value/price classification, hashing, entity resolution, verified level-crosswalk and region-universe loaders. |
| `pipeline/integration/build_release.py` | Streaming multi-source release builder: validates 13 standard fields, preserves extension columns, writes partition-level long tables, primary-candidate overlap table, entity×year×level 0–3 gaps, separate level=-1 coverage, source/output hashes, index, manifest and log. |
| `pipeline/integration/query_release.py` | Unified read-only query CLI for `long`, `gaps`, `stat-gaps`, `summary`, with `--exclude-restricted` and license-status filters. |
| `pipeline/integration/verify_release.py` | Generic post-build audit: output/input hashes, per-part index bytes/SHA-256, unindexed-part detection, long schema/index integrity, duplicate long/gap keys, zero-value/usable invariants, gap matrix shape, separate level=-1 table, restricted-partition metadata and query CLI smoke tests. |
| `pipeline/integration/build_coverage.py` | Coverage-table builder reading the release long partitions directly (final `level`/`entity_key`): base vs OBS separation, missingness matrix, compact overview, complete three-sector groups, model/per-capita-only logic, GVA/industry support fields, diagnostics. |
| `pipeline/integration/build_entity_catalog.py` | Optional helper to construct an `entity_catalog.csv` from user-obtained World Bank country-directory JSON and UN roster CSV. The source inputs are not bundled. |
| `pipeline/integration/paths.py` | Relative/`--root` path resolution (`--root`, environment variables, documented generic relative fallbacks) plus output safety guards (refuses writes inside the code repository or input root and refuses overwriting non-empty unrelated directories). |
| `pipeline/integration/minimal_example.py` | Data-free minimal complete runnable example: creates synthetic non-restricted inputs in an explicit external work directory and executes the real build/verify/query/coverage commands. |
| `pipeline/integration/rules/` | Repository rule tables: `source_priority.csv`, `license_policy.csv`, `level_cautions.csv`, `field_dictionary.csv`, `entity_catalog_schema.csv`. |
| `tests/integration/` | Data-free synthetic tests for release build/query/verify/coverage and classification/crosswalk rules. |

`build_levels.py` (the 08-level correspondence-workbook builder) is **not**
bundled: it depends on third-party correspondence workbooks and workbooks not
redistributed here. Users may supply their own verified `level_crosswalk` and
`region_universe` tables; this integration code applies them conservatively.

## 2. Required inputs and what you must obtain yourself

All data paths are inputs; **nothing in this repository is a data download**.

1. **Panel source root** (`--root` or `GDP_PANEL_ROOT`)
   - Directory containing `<NN>_*/clean/*.parquet` source tables.
   - Each parquet table must contain at least the 13 standard fields:
     `source, geo_id, geo_name, iso3, level, parent_id, year, sector, measure, price, unit, value, status`.
   - Extra columns are preserved as extension columns; conflicting names are
     prefixed `ext__`.
   - These source tables are **not included**. Obtain each source under its own
     terms and verify whether a local working copy may be retained. In
     particular, restricted sources (for example a source whose redistribution
     is prohibited) must not be redistributed; `--exclude-restricted` skips
     partitions classified `restricted_local_only` by the supplied policy.
2. **Entity catalog CSV** (`--catalog` or `GDP_ENTITY_CATALOG`)
   - **Not included.** It defines the base denominator (for example 223 baseline
     statistical entities in the project configuration) and is required by both
     `build_release.py` and `build_coverage.py`.
   - Required columns are listed in `rules/entity_catalog_schema.csv`. The
     catalog is a user/reference input, not a substitute for an official
     country list; its scope and notes should be reviewed.
   - To build one from your own archived copies, obtain the World Bank country
     directory JSON and the UN roster CSV yourself, then run
     `build_entity_catalog.py --wb-json <file> --un-roster <csv> --out <csv>`.
     Raw third-party directories/rosters are **not** stored in this repository.
3. **Optional verified level crosswalk / region universe**
   - **Not included.** Pass `--level-crosswalk <csv|parquet>` and optionally
     `--region-universe <csv|parquet>`, or place files under
     `<panel-root>/level_crosswalk/` (`level_crosswalk.{csv,parquet}` etc.).
   - A level is changed **only** when a rule is explicitly marked
     verified/confirmed/reliable. Unverified, ambiguous, conflicting or missing
     rules retain the source level (including `-1`).
   - Without a year-aware region universe, subnational coverage is reported as
     presence only; `full_coverage_verified` is always false.
4. **Rule tables in `rules/`**
   - These are explicitly separated, reviewable project conventions—not raw
     third-party dictionaries and not legal clearance:
     - `source_priority.csv`: directory-level tie-break priority only (never a
       row-level official/estimate certification);
     - `license_policy.csv`: conservative local triage rules for restricted
       sources (CEPALSTAT, Gennaioli, internal China source, GEDA are restricted;
       restricted matches always take precedence over review_required, with
       file-name/source matches more specific than directory matches); final
       license review remains the user's responsibility;
     - `level_cautions.csv`: known level/scope cautions; no automatic promotion;
     - `field_dictionary.csv`, `entity_catalog_schema.csv`: field/column rules.

## 3. Path resolution / 路径

Relative paths and `--root` are supported. No workspace-specific absolute path
is stored in the code.

- `--root <panel-root>`; otherwise `GDP_PANEL_ROOT`.
- Fallbacks check the current directory and a generic adjacent `panel` directory;
  passing `--root` explicitly is recommended for reproducibility.
- `--release-dir`/`--out` can be explicit. `GDP_RELEASE_DIR` and
  `GDP_ENTITY_CATALOG` are also supported.
- All outputs are written only under the requested output directories; source
  inputs are read-only.
- **Output safety:** `build_release.py`, `build_coverage.py` and
  `minimal_example.py` refuse output/work directories inside the code
  repository, inside the input panel root, or non-empty directories that are not
  recognised prior release/coverage outputs. Existing release reruns are
  allowed only when the recognised manifest marker is present. Tests and QA use
  temporary/external working directories, never the repository or source tree.

## 4. Usage / 用法

Use `python -I -B` and keep the work directory outside this repository:

```sh
# 1) Build release outputs from prepared clean tables + user-supplied catalog
python -I -B pipeline/integration/build_release.py \
  --root <panel-root> --out <work>/release \
  --catalog <path/entity_catalog.csv> \
  --priority pipeline/integration/rules/source_priority.csv \
  --license-policy pipeline/integration/rules/license_policy.csv \
  --batch-size 100000 --max-part-rows 500000

# Optional: exclude restricted local-only partitions from a separate local build
python -I -B pipeline/integration/build_release.py \
  --root <panel-root> --out <work>/release_nonrestricted \
  --catalog <path/entity_catalog.csv> --exclude-restricted

# 2) Query
python -I -B pipeline/integration/query_release.py --release-dir <work>/release summary
python -I -B pipeline/integration/query_release.py --release-dir <work>/release \
  long --iso3 USA --year 2020 --limit 20 --format json
python -I -B pipeline/integration/query_release.py --release-dir <work>/release \
  gaps --iso3 FRA --year 2020 --level 0 --format json
python -I -B pipeline/integration/query_release.py --release-dir <work>/release \
  long --exclude-restricted --limit 10 --format csv

# 3) Verify
python -I -B pipeline/integration/verify_release.py \
  --root <panel-root> --release <work>/release \
  --out <work>/verification_report.json

# 4) Coverage tables from the release long partitions
python -I -B pipeline/integration/build_coverage.py \
  --root <panel-root> --release-dir <work>/release \
  --catalog <path/entity_catalog.csv> --out-dir <work>/coverage
```

### Minimal complete example (no restricted inputs)

A synthetic complete example can be run without any restricted source files and
without writing into this repository:

```sh
python -I -B pipeline/integration/minimal_example.py --work <new-external-work-dir>
```

`--work` must be a new/empty directory outside the repository (the script
refuses dangerous overwrite). It creates a tiny synthetic panel root and catalog,
then runs the real commands below and records exact stdout/return codes in
`example_commands.json` / `example_summary.json`:

1. `build_release.py --root <work>/panel --out <work>/release --catalog <work>/entity_catalog.csv ...`
2. `verify_release.py --root <work>/panel --release <work>/release --out <work>/verification_report.json`
3. `query_release.py --release-dir <work>/release summary`
4. `query_release.py --release-dir <work>/release long --iso3 SYN --year 2020 --limit 20 --format json`
5. `query_release.py --release-dir <work>/release gaps --iso3 EMPTY --year 2020 --level 0 --format json`
6. `build_coverage.py --root <work>/panel --release-dir <work>/release --catalog <work>/entity_catalog.csv --out-dir <work>/coverage`

The example exercises a reported GDP/GVA/per-capita year, a current-year
projection, and a zero-value amount (protected from usable/primary selection)
using only synthetic inputs.

### Release outputs (typical layout)

`long/by_source/<source_dir>/<partition_key>/part-*.parquet`,
`gaps/entity_year_level_gaps.{parquet,csv}`,
`gaps/statistical_level_coverage.{parquet,csv}`,
`comparison/overlap_pairs.parquet`, `comparison/comparison_summary.csv`,
`coverage/*.csv`, `mapping/*.csv`, `index/file_index.csv`,
`manifest/release_manifest.json`, `manifest/output_hashes.csv`,
`rejects/by_source/`, `logs/`.

### Coverage outputs

Chinese-named CSVs such as `00_精简总览.csv`, `00_口径说明.csv`,
`00_总览统计.csv`, `01_经济体层级汇总_1992_2026.csv`,
`02_每实体简明表.csv`, `03_经济体年度层级支撑明细.csv`,
`04_三产业完整组汇总.csv`, `05_状态白名单分类.csv`,
`06_排除记录汇总.csv`, `07_输入文件清单.csv`,
`08_基础223实体_年度层级缺报矩阵.csv`, plus OBS tables (`01B/02B/03B/04B`)
and diagnostics. Coverage output contains counts/flags only; no monetary values
are exported.

## 5. Key conservative rules / 关键口径

- **13 standard fields** are required; extra columns are preserved. Invalid
  years/levels/values are rejected to `rejects/`, not silently dropped.
- **Status separation:** strict statistical/compiled (`observed_reported`,
  `observed_definition_differs`) is distinct from derived, mixed, estimate/model,
  forecast/backcast, flagged and unknown. A statistical/compiled label does not
  assert row-level official verification.
- **Amount vs denominator:** per-capita (`*_PC`) and per-worker (`*_PW`) are
  separated from amount; relative/index/rate measures (for example `pct`/`rel`
  indices) are classified as index/rate, not as currency per-capita values.
- **Zero/negative values:** valid GDP TOTAL coverage only counts strictly
  positive GDP TOTAL. Complete three-sector groups drop all-zero A/I/S groups;
  partial-zero and negative values in otherwise valid groups are preserved.
- **Complete three-sector group:** same source/entity/level/geo_id/year/price/
  unit/sector_basis with A/I/S amounts and explicit canonical/triplet gates.
  Complete industry amounts are not asserted to be additive to total GDP.
- **Empty union-schema columns:** a column present only as an all-empty column
  in a unified schema (for example canonical/triplet flags from other sources)
  is treated as not-applicable, never as False.
- **Missing crosswalk degradation:** if a verified level crosswalk is absent (or
  an explicit path is missing/unreadable), original source levels are retained,
  `level_map_status=no_crosswalk_file_identity`, and `-1` remains separate;
  no code-pattern promotion is performed. Unverified/pending/conflicting rules
  likewise keep the original level.
- **Query filters:** an empty restricted-source selection returns `[]` with exit
  code 0 (never falls back to unfiltered data); comma-separated `--sector A,I,S`
  filtering is supported.
- **Forecast/zero protection:** forecast/projection statuses are classified
  model/non-usable and never become primary candidates; zero amount values are
  flagged `zero_value_review=True` / `zero_value_pending_review` and are not
  usable or primary.
- **Extension conflict:** reserved names in source tables (e.g. an input
  `source_file` column) are renamed into `ext__*`; if a source also already has
  `ext__source_file`, both values are preserved distinctly
  (`ext__source_file` and `ext__ext__source_file`) without shadowing the derived
  `source_file`.
- **Only-model/per-capita:** computed only after merging positive existence flags
  within an entity-year. An entity-year-level with any statistical/derived/mixed
  GDP total, complete three-sector group, positive GVA total, or substantive
  statistical/derived/mixed industry amount is not “only model/per-capita”.
  Purely per-capita/model records remain in that category.
- **Forecasts:** current-year forecast is separated from historical/actual
  observations and must never be counted as statistical actual.
- **Base denominator vs OBS:** catalog base entities form the denominator;
  source-only/historical OBS entities are reported separately and never mixed
  into base-denominator overview counts.
- **No cross-source arithmetic:** values are never summed/averaged across
  sources to fabricate a total or full coverage; single records never imply
  full-year/whole-area coverage.
- **No region-universe claim:** without a supplied authoritative universe,
  subnational coverage is presence-only and `full_coverage_verified=False`.

## 6. Known limitations / 限制

- No raw data, cleaned tables, third-party dictionaries or query outputs are
  shipped. The repository alone cannot reproduce a dataset; users must supply
  the panel root, entity catalog and any optional verified crosswalks under
  applicable licenses.
- Third-party data rights are independent of this code. `license_policy.csv`
  is a triage aid, not legal advice or public-release clearance. Whole-package
  redistribution must not be assumed from code availability.
- The optional 08-level workbook builder is not included; only conservative
  crosswalk application/loading is provided. Crosswalk evidence and version
  compatibility must be supplied by the user.
- The classification whitelist/status mapping is conservative for the current
  source schemas; new source schemas may require an explicit review.
- Coverage counts are assay-based on observed records; they do not prove that a
  source covered every region, year, sector or population scope.
- The test suite is fully synthetic/data-free and does not reconstruct a full
  production snapshot. Real-input QA must be performed in an isolated working
  copy with appropriate access controls; do not point outputs at source reads.
  A local isolated QA copy may compare a non-restricted subset recomputation
  against formal corresponding release partitions on economic key, value, unit
  and status, while recording input SHA-256 provenance; those QA outputs stay
  outside this code repository.

## 7. Tests / 无数据自测

```sh
python -I -B -m unittest discover -s tests/integration -p 'test_*.py' -v
```

The tests create temporary synthetic panel roots/catalog files (outside the
repository) and exercise:

- release build with multiple sources, part splitting, level=-1 separation,
  missing entity/year gaps, empty-panel `--allow-empty` baseline, missing
  crosswalk conservative degradation, and `ext__source_file` conflict;
- query CLI (`long`, `gaps`, `stat-gaps`, `summary`, empty restricted filter,
  multi-sector `A,I,S` filter, forecast/zero-value protection);
- verifier structural/hash/invariant checks plus tampered partition, tampered
  index metadata and duplicate long-key failure cases;
- output safety guards (refuses output inside repository/input root and
  non-empty unrelated directories; refuses minimal-example work directory in
  repository);
- coverage build with base/OBS separation, complete groups, GVA support and
  only-model/per-capita boundaries, zero/negative rules, and compact overview;
- conservative status/value/price and level-crosswalk rules;
- every CSV in `pipeline/integration/rules/` has consistent per-row column
  counts and valid headers.

The full source snapshot and restricted-source tables are not required for
these tests and are not included.
