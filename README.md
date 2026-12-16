# Global-RDB-GDP

[中文入口](README.zh-CN.md)

Global-RDB-GDP is a source-aware catalog of national and subnational GDP and gross value added (GVA) data, with partial reproducible code. The reference inventory documents **16 cleaned source tables**, plus separate extension candidates for Brazilian and Colombian municipalities and an Indonesian district panel (PURR). It is not one harmonised global estimate, is **not gridded**, does not cover every jurisdiction, year or sector, and has no standalone website.

## Access and licence status

**Downloadability is determined only by the actual attachment rows in [metadata/distribution.csv](metadata/distribution.csv) and the corresponding GitHub Release.** The 16-table catalog and [coverage](metadata/coverage.csv) are not downloadability lists: a row or `true` flag there records source coverage, not an offer to download. [Release policy](metadata/release_policy.csv) records rights decisions (`allow` or `hold`) separately from packaging; `hold` items are not downloadable. Review the manifest's actual rows, version, attachment name and checksum before use.

The [actual manifest](metadata/distribution.csv), [members table](metadata/members.csv) and [release policy](metadata/release_policy.csv) record the current packaged assets, raw ZIP members, rights decisions and withheld items. The obtainable set distinguishes original/raw files, format-converted copies (for example GSM economic worksheet XLSX→CSV), row-selected subsets (the separately reviewed 77-row ADB-only estimate subset, not full KIDB) and cleaned/derived tables; these are not interchangeable and each asset is listed individually. Municipal data clearance is limited to a separate DIVIPOLA geographic code reference, not the DANE GVA table. Later manifest updates can add or change assets; always check actual rows. Shareable DOSE/GSM and Kummu assets are reduced derived exports, not the full clean catalog tables. See [sources and release boundary](docs/sources.md), [DATA_LICENSES.md](DATA_LICENSES.md) and [downloads](docs/downloads.md).

Repository code is not granted an additional licence at this time. Source-specific rights and attribution requirements are recorded in [DATA_LICENSES.md](DATA_LICENSES.md), [docs/sources.md](docs/sources.md) and [metadata/sources.csv](metadata/sources.csv). Online link reachability is not authorization evidence; public availability of a source does not automatically permit redistribution.

## Start here

- [Methods and interpretation](docs/methods.md): status, GVA/GDP, zero and missing values, forecasts, geographic levels, overlap and the NZL 58→44 alias example.
- [Sources and citations](docs/sources.md): per-source references, official URLs, DOI or product IDs, versions, evidence, rights and file-vs-source boundaries.
- [Field dictionary](docs/field-dictionary.md): clean fields, metadata fields and release-manifest semantics.
- [Machine-readable table map](metadata/tables.csv), [measured coverage](metadata/coverage.csv), [source registry](metadata/sources.csv), [release policy](metadata/release_policy.csv), [actual distribution](metadata/distribution.csv), [members](metadata/members.csv) and [upstream relationships](metadata/upstream_edges.csv).
- [Downloads and verification](docs/downloads.md), [independent metadata/data/release check](docs/verification.md) and [maintenance](docs/maintenance.md).
- [Reproduction](docs/reproduce.md) (partial: six cleaned main tables), [rebuilding four distribution tables from raw archives](docs/from-archives.md), [country annual wide tables](docs/country-tables.md), [coverage flag export](docs/coverage-export.md), [ADB-only KIDB subset validation](docs/adb-subset.md), [Indonesia PURR tools](docs/indonesia.md), [Indonesia PURR/BPS citations](docs/indonesia-sources.md), [integration pipeline](docs/integration.md), [additional-source cleaning modules](docs/additional-sources.md), [iteration collection parsers](docs/iterations.md) and [maintenance tools](docs/maintenance-tools.md). These components do not together form a complete one-command rebuild.

## Essential cautions

The coverage audit uses 223 baseline statistical entities, including territories and other economies; they are not 223 sovereign states. Its window is 1992–2026, while each table has its own actual years. A `level` of `-1` marks an unconfirmed or statistical/special geography and is not a lower administrative level. GDP, GVA, per-capita and per-worker values are distinct; 2026 rows in the catalog are forecasts, not observed annual GDP. Multiple sources and price bases can exist for the same entity-year: **never add or average directly across sources, prices, units, levels or sectors**. Formal QA marks 36,839 zero-value review rows (GDP 479; GVA 36,360); zeros are not interchangeable with missing values and are not automatically usable reported amounts.

Cite the original data providers and the exact version used. Citations and evidence are given in [docs/sources.md](docs/sources.md); no repository DOI is asserted.
