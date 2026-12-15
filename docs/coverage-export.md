# Coverage flag export

This module prepares an **amount-free, per-entity-year-level coverage flag table** for documentation and reproducible coverage lookup. It is a derived summary of an entity-year-level coverage matrix, not a data release and not a website. The repository contains only code, tests and this documentation; the generated output package is written outside the repository to a user-supplied directory.

## Scope and non-claims

- The table is a **project-level statistical summary over the complete internal research library**: 223 baseline statistical entities × 35 years (1992–2026) × 4 levels (0–3) = **31,220 cells**.
- Its coverage scope is the **entire internal research library**; it does **not** represent coverage of any downloadable subset.
- It is **not coverage of any GitHub-downloadable subset**. Availability of downloadable assets is governed by the actual [metadata/distribution.csv](../metadata/distribution.csv); this export is not itself a download release, and no download or release is claimed here.
- It is **not a complete jurisdiction or administrative census**. The 223 baseline entities include territories and other economies and are not 223 sovereign states. A `true` flag records presence in the reference inventory; it does not prove official reporting, full geographic coverage, source independence, or public availability.
- The table contains **no monetary values, no underlying economic records, no entity names and no geographic dictionary**.
- `2026` is the current forecast year, not observed annual GDP; in this snapshot 2026 rows carry no strict statistical GDP total.
- Level `-1` (statistical/special/unconfirmed geography) is excluded; project-integrated levels 0–3 are used.

## Relationship to `metadata/coverage.csv`

Per-source table coverage is already summarised in [metadata/coverage.csv](../metadata/coverage.csv) (rows, year range, levels, measures, statuses, zero/negative counts) and is **not duplicated in this export**. That file is keyed by `table_id`/`source`; this export is keyed by `entity_key` × `year` × `level`. Use `metadata/coverage.csv` for source-table scope and this export only for project-level coverage flags.

## Files

| Location | Role |
|---|---|
| `pipeline/coverage_export/build_coverage_export.py` | Self-contained standard-library builder/validator. Reads the explicitly supplied source CSV read-only and writes the data CSV, data dictionary and manifest to the requested output directory. |
| `tests/coverage_export/test_coverage_export.py` | Positive and negative pytest checks using synthetic fixtures only; no local source inputs or generated artifacts are required. |
| `docs/coverage-export.md` | This document. |

Generated package files (written only under the user-supplied `--out-dir`):

| File | Role |
|---|---|
| `entity_year_level_coverage_flags.csv` | Main 31,220-row output table (keys, English `coverage_status` enum, 14 boolean flags). |
| `data_dictionary.csv` | English field dictionary for all 18 output fields. |
| `manifest.json` | Source/output SHA256, counts, scope, rights and limitations. |
| `README.md` | Usage note for the generated package (maintained with the output, not stored in this repository). |

No CSV data are stored in this repository; the builder writes only to `--out-dir`. There are no repository-local input or output path defaults.

## Output schema

18 fields, in order:

`entity_key`, `year`, `level`, `coverage_status`, then 14 lowercase `true`/`false` booleans:

`any_record`, `no_record`, `statistical_gdp_total`, `derived_gdp_total`, `mixed_gdp_total`, `estimated_or_model_gdp_total`, `forecast_gdp_total`, `statistical_gdp_other_accounting_only`, `complete_three_sector_statistical`, `complete_three_sector_statistical_or_derived`, `statistical_gva_total`, `statistical_or_derived_mixed_gva_total`, `statistical_or_derived_mixed_sector_amount`, `model_or_per_capita_only`.

Definitions are emitted in `data_dictionary.csv`. Key interpretations:

- `statistical_gdp_total`: strict statistical or compiled GDP total under the source status whitelist; not a row-by-row official verification.
- `complete_three_sector_statistical` / `complete_three_sector_statistical_or_derived`: complete A/I/S **GVA** triplet from the same source/entity/level/geo/year/price/unit/sector basis; not guaranteed additive to GDP, and not a GDP total.
- `statistical_gva_total`, `statistical_or_derived_mixed_gva_total`, `statistical_or_derived_mixed_sector_amount`: separate GVA and sector-amount support flags; GVA is not GDP, and detailed sector amounts do not imply a complete triplet.
- `model_or_per_capita_only`: strict source definition — no statistical/derived/mixed GDP total, no statistical/derived/mixed complete triplet, no positive statistical/derived/mixed GVA total and no substantive statistical/traceable-derived/mixed sector amount, but has estimated/model/forecast or per-capita/per-worker records.
- `derived_gdp_total`, `mixed_gdp_total`, `estimated_or_model_gdp_total`, `forecast_gdp_total` are presence flags and may overlap.
- `coverage_status` is an English categorical summary using the source builder's priority order. Allowed values are documented in `data_dictionary.csv`; use the booleans for exact logic.

Omitted source-specific fields: `iso3` (redundant), `name_en` (no name table), and the two source-support string lists `GVA总额支撑来源` / `行业金额支撑来源` (booleans retained instead).

## Provenance and source hash

- Source: entity-year-level coverage matrix `08_基础223实体_年度层级缺报矩阵.csv` (not bundled in this repository; pass its path with `--source`).
- Source SHA256: `67ebdd661083aa0bfbf49094aec81b7dc5da9d08120822864722efa897bf3375`; bytes `3,689,757`; rows/cells `31,220`.
- Source snapshot context: integration snapshot using final `level`/`entity_key`; build id `formal_final_20261215_v2`.
- Delivered export SHA256: `6c85ef18f19fc433f3ab7413c1a493d16cb0eea4510297e87bec2846ff7c932b`; bytes `3,777,194`; rows `31,220`.
- `manifest.json` in the output directory is authoritative and also records counts by flag/status and the omitted-field list. Source paths in the manifest are basename-only.

## Reproduce

Run from the repository root with explicit paths; no particular directory layout is assumed:

```sh
python -I -B pipeline/coverage_export/build_coverage_export.py \
  --source <path/to/08_基础223实体_年度层级缺报矩阵.csv> \
  --out-dir <output-directory> \
  --expected-source-sha256 67ebdd661083aa0bfbf49094aec81b7dc5da9d08120822864722efa897bf3375
```

The builder validates the exact 31,220-cell lattice, boolean vocabulary, status vocabulary, status/flag consistency and key invariants before writing; it writes only to `--out-dir`. The output is deterministic for the same source.

## Tests

```sh
PYTHONDONTWRITEBYTECODE=1 python -I -B -m pytest -p no:cacheprovider tests/coverage_export -q
```

Tests generate synthetic 31,220-cell fixtures in temporary directories and validate theoretical grid completeness, Boolean conflicts, status/flag mutual consistency, the full transform, schema whitelist, deterministic rebuild, manifest scope/rights fields and rejected malformed or tampered inputs (including same-row-count entity/year swaps and duplicate keys). They do not read local source data or local distribution artifacts.

## Rights, third-party terms and website

- **No unified project licence has been selected** for this export or for repository code; nothing here grants a licence.
- This CSV is self-authored **project-generated boolean coverage material with no external licence**. The project rights allowlist registers it as `project_generated_material` (`source_id` `PROJECT_COVERAGE_FLAGS`, decision `allow`). That allow decision is not a third-party data licence and does not claim a third-party licence grant or provider endorsement.
- **Third-party terms remain in force** for the underlying sources and vary by source, including attribution, conditional, pending-review, restricted and redistribution-prohibited terms. See [DATA_LICENSES.md](../DATA_LICENSES.md), [docs/sources.md](sources.md) and [metadata/sources.csv](../metadata/sources.csv).
- The allow decision covers this project-generated CSV for project distribution packaging only. **Availability of any downloadable asset is governed by the actual [metadata/distribution.csv](../metadata/distribution.csv)**; consult that manifest. This export is not itself a download release, and any public release, website publication or redistribution requires separate rights review. Public availability of a source does not establish redistribution permission.
- **No website is built or deployed.**
