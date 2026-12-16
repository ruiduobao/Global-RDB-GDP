# Maintenance / 维护说明

This page describes a dated snapshot and how to rebuild/check it. **Downloadability is determined only by actual attachment rows in [metadata/distribution.csv](../metadata/distribution.csv) and the corresponding release**, never by coverage rows, coverage flags or rights-eligible items alone. [metadata/release_policy.csv](../metadata/release_policy.csv) records file-level `allow`/`hold` decisions; [metadata/members.csv](../metadata/members.csv) records raw ZIP members. Repository-wide code licensing and source-specific rights remain separate.

## Updating a source or table

1. **Identify the version and scope.** Record provider, exact title, version, source year range, official landing URL, direct dataset URL if applicable, DOI (or state that none is verified), publication/update date and actual access date. Keep article DOIs, method-note DOIs, demo deposits and bulk-data DOIs separate. When a description disagrees with measured years, record both (for example DOSE v2.18 description 1953–2019 vs CSV 1953–2020).
2. **Check evidence.** Prefer official provider pages, API metadata and archived snapshots. If a page is unavailable or under maintenance, record date and outcome; do not claim current availability. Preserve version-specific notes for superseded versions and never assign the latest DOI to an earlier/auxiliary version.
3. **Compare content.** Check units, currency/scale, price basis, missing codes, zeros, negatives, native status flags, sector definitions, geographic classification/boundary vintages, parent links and derived formulas. Keep observed, derived, estimated, filled, backcast and forecast values distinct. Treat industry GVA or model-filled per-capita values as neither GDP totals nor reported observations.
4. **Update mapping, coverage and policy together.** Rebuild/update [metadata/sources.csv](../metadata/sources.csv), [metadata/tables.csv](../metadata/tables.csv), [metadata/coverage.csv](../metadata/coverage.csv), [metadata/release_policy.csv](../metadata/release_policy.csv), [metadata/upstream_edges.csv](../metadata/upstream_edges.csv), [docs/sources.md](sources.md), [docs/methods.md](methods.md) and [docs/field-dictionary.md](field-dictionary.md). `coverage.csv` and the separate project coverage-export flags measure source presence, **not downloadability**. Do not create private absolute paths or internal process labels in public metadata.
5. **Review file-level and source-level rights.** For each proposed asset, match its path/source/scope to an `allow` row in the rights policy and require a compatible source-level status. GADM-derived fields, embargoed/third-party content and restricted upstream inputs stay on hold. Shared DOSE/GSM and Kummu exports are reduced versions with restricted geography removed, not the full catalog tables. PURR fixed-2000 and native candidates are separate versions; BPS Terms of Use clause 13 per-publication citation applies additionally. Unknown or conflicting rights remain excluded.
6. **Package and register only real attachments.** [metadata/distribution.csv](../metadata/distribution.csv) follows [tools/download.py](../tools/download.py). A clean asset has one row; a raw ZIP may have **one row per member** with the same outer asset name, size, SHA-256 and member count, in which case each row has its own `relative_path`, original size/SHA-256 and provenance, duplicated consistently in `metadata/members.csv`. Never edit the distribution manifest outside the packaging workflow; never add hold/unlisted items, blank attribution/licence fields or misaligned columns. Re-run packaging when the final allowlist changes.

## Rebuild and verification commands

The metadata generator accepts any local snapshot root outside the repository. It expects the relative clean-table paths, `92_catalog/source_registry.json`, `92_catalog/clean_table_inventory.csv`, `92_catalog/same_source_edges.csv`, and optionally `97_distribution/rights/final/allowlist.csv`. It writes no source paths into the repository.

```sh
python -I -B metadata/build_metadata.py --data-root PATH/TO/snapshot
python -I -B metadata/verify_sources.py --data-root PATH/TO/snapshot \
  --json-out metadata/verification.json
```

To verify an actual packaged directory (distribution, members and assets), point to the directory containing `distribution.csv`, `members.csv` and `assets/`:

```sh
python -I -B metadata/verify_sources.py \
  --release-dir PATH/TO/package \
  --json-out metadata/verification.json
```

To check a manifest stored elsewhere without a full package, or require non-empty assets:

```sh
python -I -B metadata/verify_sources.py \
  --distribution PATH/TO/distribution.csv --members PATH/TO/members.csv \
  --require-distribution
```

Run the pure synthetic negative tests, optional real-data recomputation and read-only public link checks:

```sh
python -I -B metadata/verify_sources.py --selftest
python -I -B metadata/verify_sources.py --data-root PATH/TO/snapshot --online --timeout 25 \
  --json-out metadata/verification.json
```

The verifier checks static metadata, source/table/citation/DOI fields, policy-to-source compatibility, manifest-to-policy fields, raw member consistency and packaged assets. Synthetic negative tests cover a mixed-in hold table/source, wrong manifest header/columns, empty attribution, industry-as-GDP, model-fill-as-amount, member count/digest mismatch and manifest/policy source mismatch; they need no internal data and work in a fresh clone. Online checks test URL reachability only and are not authorization evidence: HTTP 200 does not grant rights, and HTTP 403 does not remove them.

## Known version and provenance cautions

- **CEPALSTAT:** frozen API v2.0.0 extract on 2026-12-15, 74 of 78 indicators; indicator update dates vary; 11 countries, level 0/1; Ecuador 4951/4955 conflicts isolated. Website terms are restrictive; not in the release manifest.
- **ARDECO:** clean tables use NUTS 2024 only; NUTS 2016/2021 are comparison-only. Metadata last batch 2026-11-17; API export 2026-12-15. Zenodo 17244367 holds demo tables only; dataset licence unconfirmed; method-note rights separate.
- **DOSE/GSM:** full clean `dose_gsm_gdp_panel.parquet` contains GADM-derived fields and is on hold. Only the economy-key derived export (GADM fields blanked, `level=-1`, values/status unchanged) is eligible; GADM lookup and GADM workbook are withheld. GSM `filled` remains model prediction; GSM observed input uses DOSE v2.14, not v2.18.
- **Kummu:** full clean table contains GADM-derived parent fields and is on hold; only the no-parent derived export (parent fields dropped/blanked, values/status unchanged) and raw tabulated CSVs are eligible. The GADM workbook remains withheld.
- **KIDB/DIVIPOLA:** the 52-provider full KIDB table remains on hold; the separately reviewed ADB-only subset (77 rows, all `DATA_SOURCE=Asian Development Bank`; 76 `estimate_adb` + 1 `estimate_provisional`, estimates not reported actuals) is eligible as separate files with ADB/content-provider attribution. DIVIPOLA gdxc-w37w is a separate CC BY-SA 4.0 geographic code reference (attribution/share-alike), not a GDP amount source.
- **PURR/BPS:** in v0.2.0 the corrected fixed-2000-boundary v2 candidate (23,691 rows, 57 columns, including `qa_version`, `qa_note` and `qa_multi_identity_code`; 51 alias-overlap rows across 11 district-years quarantined and not distributed) and the native candidate (31,030 rows, 64 columns; 4 malformed header rows quarantined) are eligible but separate; never mix or sum them. The pre-v2 fixed-boundary candidate (23,742 rows, 54 columns) is retained only in historical v0.1.0 and is held out of v0.2.0. BPS clause 13 per-publication citations apply.
- **Zero and forecast review:** formal QA zero-review count is 36,839 rows (GDP 479; GVA 36,360), different from a raw scan of all `value==0` rows. Re-run data QA before changing it. Re-check 2026 forecast handling on refresh.
- **NZL example:** 2020 level-1 New Zealand has 58 raw source codes (28 OECD including 14 TL2/TL3 alias pairs, 15 DOSE, 15 KIDB); collapsing the alias pairs gives 44 source codes/groups, not 44 jurisdictions. Do not sum across sources.
