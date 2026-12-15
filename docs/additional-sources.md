# Additional sources — portable cleaning modules

This page documents cleaning algorithms for additional GDP/GVA sources in `pipeline/additional_sources/`, with synthetic tests in `tests/additional_sources/`. The repository stores **code, synthetic tests and input contracts only**: no third-party data, restricted amounts, download code, papers or private paths are included. These modules are not a complete end-to-end rebuild and do not replace the 16-table metadata inventory.

## Modules and validation scope

| Module | Required user-supplied inputs (relative to `--root`) | Validation scope |
|---|---|---|
| `unsd_imf_clean.py` | M49 reference; UNSD AMA UN2/UN6 workbooks; IMF DataMapper country and NGDPD/NGDPDPC/PPPGDP/PPPPC JSON | UNSD 153,202 and IMF 26,505 rows matched the reference snapshot in the recorded run. |
| `oecd_regional_clean.py` | OECD SDMX-CSV GDP/GVA files and regional/activity codelists; optional metadata workbook | Country subset AUT/AUS (30,954 rows) matched the reference snapshot; full-size inputs were not run in that check. |
| `asia_kidb_geda_clean.py` | Asia manifest, raw GEDA/KIDB tables and KIDB economy codelist | GEDA 2,741 + KIDB 19,861 rows matched the reference snapshot. |
| `gennaioli2014_clean.py` | Supplementary workbook with the three required sheets | 5,258 rows matched; header-swap and price-label checks are documented in source metadata. |
| `ardeco_clean.py` | Normalised manifest plus raw variable CSVs | Synthetic tests only; full real-input comparison not performed here. |
| `cepalstat_latam_clean.py` | Config JSON, indicator catalogue and per-indicator payloads | Synthetic tests only; full real-input comparison not performed here. |
| `china_internal_contract.py` | In-memory DataFrames conforming to the field contract | Contract and algorithm demo only; no real inputs or internal metadata included. Internal China data remain restricted. |

## Tests and limitations

Run from the repository root:

```bash
python -I -B -m pytest -p no:cacheprovider -q tests/additional_sources
python -I tests/additional_sources/test_smoke.py
```

The synthetic tests exercise amount scaling, derived-sector completeness, tax-row separation, forecast/estimate flags, missing/unknown geography handling, missing-value rejection and ARDECO total/sector/auxiliary routing. They do not replace a full run against licensed inputs. In the development snapshot, the recorded tests reported 18 pytest passes and 49/49 standalone smoke checks. A real-input QA comparison is not bundled and is not necessary to run the repository tests.

Known limits: download/fetch/extract scripts and ledgers are not bundled; ARDECO and CEPALSTAT need the adapters noted above; GEDA metadata notes/native labels are not exhaustively identical even where the seven-key values, amounts, status and source level match; OECD real-input validation used a country subset rather than full-size bulk files.

## Dependencies and rights boundary

Dependencies are listed in [requirements.txt](../requirements.txt). Legacy `.xls` inputs may additionally need `xlrd`. Shared code is project code only; third-party data remain under their providers' terms and must be obtained separately. Row-level rights flags are preserved where the cleaner sets them:

- GEDA: redistribution prohibited; free use with citation only.
- KIDB: terms allow attribution-based use but reserve third-party content. The full table is on hold and must not be published; a cleared ADB-only subset requires separate review. See [DATA_LICENSES.md](../DATA_LICENSES.md).
- CEPALSTAT: restricted non-commercial use; redistribution or derivative works require authorization.
- China: contract/algorithm only; no real internal data or rights are conveyed.

The modules are not approved distribution assets; availability is governed only by [metadata/distribution.csv](../metadata/distribution.csv). For full citations and source-specific caveats, see [docs/sources.md](sources.md) and [metadata/sources.csv](../metadata/sources.csv).
