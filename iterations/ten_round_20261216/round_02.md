# Round 02 — national gaps and official non-strict candidates

Date: 2026-12-16.

## Work completed

- Revalidated all 26 extracted source values against the recorded evidence files and their SHA-256 values.
- Built the internal 2025 non-strict candidates table with two rows for Curaçao 2025 and New Caledonia 2025 (`status=source_estimate`, `usable_amount=False`, `primary_candidate=False`). These are official estimates, not strict reported values.
- Built the internal fiscal-year auxiliary values table: 15 Gibraltar fiscal-year factor-cost values (2011/12–2025/26; latest two flagged preliminary/forecast) and two Isle of Man fiscal-year values. Calendar year is intentionally null and no fiscal-to-calendar mapping is asserted.
- Built the internal national-gap disposition table: all 258 missing baseline entity-years classified as:
  - 68 `not_fillable_component_scope` (`UN:835` Tanzania Mainland and `UN:836` Zanzibar are only level `-1` UNSD component records, not national totals);
  - 9 `has_nonstrict_estimate_only` (2025 IMF WEO estimates only);
  - 2 `collected_nonstrict_official_estimate` (the two newly collected official estimates above);
  - 179 remaining missing/auxiliary-only gaps.
- Strict national GDP coverage is unchanged: 7,324 / 7,582 entity-years (220 baseline entities) in frozen v2.
- Recorded licences: Curaçao disclaimer does not provide a verified reuse licence (needs review); CEROM/IEDOM permits citation/short extracts but requires prior written authorization for electronic reproduction (blocked for release). The new directory is therefore **internal-only**, not a distribution asset. The repository stores counts and method records, not restricted numerical values.

## Checks

The internal extension national-gaps directory (outside this repository) contains two candidate rows, 17 fiscal-year auxiliary rows, 258 unique gap dispositions (key `entity_key, year, level`); all candidate values are finite; all fiscal `calendar_year` cells are null; `strict_national_gap_coverage_change=0`. A follow-up rework corrected earlier overstatement that French Saint-Martin could fill multiple missing years: only a 2019 level exists, and 2019 is not a missing year.

## Remaining limits

- Not every missing country-year is recoverable from public official series at calendar-year and total-GDP basis. Fiscal-year data is retained only as auxiliary evidence.
- No strict coverage inflation is claimed from these two estimates.
- The two internal candidate values remain withheld from the public code repository until their reuse terms are clarified.
