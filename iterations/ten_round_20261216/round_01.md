# Round 01 — baseline audit and global gap register

Date: 2026-12-16. Baseline commit: `15a2d554750af966cc9f6c536b000005b97cd644`; branch `iteration/ten-round-gdp-20261216`.

## Verified baseline

- Frozen `formal_final_20261215_v2`: 16 clean tables, **9,480,203 rows**, 31 physical long-table parts, 223 baseline entities plus 24 observed/historical entities (247 total catalog entities).
- Independent full recomputation from all 31 long parquet parts reproduced all `93_coverage` tables with zero differences (45 overview rows × 8 indicators = 360 overview cells; 892 entity-level rows; 31,220 matrix cells).
- Strict statistical national GDP (level 0, 1992–2025): **7,324 / 7,582 entity-years**, **220 baseline entities** with any year, **258 missing entity-years** over 37 entities. `UN:835` and `UN:836` account for 68 of the missing years and are level `-1` UNSD component scopes, not national totals; excluding these special scopes leaves 35 country/territory entities and 190 missing country-years.
- Subnational strict coverage is sparse: level 1: **76 entities**, level 2: **7**, level 3: **2**. The broader "77 entities with some regional amount" flag includes one GVA-only entity and derived/sector-only support; it is not a strict subnational GDP count.
- 64 source records, 78 upstream edges, 91 release-policy decisions (49 allow, 42 hold), 27 published attachments, 7 raw ZIP archives, 29 raw ZIP members. A fresh read of local files reproduced the counts and hashes of the verified `v0.1.0` release.
- The frozen data and release are not overwritten. The local baseline hash manifest is in the internal round-01 directory.

## Confirmed defects or documentation issues

| ID | Severity | Finding | Status / round |
|---|---|---|---|
| QA-01 | high | PURR fixed-2000-boundary candidate (also in `v0.1.0`): 10 bps codes have 2 district-name IDs; 4 groups overlap in years (`1304`, `2102`, `7103`, `7602`), totaling **51 rows / 11 district-years / 38 duplicate `bps_code×year×sector×price×unit` rows**. Example 1304 has identical 2008 totals but different 2009 values under old/provisional and new/reported labels. | Open; new corrected candidate and conservative quarantine design in round 04. Quarantining overlapping rows leaves 23,691 rows and zero duplicate five-tuples; no invented boundary merge. Frozen files unchanged. |
| COV-02 / QA-02 | medium | Blank `entity_key` rows: 4,510 total in integration, of which 2,421 level 0–3 are **model/per-capita** DOSE/Kummu rows, not GDP amounts; only 24 DOSE BES compiled amount rows (2012–2019, level `-1`) have usable amounts. | Open; mapping/reporting correction in round 04/06. |
| COV-01 | medium | UN:835/836 have only level `-1` UNSD component records and always appear as level 0–3 gaps. | Explained in `docs/methods.md`; denominator retained. |
| COV-04 | medium | "77 entities with regional amounts" mixes strict GDP, derived complete groups, GVA totals and per-capita/model support; level-specific strict counts are much smaller. | Explained in `docs/methods.md`; coverage reporting to be updated in round 06. |
| QA-03 | low | A05 P3 summary reports `n_pairs_extended=1176`, but the extended detail table contains only P1/P2. Main P1/P2/P3 summary statistics reproduce. | Open; summary-column correction in round 04. |
| F01 | low | `docs/downloads.md` still said the release tag was a "planned target" after `v0.1.0` was published. | Fixed in round 01. |
| F03 | low | Seven rights-review umbrella/derived `source_id` keys (`WDI`, `EUROSTAT_NA`, `DOSE_GSM_PANEL`, `GSM_GDP_V1_0_CSV`, `PURR_IDN_PDRB_TOTAL`, `PROJECT_COVERAGE_FLAGS`, `GROUP_CODE`) are intentionally used in manifests but not registered in source metadata. Proposed additive registry rows/membership map avoid inventing upstream sources. | Open; register in round 07 without altering frozen data. |
| F04 | low | GSM workbook held record has a note saying its filename is recorded in the release manifest, although the workbook is deliberately excluded from packaging. | Open; metadata note correction in round 07. |
| F06 | low | Kosovo uses blank `iso3` in national WDI/Eurostat semantics and `XKX` working code elsewhere; this is deliberate, not a missing value. | Documented in `docs/methods.md`; keep frozen values unchanged. |
| COV-05/COV-06/COV-08 | low | Entity-code dictionary, status-map conditions and excluded-amount summary are incomplete in coverage docs/tables. | Open; rounds 04/06. |

An initial report of corrupted DIVIPOLA attribution (`Estadística`/`Códigos`) was disproved at raw-byte level: stored UTF-8 letters are `í` (C3 AD) and `ó` (C3 B3); the earlier claim was a terminal rendering artifact and was withdrawn.

## Data-source and gap findings for later rounds

- **US BEA CAGDP1**: official ZIP parsed as data only; 55 members, **3,130 county GeoFIPS**, 2001–2025, 19,487 data rows. Three line codes: real chained-2017 thousand USD, quantity index, current-dollar thousand USD. CAGDP2 has 3,130 counties with detailed industry lines and substantial suppression. BEA releases new 2025 county estimates, with revisions 2013–2024. County data support ADM2 candidate construction; BEA regional GDP for several territories is paused from 2023.
- **Kenya KNBS via HDX**: three XLSX files, **47 counties**, 2013–2017 current KSh million series, plus 2017 current and 2017-constant activity tables; HDX package license `cc-by`; content parsed as data only.
- **Eurostat metro**: `met_10r_3gdp`/`met_10r_3gva`, 319 `metroreg` units, 2000–2022 / 1995–2022. These are functional/statistical metro regions, **not administrative levels** and must not be added to NUTS3 or ADM tables.
- **Japan Cabinet Office**: FY2022 nominal prefectural accounts XLSX readable with 47 prefectures plus six designated cities; FY2011–2023 series page exists; overlaps OECD prefectural coverage and needs separate provenance if used.
- **Thailand**: one province sample CSV verified (21 activities, BE2555–2567 = CE2012–2024, million baht); full 77-province batch and licence verification remain open.
- **National gaps**: only two additional official non-strict 2025 candidates were found from official online sources: one Curaçao 2025 estimate (CBS mark `*`) and one New Caledonia 2025 rapid estimate (CEROM/ISEE mark `e`). Their exact values, quotes and licence restrictions stay in the internal restricted candidate workspace, not in the repository. Gibraltar has 15 fiscal-year factor-cost values (2011/12–2025/26), including preliminary/forecast flags, but fiscal years cannot be silently mapped to calendar years. Isle of Man provides only a fiscal-year value; French Saint-Martin has a 2019 level, which is not a missing year. These are candidate/auxiliary evidence, not strict coverage.

## Reproducibility and independent checks

- Round-01 working outputs: the internal panel workspace (outside this repository; large evidence is not committed to Git).
- Independent audits recomputed counts and hashes; audit tooling's own false positives were rejected with byte-level evidence.
- Every reported round was run through first delivery and follow-up rework or a direct coordinator verification where the provider failed; scripts and intermediate JSON are retained in the internal workspace.
- In this round, repository changes: corrected `docs/downloads.md`; clarified special entity codes, the UN accounting scopes, intentional blank identifiers and the subnational coverage pyramid in `docs/methods.md`; added the iteration register.

## Open work moved forward

1. **Round 02**: add a clearly labelled non-strict 2025 national gap candidate table (CUW, NCL) and fiscal-year auxiliary table; keep strict matrices unchanged and log all remaining gaps with reasons.
2. **Round 03**: build candidate pipelines for BEA US county GDP and Kenya county GCP; audit metro/Japan/Thailand without mislabelling statistical geographies.
3. **Round 04+**: fix PURR overlapping-ID candidate in a new version; document zero/duplicate checks; update coverage and registry; re-run tests and independent review before any future release.
