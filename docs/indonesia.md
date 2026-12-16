# Indonesia PURR conversion tools / 印尼 PURR 转换代码

Portable, data-free conversion code for the two PURR Indonesia total-PDRB CSV
panels. It implements the documented cleaning rules and never executes
downloaded/upstream code or bundles raw data. Inputs are supplied with `--root`
or relative paths.

## Layout and source references

- `pipeline/indonesia/build_idn_purr.py`: fixed-2000-boundary and native cleaners.
- `pipeline/indonesia/idn_output_safety.py`: isolated-empty-output guard.
- `pipeline/indonesia/verify_idn_purr.py`: full-field/keyed + summary comparator for QA.
- `tests/indonesia/test_idn_purr.py`: synthetic tests (temporary directories only).

Public dataset reference: *Subnational GDP for Indonesia: A District-Level
Panel, 1996-2025* (PURR v1.0), DOI `10.4231/FWEQ-VE94`,
<https://purr.purdue.edu/publications/5221/1>.

**Authorization / attribution.** PURR deposit is documented as CC BY 4.0 plus
BPS Terms of Use clause 13 citation terms. Output rows therefore retain:

- `license = "CC BY 4.0 (PURR deposit); BPS Terms of Use clause 13 citation terms"`
- `license_status = "verified_open_cc_by_4_0_with_citation"`
- `redistribution = "allowed_with_attribution_and_citation"`

Attribution and citation must be preserved. This code does not download files;
the operator supplies the two archived source CSVs.

## Inputs: two separate CSVs

Defaults are relative to `--root`:

- fixed 2000-boundary panel:
  `raw/extracted/indonesia_purr_replication/outputs/panel_pdrb_total_2000bounds.csv`
- native (unharmonized) panel:
  `raw/extracted/indonesia_purr_replication/outputs/panel_pdrb_total_native.csv`

Known archived source SHA-256 values (`KNOWN_SHA256` in the module) are:

| Source | SHA-256 |
|---|---|
| fixed 2000-boundary CSV | `98f00a1e4ae0e36f4842964370216d671fa2901e7a30c1ff492e60108d4aee48` |
| native CSV | `bdcb5158ba09c79377a6fe0c7905c4f083adca0b7af3a87f25cf359fb208ad98` |
| PURR bundle zip (reference) | `d3d06ca0b255a4c27c520ef04dcab30f9a7b9172ebf73a574033355e84d4d098` |

The CSV is verified before conversion; pass `--fixed-sha256` /
`--native-sha256` when using an updated source archive, then update the defaults
and expected row counts after review. Current defaults match the archived
versions: fixed rows 23,742; native raw rows 31,034; expected malformed header
rows 4.

## CLI

```bash
# both panels; outputs must go to a new/empty isolated directory
python -I -B pipeline/indonesia/build_idn_purr.py \
  --root <data-root> --out-root <qa-root> --output-dir rebuild_20261215 \
  --mode both

# one panel only (the other input is not required)
python -I -B pipeline/indonesia/build_idn_purr.py \
  --root <data-root> --out-root <qa-root> --output-dir rebuild_fixed --mode fixed
```

`--out-root` separates output paths from input paths. The output directory must
be absent or empty; any existing non-empty directory is refused, as is an output
directory that contains an input file. Builders therefore cannot overwrite the
original candidates. Rerunning requires a new empty directory.

## Transformation rules

Both panels emit the 13 base fields (`source, geo_id, geo_name, iso3, level,
parent_id, year, sector, measure, price, unit, value, status`) plus provenance
flags. The 7-column key is
`source, geo_id, year, sector, measure, price, unit` and must be unique.

Shared rules:

- `value` is the supplied `value_standardized` from the PURR batch CSV (total
  PDRB amount in IDR after the source unit multiplier). It is **not** per
  capita and has no industry breakdown.
- `implied_original_value` is **reverse-calculated** as
  `value_standardized / unit_multiplier`; it is not a read-back printed original.
  When `unit_multiplier` is missing, `unit_multiplier_raw = -1`, the implied
  value is blank and `implied_original_value_missing_flag = 1`.
- `base_year` is normalized to a string without a float suffix (`2000.0` ->
  `"2000"`); nominal rows have blank base year and `price="current"`; real rows
  use `constant_<base_year>`.
- `sector = TOTAL_EX_OILGAS` when `oil_excluded=True` (BPS tanpa migas variant),
  else `TOTAL`. The two are alternatives, not additive industry branches.
- `is_pre_split_aggregate=True` rows are flagged and must be filtered before any
  summing; `is_provisional=True` rows are flagged; 2024-2025 are provisional.
- Never cross-add nominal/current with real base years 1993/2000/2010, never sum
  `TOTAL` with `TOTAL_EX_OILGAS`, and never mix the fixed and native panels.

Fixed 2000-boundary panel:

- `geo_id` is the canonical 2000-vintage `district_id`; `parent_id` is
  `province_canonical` (not derived from the BPS code prefix for pre-split rows).
- Status priority: missing -> `derived_child_aggregate` ->
  `reported_pre_split_non_additive` -> `reported_provisional` -> `reported`.
- Conversion outputs: `idn_purr_pdrb_total_2000bounds_candidate.csv/.parquet`
  plus `idn_purr_2000bounds_metadata.json` and
  `idn_purr_2000bounds_data_dictionary.json`. These conversion outputs are the
  pre-repair candidate retained only as a historical v0.1.0 asset and held out
  of v0.2.0. The current v0.2.0 fixed-boundary asset is the corrected
  `idn_purr_pdrb_total_2000bounds_candidate_v2.csv/.parquet` (23,691 rows,
  57 columns including `qa_version`, `qa_note`, `qa_multi_identity_code`),
  produced by `pipeline/iterations/purr_repair.py` after quarantining 51 rows
  across 11 alias-overlapping district-years; the quarantined rows are not
  distributed.

Native (unharmonized) panel:

- Post-2000 child districts lack a 2000-vintage `district_id` and
  `province_canonical` in the source (7,295 rows in the current archive). They
  are not collapsed by blank district_id. Native identity is:
  - matched parent: `NATIVE_MATCHED::<province_canonical>::<admin_type>::<region_name_corrected>`
  - child: `NATIVE_CHILD::<parent_district_id>::<admin_type>::<region_name_corrected>`
- A child row with missing `parent_district_id` is rejected before writing rather
  than producing a `nan` identity. Same child name under different parent
  districts stays distinct because `parent_district_id` is part of `geo_id`.
- `parent_id` is `province_canonical` for matched parents and the source
  `parent_district_id` for children; no province is fabricated for children.
- Malformed `REGION_NAME_RAW` header rows (`match_status=no_province_or_name`
  plus `REGION_NAME_RAW` and missing admin_type/unit) are quarantined to
  `idn_purr_native_rejected_rows.csv` and excluded from the candidate (4 rows in
  the current archive). A non-header row with that match_status, or a
  `REGION_NAME_RAW` row with another match_status, raises an error instead of
  being silently dropped.
- Status priority: missing -> `reported_pre_split_non_additive` ->
  `reported_native_child_district` -> `reported_native_provisional` ->
  `reported_native`. Pre-split and provisional can overlap; both flags are kept
  and the non-additive status wins.
- Outputs: `idn_purr_pdrb_total_native_candidate.csv/.parquet`,
  `idn_purr_pdrb_total_native_metadata.json`,
  `idn_purr_native_rejected_rows.csv`, `native_key_duplicate_audit.json`, and
  the native data dictionary.

## Fixed/native duplicate prevention

Fixed and native panels are alternative boundary representations of the same
PURR PDRB source. Never union, sum, average or treat both as independent
observations: 7,295 native child rows overlap fixed 2000-boundary parent totals,
and fixed synthesized `derived_child_aggregate` rows are not extra native
observations. Source IDs and `geo_id` namespaces are deliberately different; the
same `FIXED_NATIVE_ANTI_DUPLICATION` block is written to both metadata files and
the build summary.

## Tests and QA verifier

```bash
python -I -B tests/indonesia/test_idn_purr.py -v
python -I -B pipeline/indonesia/verify_idn_purr.py \
  --final-root <current-reference-root> --recompute-root <fresh-rebuild-dir> --report <report.json>
```

The seven synthetic tests use isolated temporary directories and cover fixed +
native conversion, float base-year normalization, pre-split+provisional
overlap, oil-excluded variant, malformed header quarantine, rejection of
non-header rows, blank `district_id` child identity, same-name/different-parent
children, missing child parent rejection, reverse-calculated original value,
missing multiplier flags, source SHA mismatch refusal, empty-output enforcement,
single-panel mode, and a same-amount-multiset region-swap negative test proving
the keyed verifier/digest catches it.

`verify_idn_purr.py` compares every decoded field by 7-column key, checks summary
counts (including fixed 7 derived child aggregates and native 7,295 child rows)
and keyed/amount-multiset digests, and never prints raw monetary values.

## Validation status

The independent recomputation against the archived conversion outputs reproduced 23,742 fixed rows (7 derived
child aggregates, all with missing multiplier), 31,030 native rows (7,295 child
rows), and 4 quarantined header rows; all fields, summary metrics and candidate
CSV/parquet hashes match in a fresh QA directory. The v0.2.0 corrected fixed-boundary candidate v2 retains
23,691 of those rows, quarantines 51 alias-overlap rows across 11 district-years, and adds three QA columns with
no retained value changed. When the source archive is updated, update `DEFAULT_FIXED_SHA256`,
`DEFAULT_NATIVE_SHA256`, row-count defaults and any changed field assumptions,
rerun the synthetic tests, and compare in a fresh empty output directory.
