# Maintenance tools / 维护工具

Portable, data-free code for (1) release-update checking and (2) municipal
candidate/Brazil-view transformations. No baseline snapshots, raw workbooks,
restricted values, downloaded code or machine-specific paths are included in
this repository. Inputs are supplied via relative paths or `--root`.

## Layout

| Path | Purpose |
|---|---|
| `pipeline/maintenance/update_check.py` | Snapshot/compare/verify tool for the panel release |
| `pipeline/municipal/build_candidate.py` | IBGE + DANE municipal candidate cleaning |
| `pipeline/municipal/view_rules.py` | Pure Brazil A/I/S inclusion/exclusion rules |
| `pipeline/municipal/build_brazil_gva_ais_view.py` | Derived restricted Brazil GVA A/I/S view |
| `pipeline/municipal/check_municipal.py` | Read-only row-count/column check for frozen outputs |
| `tests/maintenance/test_update_check.py` | 18 synthetic update-checker tests |
| `tests/maintenance/test_municipal.py` | Synthetic workbook/candidate/view smoke tests |

## 1. Update checker

`pipeline/maintenance/update_check.py` reads a panel root containing the formal
release layout (`90_release/release/...`) and the inventory
(`92_catalog/clean_table_inventory.csv`). It never scans `_tmp`, `_work`, or
download directories. It stores only schema, counts, units, licences and
hashes/fingerprints; raw cell values are never copied into snapshots/reports.

```bash
# build a snapshot from a panel root supplied by the caller
python -I -B pipeline/maintenance/update_check.py snapshot \
  --root <panel-root> --out <snapshot.json> --label <label>

# compare two snapshots
python -I -B pipeline/maintenance/update_check.py compare \
  --baseline <old.json> --current <new.json> --report <report.json>

# re-snapshot a root and compare with an existing baseline
python -I -B pipeline/maintenance/update_check.py verify \
  --root <panel-root> --baseline <baseline.json>

# synthetic regression suite
python -I -B pipeline/maintenance/update_check.py selftest
```

Checks include schema, source/file additions and removals, missing reporting,
same-year value swaps with unchanged totals/rows/keys (key-paired digests),
entity substitution, duplicate-key cancellation, unit/currency substitution,
model/amount classifications, licence tightening/unknown licences (never treated
as public), unregistered `long/by_source` parquet files, duplicate index rows for
one physical file, and unsafe/empty registry paths. Row reordering changes the
physical file hash but not semantic fingerprints; it is reported as a warning,
not a value revision.

## 2. Municipal candidate pipeline

### Public source references

- IBGE, *PIB dos Municípios*:
  <https://www.ibge.gov.br/estatisticas/economicas/contas-nacionais/9088-produto-interno-bruto-dos-municipios.html>
- DANE, *Cuentas Nacionales Departamentales — Valor Agregado por Municipio*:
  <https://www.dane.gov.co/index.php/estadisticas-por-tema/cuentas-nacionales/cuentas-nacionales-departamentales>
- DANE DIVIPOLA code dictionary (public data portal; exact dataset version must be recorded by the operator).

The code does not download anything. The operator supplies official workbook
files and a DIVIPOLA JSON snapshot. File versions, checksums and access dates
belong in the operator's local provenance record, not in this repository.

### Licensing and independent authorization

- Every IBGE/DANE output row is marked
  `license_status=official_public_terms_unverified` and
  `redistribution=do_not_redistribute_until_verified`.
- Inclusion in the repository or pipeline is **not** redistribution permission.
  Check each provider's current terms and attribution requirements separately.
- The derived Brazil A/I/S view is additionally marked
  `derived_restricted_flag=1`, `not_for_90_93_flag=1` and
  `redistribution=restricted_derived_no_redistribution_no_90_93_merge`.
  It is a restricted derived product and must not be merged into the 90/93
  release/coverage tables without independent review.

### Candidate cleaning rules

Run from the repository root with inputs relative to `--root`:

```bash
python -I -B pipeline/municipal/build_candidate.py --root <data-root> \
  --out-root . --output-dir outputs/municipal_candidate \
  --ibge-2002 raw/municipal/ibge_2002_2009.xlsx \
  --ibge-2010 raw/municipal/ibge_2010_2023.xlsx \
  --dane raw/municipal/dane_vam_2011_2024p.xlsx \
  --divipola evidence/municipal/dane_divipola_municipios.json
```

`--out-root` separates output paths from `--root`; relative paths are resolved
against the corresponding base. Builders refuse to overwrite existing output
files unless `--overwrite` is explicit, and refuse an output directory that
contains input files. This protects original outputs from accidental replacement.

IBGE (Brazil, level 2, 7-digit municipality code, parent = 2-digit UF):

- Reads official 2002-2009 and 2010-2023 workbooks; `source_table` preserves the
  segment and `methodology_base` records the 2002/2010 reference-base break.
- Emits GDP, GDP per capita, GVA total, agriculture, industry, services excluding
  public administration, public administration, and net taxes on products when
  present. 2022-2023 publish GDP and GDP per capita only; GVA is not zero-filled.
  `flag_gva_not_published` and `flag_subject_to_revision` mark those years.
- Industry is an aggregate (mining + manufacturing + utilities + construction),
  not a single ISIC section. Services explicitly exclude public administration;
  public administration is a separate source component.
- Special municipal units `2605459` Fernando de Noronha (state district) and
  `5300108` Brasilia (federal capital) stay in the candidate with
  `flag_special_geo=1`, and are excluded from the ordinary-municipality view.

DANE (Colombia, GVA only, COP billion at current prices, base 2015):

- All rows are official top-down disaggregation estimates:
  `status=source_estimate`, `flag_estimated=1`; 2024p is provisional
  (`flag_preliminary=1`). DANE GVA is never converted to GDP.
- DANE primary/secondary/tertiary groups are **not** single ISIC sections:
  primary includes mining; secondary excludes utilities; tertiary includes
  utilities and public administration. They are never hard-mapped to Brazil A/I/S.
  The relative-weight (%) column is excluded.
- DANE classification/isolation uses the DIVIPOLA record plus audited special
  cases: `11001` Bogota D.C. (same-domain department/municipality), `27493`
  Nuevo Belen de Bajira (new 2024 municipality with historical structural zeros),
  `94663` Mapiripana (absent from DIVIPOLA), `88001` San Andres (Isla), and the
  18 `Área no municipalizada` units in Amazonas/Guainia/Vaupes. These 22
  special/unconfirmed units go to `colombia_isolation_review.*` with `level=-1`;
  the main candidate keeps 1,101 confirmed ordinary municipalities.
- `flag_source_zero_pending` distinguishes structural/unconfirmed zeros from
  real zeros (27493 before 2024; 94663 2020-2024).

### Brazil GVA A/I/S derived view

```bash
python -I -B pipeline/municipal/build_brazil_gva_ais_view.py --root <data-root> \
  --candidate outputs/municipal_candidate/local_latam_level2_candidate.parquet \
  --out-root . --output-dir outputs/brazil_view
```

For IBGE 2002-2021 only (2022-2023 have no industry/GVA breakdown):

- `A = GVA_AGRI`; `I = GVA_INDUSTRY`;
  `S = GVA_SERVICES_EX_PUBLIC_ADMIN + GVA_PUBLIC_ADMIN`. Public administration
  is included in S and disclosed in `gva_public_admin_raw` and
  `public_admin_included_in_s=1`.
- Include a geo-year only if all components are present in the same geo-year,
  GVA total > 0, A/I/S are not all zero, and
  `abs(GVA_TOTAL - (A+I+S)) / GVA_TOTAL <= 0.01`.
- Exclude special units `2605459` and `5300108` from the ordinary-municipality
  view. Negative and zero components are retained as published; no clipping or
  zero-fill. Output is three rows (A/I/S) per included geo-year plus the full
  exclusion/audit files.
- Do not splice the 2002-2009 and 2010-2023 IBGE reference bases without
  harmonisation; `source_table` is retained.

### Frozen-count check (current state)

```bash
python -I -B pipeline/municipal/check_municipal.py --root <municipal-output-root>
```

Read-only defaults verify the currently reviewed state:

- main candidate: **974,544 rows** (IBGE 912,888 + DANE 61,656; 1,101 ordinary
  DANE municipalities; 22 isolated units / 1,178 isolation rows);
- Brazil A/I/S derived view: **333,843 rows** (111,281 included geo-years x 3;
  11,185 excluded geo-years).

The code and synthetic tests are aligned with this state. A read-only check
against the current outputs passed all count/column checks; rebuilding the
derived view from the current candidate in a temporary directory reproduced
333,843 rows and the same `(geo_id, year, sector)` key set. If upstream releases
or outputs change, `check_municipal.py` fails; re-audit the transformations and
pass updated `--expect-*` values only after review.

## 3. Tests and validation

```bash
python -I -B tests/maintenance/test_update_check.py -v
python -I -B tests/maintenance/test_municipal.py -v
```

All tests use independent temporary directories and synthetic inputs only; they
do not read or write research data. Synthetic tests build small XLSX workbooks,
DIVIPOLA JSON, candidate tables and view outputs to exercise the CLI, negative
cases and row-count checker. Municipal negatives include wrong services
definition (omitting public administration), putting non-municipal/unconfirmed
DANE units in the main table, dropping the 13-row/5-row placeholder cases,
all-zero geo-years, zero-filling 2022 industry/GVA, and attempts to overwrite
existing outputs without `--overwrite`. Import/compile checks are performed with
`python -I -B` without writing bytecode into the repository.
