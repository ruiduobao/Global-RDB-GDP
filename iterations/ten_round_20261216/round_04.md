# Round 04 — data-quality repairs and remediation mappings

Date: 2026-12-16. Frozen `formal_final_20261215_v2` and published `v0.1.0` are unchanged.

## Repairs applied to candidate/internal outputs

### PURR fixed-2000-boundary candidate v2 (new version)

- Confirmed on actual source and candidate files: ten bps codes have two district-name-derived geo_ids; four groups have overlapping years (`1304`, `2102`, `7103`, `7602`): **51 rows, 11 district-years, 38 duplicated rows covering 19 duplicated `bps_code×year×sector×price×unit` keys**.
- Created new `idn_purr_pdrb_total_2000bounds_candidate_v2.parquet/.csv` with **23,691 rows** after quarantining all rows in the overlapping year sets (51 rows preserved separately with explicit reason flag). No retained value changed; zero duplicate keys after repair. The source lacks a verified boundary concordance for conflicting values, so no heuristic canonical merge was invented.
- The original candidate, existing B04 metadata and published release attachment are untouched. A future release must point to this v2 candidate and explicitly disclose the alias-overlap limitation.
- New metadata records the 10 multi-identity bps codes and warns that `bps_code` is not a time-invariant panel identifier; only the retained rows in non-overlapping years are safe for same-year sums.

### A05 cross-source summary fix

- Confirmed QA-03: P3 is a `candidate_diagnostic` pair with no row in the extended detail table (`02b_pairs_entity_year_extended.csv`, 12,497 rows, P1/P2 only), while the summary had copied 1,176 into `n_pairs_extended`.
- Patched the internal A05 amount-check script in the extension workspace to fill `n_pairs_extended` only for strict-tier pairs, and corrected the existing summary output: P3 now blank; P1 remains 6,309 and P2 remains 6,188. Main P1/P2/P3 pair counts and statistics unchanged (5,997 / 6,076 / 1,176).

### Empty entity-key remediation map

- From actual frozen 90 long rows, identified all 4,510 blank-`entity_key` rows: 1,841 Eurostat `EU27_2020` aggregate rows (1,545 usable amounts, deliberately not an entity), 700 DOSE + 990 Kummu XKO model/per-capita rows, 500 DOSE XNC + 165 Kummu ZNC, 200 DOSE XAD + 66 Kummu XAD, 48 DOSE BES rows (24 compiled GDP + 24 per-capita).
- Wrote `entity_key_remediation_mapping.csv` mapping every blank-key row group to a proposed resolution: BES to existing `OBS:BES`; XKO model rows as working country code `XKX`; XNC/ZNC and XAD as proposed observed pseudo-entity keys; EU27_2020 excluded as a supranational aggregate. No strict coverage change is claimed, and frozen v2 is not edited here. This proposes a future versioned integration rebuild rather than silently mutating existing keys.

## Validation

- Round-04 test record in internal workspace: PURR input 23,742 → retained 23,691 + quarantined 51; retained rows equal original on all common columns; no duplicate key; A05 P3 extended blank; mapping covers all 4,510 frozen blank-key rows. Frozen v2 and v0.1.0 remain byte-identical (baseline manifest).
- Remaining low-severity metadata fixes (source-registry completeness, policy note, DOSE description year wording) are scheduled for round 07; full integration rebuild/coverage changes remain with rounds 06 and 08.
