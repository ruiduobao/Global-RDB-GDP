# Verification / 独立复测

[metadata/verification.json](../metadata/verification.json) records the machine-readable output from the latest local check. The program separates static metadata and documentation validation, local recomputation from a supplied clean-table root, packaged-asset verification, and optional read-only public URL checks. It does not call `git` or `gh`, upload files, or write to the checked data directories.

## Commands

From the repository root:

```sh
python -I -B -X utf8 metadata/verify_sources.py --selftest
python -I -B -X utf8 metadata/verify_sources.py --json-out verification-local.json
```

Full v0.2.0 verification against the synchronized manifests and supplied local clean-table root:

```sh
python -I -B -X utf8 metadata/verify_sources.py \
  --data-root PATH/TO/local-panel \
  --distribution metadata/distribution.csv \
  --members metadata/members.csv \
  --require-distribution \
  --json-out verification-local.json
```

To verify an unpacked release directory and all 33 asset files as well:

```sh
python -I -B -X utf8 metadata/verify_sources.py \
  --data-root PATH/TO/local-panel \
  --release-dir PATH/TO/release-directory \
  --require-distribution \
  --json-out verification-local.json
```

`--release-dir` contains `distribution.csv`, `members.csv` and `assets/`. `--distribution` and `--members` can instead point to matching manifests elsewhere. Add `--online --timeout 25` only for a read-only public URL check. `--data-root` uses the relative `snapshot_path` entries in `metadata/tables.csv`, such as `01_national/clean/wdi.parquet`, and ignores nested QA copies with the same filename. Public URL reachability is informational; it does not establish redistribution rights.

## Local check result

The v0.2.0 local verification passed with zero failures on the synchronized final state (generated 2026-12-16). Its exact scope and timestamp are stored in `metadata/verification.json`. This run does not perform an online URL check.

- **Metadata structure:** 66 source records, 78 upstream relationship edges, 16 tables, 17 `(table_id, source)` coverage rows, and 99 file-level policy items (55 `allow`, 44 `hold`) in the v0.2.0 release state. IDs, citation keys, DOI syntax, official URLs, tie-out totals and relationship endpoints passed. No unresolved absolute paths, broken local documentation links or missing required fields were found.
- **Semantic checks:** 10 of 10 negative tests passed. They check rejection of forbidden internal identifiers, absolute paths, unresolved placeholders, release-manifest schema/count/member errors, digest mismatches, provenance mismatches, and mismatched source bindings.
- **Measured coverage:** all 16 clean tables and 17 table-source rows matched [metadata/coverage.csv](../metadata/coverage.csv) on row count, actual year set, level counts, measure counts, status counts, zero-value counts and negative-value counts. The total was **9,480,203 rows**. The table-to-source, citation, identifier and overlap fields in [metadata/tables.csv](../metadata/tables.csv) passed the same check.
- **Zero values and negatives:** formal QA flagged **36,839** rows as `zero_value_review=True`: **GDP 479** and **GVA 36,360**. The raw count of `value==0` across the clean tables is larger (41,235); zeros are not interchangeable with missing values and are not automatically usable reported amounts. Negative values total 1,204 across the clean tables. See [docs/methods.md](methods.md).
- **Exact-path resolution:** a same-named Parquet in a nested QA directory was ignored; only the supplied panel-root relative path was selected.
- **Final distribution manifests:** the v0.2.0 [metadata/distribution.csv](../metadata/distribution.csv) contains **55 rows for 33 distinct attachments** (26 clean/direct assets and 7 raw ZIPs); [metadata/members.csv](../metadata/members.csv) contains **29 original members across 7 raw ZIP archives**. All 33 asset files in the separately supplied release directory matched their manifest sizes and SHA-256 values. All 55 rows matched the reviewed policy status and provenance. The 26 non-ZIP direct assets and the 7 raw source ZIPs are distinct kinds; repeated rows for ZIP members share one outer ZIP signature and are not duplicate attachments. The source registry has 66 rows including the two new sources (US BEA Regional Accounts and Kenya KNBS GCP via HDX). Running the full commands above against the synchronized v0.2.0 manifests reports 66 sources, 99 policy items (55 `allow`, 44 `hold`), 55 manifest rows, 33 assets (26 clean, 7 raw), 29 members, and zero failures.
- **Interpretation of coverage:** internal research coverage, repository code and downloadable assets have separate scopes. A table in the source catalog, a coverage flag, or an eligible source does not itself mean that an attachment has been published. Consult the actual distribution manifest and release, not this verification report, for available files.

## Interpretation limits

Passing metadata checks means the documentation agrees with the measured archived clean tables and that the recorded checks resolve. It does not validate every numerical value against original provider releases, prove complete jurisdiction, year or industry coverage, establish source independence, remove overlap between compilers, or grant redistribution rights. Source-specific terms must still be followed; a URL that returns 403 can reflect bot protection rather than a removed page. See [docs/sources.md](sources.md), [DATA_LICENSES.md](../DATA_LICENSES.md) and [docs/methods.md](methods.md).
