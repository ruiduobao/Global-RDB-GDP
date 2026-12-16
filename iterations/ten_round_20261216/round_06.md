# Round 06 — coverage delta, cross-check and issue tracking

Date: 2026-12-16.

## Baseline retained

Frozen `formal_final_20261215_v2` strict coverage is unchanged: 7,324 / 7,582 national entity-years (220 baseline entities); strict subnational GDP exists for 76 level-1, 7 level-2 and 2 level-3 entities. The 16-table coverage tables and 31,220-row gap matrix are not rewritten by the iteration candidates.

## Covered by new candidates (separate from baseline counts)

- **US BEA CAGDP1**: 51 state/DC geographies and 3,127 county-equivalent geographies, 2001–2025, two price bases (current USD; chained 2017 USD), 158,184 rows, no duplicate key. Relative to frozen v2, which has no level-2 GDP for USA, this adds a **level-2 official-estimate candidate covering 3,127 geos and 25 years**. It also overlaps existing state/Eurostat/OECD/DOSE information and adds a 2025 official county/state source; no strict count is claimed until integration.
- **Kenya KNBS GCP**: 47 counties, 2013–2017 current and 2017 constant, 282 total rows plus 1,692 native activity rows. All five current years already appeared in baseline DOSE level-1 support for KEN (1992–1999 and 2013–2017), so it adds official source provenance, constant-price comparison and activity detail rather than new calendar-year coverage. Measure is GCP (county GVA-type sum excluding national product taxes), not market-price GDP; no strict GDP claim.
- **CUW 2025 / NCL 2025 non-strict national estimates**: two internal-only candidates already recorded in Round 02; strict national coverage remains 0 change.

## Issue tracker after Round 06

See `issue_register.json`. Closed/documented items: F01, COV-01, COV-04, F06, QA-03, QA-01 repaired in new candidate (original frozen release asset untouched). Open residual items: QA-02 full versioned rebuild, F03 registry completeness, F04 GSM workbook note, F07 DOSE year wording, plus integration/release steps. QA-01 remains high until the corrected PURR v2 candidate is used by any future release rather than the original attachment.

## Cross-check limits

- Candidate coverage is reported by `entity/level/year/geo_id` within each source; geo_ids are not yet matched one-to-one across DOSE/OECD/BEA, so no `net new unique places` is claimed.
- No coverage flag, row count or sum from a candidate is appended to the frozen 16-table figure; coverage delta is informational until Round 08/09 integration review.
