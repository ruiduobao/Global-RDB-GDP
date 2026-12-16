# Round 05 — portable pipelines and tests for new collection inputs

Date: 2026-12-16.

## Repository additions

- `pipeline/iterations/bea_county.py`: data-only BEA CAGDP1 ZIP parser. Converts state/county totals to long format, preserves leading-zero FIPS codes, filters BEA aggregate regions and quantity-index line 2, records missing `(NA)` cells and Connecticut definition breaks, and optionally pins ZIP SHA-256.
- `pipeline/iterations/kenya_gcp.py`: data-only KNBS XLSX parser. Builds current GCP totals, 2017 constant total and 18 normalised activity categories per county/price; validates county count/codes, residual tolerance, spelling variants and duplicate keys; labels measure as GCP rather than national GDP.
- `pipeline/iterations/purr_repair.py`: new-version repair that quarantines ambiguous same-year bps-code alias overlaps without touching the frozen input.
- `docs/iterations.md`: usage, provenance, licences and limitations for each module; README links to it.
- `tests/iterations/test_iteration_parsers.py`: three synthetic, data-free tests covering all three modules.

## Verification

- Synthetic tests: **3 passed** (with only openpyxl deprecation warnings).
- Real-data comparison against Round-03 outputs: BEA parser produced **158,184** rows matching the stored candidate on all seven business fields; Kenya parser produced **282** totals and **1,692** activity rows with correct cardinalities; PURR repair returned **23,691** retained rows and **51** quarantined rows with zero duplicate detail keys.
- No output data is added to Git by this round; code/tests/docs only. Full repository regression and independent review are scheduled for Round 09 before merge to main.
