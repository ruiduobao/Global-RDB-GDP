# Iteration collection tools (Rounds 01–05)

These portable modules document the reproducible code written during the ten-round cycle. They complement, and do not replace, the source catalog in `metadata/`. Outputs from these modules are internal candidate extensions; the repository is public and the current data release is v0.2.0 (v0.1.0 is superseded and retained as history). Neither the frozen 16-table catalog nor the v0.2.0 attachments are replaced by these outputs. No raw data or restricted values are included in the repository. All commands use `python -I -B -X utf8` from the repository root.

## US BEA county/state GDP (`pipeline/iterations/bea_county.py`)

Input: official BEA regional ZIP `https://apps.bea.gov/regional/zip/CAGDP1.zip` (archive SHA-256 `d11d1d4227b8896366550c34e59451cc1b45d65bcc900abe113bfcc596acbae9`; accessed 2026-12-16). The parser reads only the `ALL_AREAS` CSV inside the ZIP as data, decodes CP1252, keeps the 51 state/DC rows as level 1 and 3,127 county-equivalent rows as level 2, and converts current-dollar GDP and real GDP chained to 2017 to long rows in thousands of USD. The parser validates Unit/Description, derives the chained base year from the Unit text (rejecting unexpected units), accepts an explicit `--vintage` rather than silently asserting a release date, checks optional state/county counts, and excludes quantity-index line 2 and `(NA)`/`(NM)` cells (counted in metadata; other non-numeric cells raise). Connecticut legacy counties (through 2023) and planning regions (from 2024) are never to be summed across definitions; GeoFIPS follows the source and does not claim a complete 3,143 county universe. BEA FAQ 147 states public-domain reuse is allowed unless otherwise noted, with a citation appreciated.

```text
python -I -B -X utf8 pipeline/iterations/bea_county.py \
  --zip PATH/CAGDP1.zip --out-dir WORK/bea \
  --vintage "Last updated 2026-12-02; new 2025, revised 2013-2024" \
  --expected-states 51 --expected-counties 3127
```

## Kenya KNBS Gross County Product (`pipeline/iterations/kenya_gcp.py`)

Inputs: three HDX-hosted KNBS XLSX workbooks (package `license_id=cc-by`): Table 4 current-price 2013–2017 county GCP, Table 1 current-price 2017 activities, Table 2 constant-2017-price 2017 activities. The parser builds Table 4 totals, 2017 constant totals, and 18 normalised activity categories per county and price. GCP is county GVA-type product and excludes national taxes less subsidies on products; it is **not market-price GDP** and must not be summed to national GDP without a bridge. County codes 1–47 are the identity; only whitespace/case spelling variants are accepted and recorded in raw-name fields; other name differences raise an error. The component residual tolerance is 3 KSh million and is recorded in metadata. Printed component sums can differ from printed total by up to KSh 3 million due to rounding and are not altered.

```text
python -I -B -X utf8 pipeline/iterations/kenya_gcp.py \
  --current-total PATH/gcp-per-county-current-prices-2013-2017.xlsx \
  --current-detail PATH/gross-county-product-gcp-by-economic-activities-2017_current-prices-.xlsx \
  --constant-detail PATH/gross-county-product-gcp-by-economic-activity-2017_constant-prices.xlsx \
  --out-dir WORK/kenya
```

## PURR fixed-boundary alias repair (`pipeline/iterations/purr_repair.py`)

The PURR fixed-2000-boundary candidate contains ten `bps_code` values with two district-name-derived geo_ids; four groups overlap in years (`1304`, `2102`, `7103`, `7602`), giving 51 rows / 11 district-years / 38 duplicated rows covering 19 duplicated `bps_code×year×sector×price×unit` keys. `repair_purr_fixed()` writes a new candidate version by quarantining every row in the overlapping year sets (23,742→23,691 rows), keeping all other values unchanged and verifying key uniqueness. It does not invent a boundary concordance or edit the frozen input. v0.2.0 already publishes the corrected PURR v2 fixed-boundary table; the older 23,742-row normalization candidate is withdrawn to v0.1.0 history only, and the repair CLI is retained here for reproducibility. The raw upstream CSV is unchanged.

```text
python -I -B -X utf8 pipeline/iterations/purr_repair.py \
  --candidate PATH/idn_purr_pdrb_total_2000bounds_candidate.parquet --out-dir WORK/purr_v2
```

## Tests

`tests/iterations/` builds synthetic ZIP/XLSX/DataFrames and reads only metadata for alias resolution: it checks leading-zero FIPS identifiers, state/county levels, parent derivation, `(NA)` handling, exclusion of quantity index and BEA aggregate regions, schema/unit/residual/duplicate negative cases, PURR quarantine behaviour, 18-label Kenya activity normalization, the 7 alias mappings and zero-duplicate keys. No network or source data is required.

Data-free test command (all iteration tests): `python -I -B -X utf8 -m pytest -p no:cacheprovider -q tests/iterations`.

The local verification compared these parsers against the actual Round-03 outputs: BEA 158,184 rows matched key-by-key; Kenya produced 282 total rows and 1,692 activity rows; PURR repair retained 23,691 rows and quarantined 51. Round-04 A05 summary correction and blank-entity mapping remain in the internal extension workspace and are recorded in `iterations/ten_round_20261216/round_04.md`.
