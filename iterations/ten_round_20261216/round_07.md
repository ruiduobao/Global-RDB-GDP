# Round 07 — licence, metadata and version documentation repair

Date: 2026-12-16.

## Changes

- Added `metadata/source_id_resolution.json` with explicit machine-readable resolution for seven rights-review umbrella/project IDs used in manifests: `WDI` (17 rows: 16 WDI indicator sources plus the WDI_WBC country-directory row), `EUROSTAT_NA` (2 datasets), `DOSE_GSM_PANEL` (DOSE + GSM), `GSM_GDP_V1_0_CSV` (format-converted GSM), `PURR_IDN_PDRB_TOTAL` (PURR 2000-boundary source row plus the BPS PDRB upstream source row), `PROJECT_COVERAGE_FLAGS` (project-generated boolean summary) and `GROUP_CODE` (project code, not a data source). This closes the traceability gap without creating fake upstream sources or changing the 64-row source registry.
- Updated `docs/field-dictionary.md` to point to that resolution map.
- Corrected `metadata/release_policy.csv` row R31 and the metadata builder wording: the GSM workbook is held out as a packaging exclusion because it carries document properties/container restrictions, and the published format-converted economic CSV should be used. It is not a licence denial.
- Confirmed DOSE wording already distinguishes Zenodo description `1953–2019` from the measured CSV/Ta/Pa coverage `1953–2020`; no frozen value was changed.
- Re-ran full offline metadata + coverage + package verification against the existing release directory: **pass, 0 failures**.

## Verification summary

- 64 source records, 16 tables, 17 table-source coverage rows, 78 upstream edges, 91 release-policy items (49 allow, 42 hold), 49 manifest rows, 27 attachments, 29 raw members.
- 16 tables / 9,480,203 rows recomputed; 17 table-source matches; 10/10 semantic negative tests passed; 27/27 actual package assets verified.
- Updated `metadata/verification.json` in the repository; the frozen panel, `v0.1.0` assets, and the existing 49/29 release manifests were not changed.
- `issue_register.json` records F03/F04 resolved and F07 verified consistent; remaining open items require a future versioned rebuild/release, not a change to the published snapshot.
