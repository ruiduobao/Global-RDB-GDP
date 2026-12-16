# Round 09 — independent review, forced rework and full regression

Date: 2026-12-16.

## Audits performed

Three independent review tracks examined the iteration changes after Round 08:

1. **Code review** (`pipeline/iterations/*`, tests, metadata): first pass found 3 medium findings (source alias JSON not consumed by verifier and diverging membership; PURR archive column name mismatch; hardcoded BEA unit/base/vintage without validation), 5 low findings (release-policy BOM, duplicate-count wording, Kenya residual tolerance vs documentation, name-variant wording, missing negative tests) and no critical/high issue.
2. **Documentation and Git review**: checked per-round claims, local-share hygiene, links and manifest claims. Found missing Chinese README link, internal relative workspace path mentions, stale counts/wording, BOM, and a 24-vs-30 file explanation mismatch in candidate manifest.
3. **Data recheck**: the first data-review agent stalled, so the coordinator completed an independent raw-to-candidate recheck from raw BEA ZIP, KNBS XLSX and PURR source. BEA 158,184 values exact; Kenya 282 totals and 1,692 activity rows exact (max residual 3.0 KSh million); PURR retained 23,691 / quarantined 51 with all original fields preserved; 27 release assets, 29 raw members and 29 extension-manifest files matched all hashes. The only baseline-tracked file changed was the intentionally revised `metadata/release_policy.csv` note (BOM removed), while distribution/members/all 16 clean tables/90 release/coverage matrix stayed unchanged.

## Fixes applied after first reviews

- `metadata/verify_sources.py` now loads `metadata/source_id_resolution.json`, validates seven aliases and all members, and uses it for policy resolution. JSON membership was aligned with upstream sources: WDI 17 rows (16 indicators + WDI_WBC), PURR 2 rows (PURR_IDN_PDRB_2000BOUNDS + BPS_PDRB_IDN).
- PURR repair output and archived v2 column name unified to `qa_multi_identity_code`; input missing-value validation added.
- BEA parser now derives base year from source `Unit`, validates `Unit`/`Description`, rejects unexpected non-numeric cells, supports explicit `--vintage` and optional expected state/county counts instead of hardcoding a release date.
- Kenya parser uses a named tolerance constant **3.0 KSh million** and records it in metadata; docs clarify only whitespace/case name variants are accepted.
- Expanded negative tests cover BEA missing header/year, empty rows, wrong units, non-numeric values, duplicate ALL_AREAS member, count mismatch, duplicate output key, SHA mismatch; Kenya non-numeric/name/count/residual/duplicate row errors; PURR missing columns, duplicate geo key and NaN values; source-alias validation and negative missing-member case. Iteration test suite: **11 passed**.
- Documentation fixes: Chinese README link added; `docs/iterations.md` updated (CLI parameters, tolerance, wording, full `tests/iterations` command); round docs cleaned of internal workspace paths, typos and count wording; `metadata/release_policy.csv` saved without BOM; candidate manifest and round-08 notes now explain 29 indexed files (including five raw snapshots) + manifest itself.
- Independent code review recheck on final HEAD `769e953`: all its findings M-01..M-03, L-01..L-05 and N-01 closed, **11 passed** test run, PURR real replay still exact.
- Independent documentation review recheck: F-01..F-08 closed or handled; its remaining F-10 wording issue was fixed in Round 07 text.

## Final regression

In addition to 11 targeted iteration tests, the full repository suite passed **221 tests** after the first fix batch (and is re-run after the final negative-test addition for the exact final count in Round 10). All warnings are openpyxl `datetime.utcnow()` deprecation notices. The independent data recheck found no data corruption or unexplained mutation.

## Residual limitations carried to Round 10 / future work

- The published `v0.1.0` release still contains the original PURR attachment with the 51 alias-overlap rows; corrected v2 exists only in the internal extension and must be used in a future versioned release, not by mutating `v0.1.0`.
- New BEA/Kenya tables are candidates and are not integrated into formal v2 counts; the two national estimates remain internal-only because reuse terms are unclear/restricted.
- Existing frozen coverage gaps (e.g. 258 missing national entity-years, sparse ADM2/3 strict data) remain real data availability limitations; they are now explicitly tracked with dispositions and sources.
