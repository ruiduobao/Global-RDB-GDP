# Round 10 — final verification, archive and merge to main

Date: 2026-12-16.

## Final validation before merge

- Full repository tests: **224 passed**, 162 warnings (all openpyxl `datetime.utcnow()` deprecation warnings) in about 60 seconds.
- Iteration-specific tests: **11 passed** (synthetic full-negative coverage plus source-alias members).
- Static metadata/release check: **pass**, 0 failures; 7 source aliases validated; 64 sources; 16 tables; 17 table-source rows; 78 edges; 91 release-policy items (49 allow / 42 hold); 49 manifest rows; 27 attachments; 29 raw members. Full offline check with `--data-root` and `--release-dir` also passed earlier (16/16 table coverage recomputation, 27/27 assets, 10/10 semantic negative tests).
- Independent data recheck: BEA raw-vs-candidate exact 158,184 cells; Kenya 282 totals + 1,692 activity rows exact, max rounding residual 3 KSh million; PURR v2 exact partition 23,742 = 23,691 + 51 with zero duplicate detail keys; extension manifest 29 files exact hashes/bytes; published 27 assets unchanged.
- Git history scan: no absolute Windows drive paths, POSIX user paths, GitHub tokens, private keys or AWS key patterns in any commit diff; current tracked tree has no such path/credential patterns (only ignored `__pycache__` generated during tests was removed).
- Working tree clean before merge; no raw/candidate parquet/xlsx/zip files were added to Git (only code, tests, docs and safe metadata).

## Changes merged into `main`

The branch `iteration/ten-round-gdp-20261216` contains rounds 01–10 with commit-per-round (and extra round-09 audit-fix commits). It is merged into `main` and pushed to the existing private GitHub repository `ruiduobao/Global-RDB-GDP`. The previous `main` commit `15a2d55` remains the baseline and the published `v0.1.0` release is **not overwritten or silently replaced**.

## Final data status

- Frozen v2 baseline: 16 tables, 9,480,203 rows, 31 long partitions, 223 baseline + 24 OBS entities; strict national GDP 7,324/7,582 entity-years (220 entities), remaining 258 gap entity-years fully dispositioned.
- New internal extension `13_iteration_collection` (not in v2 or release):
  - US BEA CAGDP1: 158,184 rows; 51 state/DC + 3,127 county-equivalent geographies; 2001–2025; current and chained-2017 USD; public-domain official estimates, not yet integrated.
  - Kenya KNBS GCP: 282 total rows + 1,692 activity rows; 47 counties; 2013–2017 current and 2017 constant; CC BY; GCP≠market-price GDP.
  - Indonesia PURR fixed-2000 candidate v2: 23,691 retained + 51 quarantined overlap rows; internal corrected version; frozen original and release v0.1.0 unchanged.
  - National-gap candidates: 2 non-strict 2025 official estimates + 17 fiscal-year auxiliary rows; internal only (licence restrictions).
- Real residual limitations: 258 national gap entity-years (including 68 special UN component-scope rows); sparse strict subnational coverage (76/7/2 level-1/2/3 entities); licenses/terms and versioned integration for BEA/Kenya not yet in release; old release still contains original PURR candidate; 2026 forecasts and estimates are never counted as strict history.

## Next external steps (not performed in this ten-round code merge)

- A future data release (e.g. v0.2.0) should replace the old PURR fixed-boundary attachment with the corrected v2 candidate, then add BEA/Kenya candidates only after an explicit versioned distribution/licence review; do not mutate `v0.1.0`.
- Continue collecting additional countries/levels using the tracked gap dispositions and prioritized source backlog; no unsupported estimate is promoted to strict statistics.
