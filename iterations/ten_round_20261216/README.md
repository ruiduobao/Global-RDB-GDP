# Ten-round Global-RDB-GDP improvement cycle (2026-12-16)

This directory records a ten-round audit, collection, correction and verification cycle carried out on branch `iteration/ten-round-gdp-20261216`. The branch starts from the previously verified `main` commit `15a2d554750af966cc9f6c536b000005b97cd644`, which includes the `v0.1.0` data release. The later `v0.2.0` release supersedes `v0.1.0` as the current version; `v0.1.0` is retained only as history and this directory preserves the round-by-round record of how the corrected candidates were produced.

## Invariants

- The frozen `formal_final_20261215_v2` data and the verified `v0.1.0` release are the baseline; subsequent rounds do not overwrite them silently.
- New source material is acquired into separate new directories. Downloaded archives and third-party code are untrusted data; no downloaded code is executed or imported.
- Reported, compiled, estimated, modeled, interpolated and forecast values remain distinct. Missing values are not filled with zero.
- Additional statistics are accepted only when their exact source, vintage, coverage, unit, price basis, geography and licence are recorded.
- Each round records findings, repairs, tests and limits, with a traceable Git commit.

## Round register

| Round | Focus | Evidence |
|---|---|---|
| 01 | Frozen-baseline audit, global gap register, external source discovery | `round_01.md` |
| 02 | National GDP/GVA gaps and newly acquired national accounts | `round_02.md` |
| 03 | Subnational (ADM1–ADM3) gap filling and candidates | `round_03.md` |
| 04 | Quality corrections: keys, levels, prices, statuses, duplicates | `round_04.md` |
| 05 | Portable pipelines, input contracts and tests for new sources | `round_05.md` |
| 06 | Recomputed coverage, cross-checks and closed issue tracking | `round_06.md` |
| 07 | Licence, version, metadata and distribution audit | `round_07.md` |
| 08 | Candidate integration, gap report and documentation updates | `round_08.md` |
| 09 | Independent review, forced rework and full regression | `round_09.md` |
| 10 | Final signature verification, archive and merge to main | `round_10.md` |

Detailed working outputs, including large evidence tables and local paths, remain in the internal panel workspace outside this code repository.
