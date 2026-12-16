import argparse
import csv
import json
import pathlib
import re
from collections import Counter, OrderedDict

root = pathlib.Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description='Rebuild repository metadata from a local snapshot tree with clean tables and 92_catalog.')
parser.add_argument('--data-root', required=True, help='Path outside the repository containing the snapshot clean tables and 92_catalog metadata.')
_args = parser.parse_args()
panel = pathlib.Path(_args.data_root).resolve()
if not panel.is_dir():
    raise SystemExit('Data root is not a directory')
regraw = json.loads((panel / '92_catalog/source_registry.json').read_text(encoding='utf-8-sig'))
reg = {s['source_id']: s for s in regraw['sources']}
assign = regraw['clean_table_assignments']
A = '2026-12-15'


def source(sid, **kw):
    s = reg.get(sid, {})
    title = kw.pop('title', s.get('title', ''))
    provider = kw.pop('provider', s.get('provider', ''))
    version = kw.pop('version', s.get('current_version', ''))
    years = kw.pop('source_years', s.get('year_coverage', ''))
    url = kw.pop('official_url', s.get('original_entry_url', ''))
    doi = kw.pop('doi', '')
    access = kw.pop('access_date', A)
    kind = kw.pop('source_kind', s.get('source_kind', ''))
    scope = kw.pop('data_scope', s.get('data_scope', ''))
    lic = kw.pop('license_status', s.get('license_status', ''))
    rights = kw.pop('rights_url', '')
    red = kw.pop('redistribution_status', s.get('redistribution_status', ''))
    citekey = kw.pop('citation_key', '')
    citation = kw.pop('citation', '')
    vnote = kw.pop('version_note', '')
    evidence = kw.pop('evidence_basis', '')
    tables = kw.pop('clean_tables', ';'.join(pathlib.PurePosixPath(x).name for x in s.get('clean_tables', [])))
    note = kw.pop('record_note', '')
    assert not kw, kw
    return OrderedDict(source_id=sid, citation_key=citekey, citation=citation, title=title, provider=provider,
                       version=version, source_years=years, official_url=url, doi=doi, access_date=access,
                       source_kind=kind, data_scope=scope, version_note=vnote, evidence_basis=evidence,
                       license_status=lic, rights_url=rights, redistribution_status=red,
                       clean_tables=tables, record_note=note)


WDI_TERMS = 'https://www.worldbank.org/ext/en/legal/terms-conditions/datasets'
UNSD_URL = 'https://unstats.un.org/unsd/snaama/Downloads'
EUR_TERMS = 'https://ec.europa.eu/eurostat/help/copyright-notice'
IMF_TERMS = 'https://www.imf.org/en/About/copyright-and-terms'
OECD_TERMS = 'https://www.oecd.org/en/about/terms-conditions.html'
AR_URL = 'https://territorial.ec.europa.eu/ardeco/explorer'
AR_API = 'https://territorial.ec.europa.eu/ardeco-api-v2/rest/export/'
JRC = 'https://publications.jrc.ec.europa.eu/repository/handle/JRC138212'
CC = 'https://creativecommons.org/licenses/by/4.0/'
GSM_URL = 'https://zenodo.org/records/25039427'
DOSE_URL = 'https://zenodo.org/records/24525752'
KUMMU_URL = 'https://zenodo.org/records/18429133'
S = []

for sid, tab in [('UNSD_AMA_UN6', 'Table 6 (constant 2020 USD)'), ('UNSD_AMA_UN2', 'Table 2 (current USD)')]:
    S.append(source(sid, citation_key='UNSD-AMA',
                    citation=f'United Nations Statistics Division. National Accounts Main Aggregates Database (AMA), {tab}. Data page snapshot January 2026; accessed 2026-12-15. {UNSD_URL}',
                    official_url=UNSD_URL, access_date=A,
                    version_note='Data page snapshot 2026-01; workbook years 1970–2024; cleaned table uses 1992–2024.',
                    evidence_basis='Official AMA download page, workbook 2/6 and source field dictionary; archived workbook and source manifest; no DOI found.',
                    license_status='needs_review', rights_url=UNSD_URL,
                    redistribution_status='needs_review_do_not_publish_until_confirmed',
                    clean_tables='unsd_ama.parquet',
                    record_note='UN Terms of Use linked from the data page; UNdata conditions alone do not establish AMA bulk redistribution rights.'))

S.append(source('WDI_WBC', citation_key='WDI',
                citation='World Bank. World Bank country directory (WDI API /country endpoint). Snapshot accessed 2026-12-15. https://api.worldbank.org/v2/country?format=json&per_page=400',
                official_url='https://api.worldbank.org/v2/country?format=json&per_page=400', access_date=A,
                version_note='API directory snapshot; no lastupdated field in the payload.',
                evidence_basis='World Bank API country directory response and archived JSON; used for entity resolution only.',
                license_status='verified_with_caveats', rights_url=WDI_TERMS,
                redistribution_status='allowed_with_attribution_and_conditions', clean_tables='',
                record_note='Identifier directory only; not a GDP amount source and not part of the clean WDI table.'))

for sid in sorted([x for x in reg if x.startswith('WDI_') and x != 'WDI_WBC']):
    code = sid.split('_', 1)[1]
    title = reg[sid]['title']
    short = title.split(': ', 1)[1] if ': ' in title else title
    api = reg[sid]['original_entry_url']
    S.append(source(sid, citation_key='WDI', title=title,
                    citation=f'World Bank. World Development Indicators (WDI): {short} ({code}). API snapshot, lastupdated 2026-11-11 where recorded in manifest; accessed 2026-12-15. {api}',
                    official_url=api, access_date=A,
                    version='WDI API snapshot; query date=1992:2026; lastupdated 2026-11-11 where recorded in manifest',
                    source_years='API query 1992–2026; cleaned WDI table observed 1992–2025',
                    version_note='API query date=1992:2026; lastupdated 2026-11-11 where recorded; cleaned series stop in 2025.',
                    evidence_basis='WDI API indicator metadata and archived JSON response; source manifest records retrieval date and checksum; clean rows have status=compiled.',
                    license_status='verified_with_caveats', rights_url=WDI_TERMS,
                    redistribution_status='allowed_with_attribution_and_conditions', clean_tables='wdi.parquet',
                    record_note='Some WDI indicators may be supplied by third parties with separate indicator terms; verify indicator metadata before redistribution.'))

S.append(source('REF_UNSD_M49', citation_key='UNSD-M49',
                citation='United Nations Statistics Division. Standard country or area codes for statistical use (M49), overview. Accessed 2026-12-15. https://unstats.un.org/unsd/methodology/m49/overview/',
                official_url='https://unstats.un.org/unsd/methodology/m49/overview/', access_date=A,
                version='Page accessed 2026-12-15', version_note='Mapping reference only.',
                evidence_basis='UNSD M49 overview page and archived HTML; used for identifier mapping.',
                license_status='needs_review', rights_url='https://unstats.un.org/unsd/methodology/m49/overview/',
                redistribution_status='needs_review_do_not_publish_until_confirmed', clean_tables='',
                record_note='Not a GDP amount source and not evidence of data licence for other UN data.'))

for sid in ['EUROSTAT_nama_10_a10', 'EUROSTAT_nama_10_gdp']:
    code = sid.split('_', 1)[1]
    title = reg[sid]['title']
    S.append(source(sid, citation_key='EUROSTAT-NA',
                    citation=f'Eurostat. {title} ({code}). JSON-stat API updated 2026-12-09; accessed 2026-12-15. https://ec.europa.eu/eurostat/databrowser/view/{code}/default/table?lang=en',
                    official_url=f'https://ec.europa.eu/eurostat/databrowser/view/{code}/default/table?lang=en', access_date=A,
                    version='Eurostat API updated 2026-12-09T23:00:00+0100',
                    source_years='API time dimension 1975–2025; cleaned table uses 1992–2025',
                    version_note='API updated 2026-12-09; full JSON-stat dataset downloaded 2026-12-15.',
                    evidence_basis='Eurostat JSON-stat API metadata and archived response; national accounts source dictionary; dataset code retained in clean rows.',
                    license_status='verified_with_caveats', rights_url=EUR_TERMS,
                    redistribution_status=('allowed_with_attribution_with_exceptions_xk_noncommercial' if sid in ('EUROSTAT_nama_10_gdp', 'EUROSTAT_nama_10_a10') else 'allowed_with_attribution_with_exceptions'),
                    clean_tables='eurostat_na.parquet',
                    record_note=('Clean eurostat_na.parquet contains 1,080 XK rows (non-commercial reuse limit; do not use commercially without clearance). CC BY 4.0 reuse policy with source acknowledgement, change indication and non-responsibility disclaimer; third-party material and non-EU/EFTA/candidate exceptions apply.' if sid in ('EUROSTAT_nama_10_gdp', 'EUROSTAT_nama_10_a10') else 'Eurostat reuse policy with attribution and change indication; exceptions include third-party material. Indicator metadata may include third-party material.')))

for sid in ['IMF_WEO_NGDPD', 'IMF_WEO_NGDPDPC', 'IMF_WEO_PPPGDP', 'IMF_WEO_PPPPC']:
    code = sid.split('_')[-1]
    api = reg[sid]['original_entry_url']
    S.append(source(sid, citation_key='IMF-WEO',
                    citation=f'International Monetary Fund. World Economic Outlook Database, October 2026: indicator {code}. DataMapper API (last modified 2026-10-08); accessed 2026-12-15. {api}',
                    official_url=api, access_date=A,
                    version='IMF WEO October 2026 (DataMapper metadata last-modified 2026-10-08)',
                    source_years='WEO history/projections; cleaned table uses 1992–2026',
                    version_note='WEO October 2026; clean retains 1992–2026 only.',
                    evidence_basis='IMF DataMapper indicator metadata (last-modified 2026-10-08) and archived API response; clean status for 2025/2026 inferred from vintage and 2026-12-15 cutoff, not source-stated row flags.',
                    license_status='verified_with_caveats', rights_url=IMF_TERMS,
                    redistribution_status='allowed_with_conditions_contact_IMF_commercial', clean_tables='imf_weo.parquet',
                    record_note='IMF terms require attribution and disclosure of transformations; commercial use and bulk/download conditions require checking with IMF. 2025=inferred_estimate, 2026=inferred_projection.'))

S.append(source('DOSE_V2_18', citation_key='DOSE',
                citation='Wenz, L., et al. (2023). DOSE – Global dataset of reported subnational economic output. Scientific Data. https://doi.org/10.1038/s41597-023-02323-8. Data: DOSE v2.18 (2026-12-07). https://doi.org/10.5281/zenodo.24525752. Accessed 2026-12-15.',
                official_url=DOSE_URL, doi='10.5281/zenodo.24525752', access_date=A,
                version='2.18 (Zenodo record 24525752; published 2026-12-07)',
                source_years='Zenodo description: 1953–2019; archived CSV and cleaned DOSE rows: 1953–2020 (clean uses 1992–2020)',
                version_note='Deposited CSV year scan: 1953–2020, despite description saying 1953–2019. Clean table uses v2.18.',
                evidence_basis='Zenodo record 24525752 file list and deposited v2.18 CSV/change log; archived CSV year scan (min 1953, max 2020); field dictionary and clean status audit.',
                license_status='verified', rights_url=CC, redistribution_status='allowed_with_attribution',
                clean_tables='dose_gsm_gdp_panel.parquet',
                record_note='Deposit CC BY 4.0 covers DOSE harmonised economic compilation only, not upstream reported data. ERA5-derived T_a/P_a columns require Copernicus attribution if redistributed; release notes/metadata are separate documentation. CSV spans 1953–2020 despite description saying 1953–2019; clean uses 1992–2020.'))

S.append(source('DOSE_V2_10', citation_key='DOSE',
                citation='Wenz, L., et al. DOSE v2.10 (2024-12-20) [Data set]. Zenodo. https://doi.org/10.5281/zenodo.14536105. Accessed 2026-12-15.',
                doi='10.5281/zenodo.14536105', official_url='https://zenodo.org/records/14536105', access_date=A,
                source_years='1953–2020 per Zenodo v2.10 description',
                version='2.10 (Zenodo record 14536105; published 2024-12-20)',
                version_note='Earlier version retained for version comparison only; not in clean panel.',
                evidence_basis='Zenodo record 14536105 file list and archived comparison copy; not admitted to the clean table.',
                license_status='verified', rights_url=CC, redistribution_status='allowed_with_attribution', clean_tables='',
                record_note='Earlier version; not mixed into DOSE v2.18 rows.'))

S.append(source('DOSE_V2_11', title='DOSE v2.11 CSV (version record not verified)', provider='PIK / MCC (DOSE series)',
                citation_key='DOSE',
                citation='DOSE series, version 2.11. Version-specific Zenodo record and DOI not verified; no version-specific URL is asserted.',
                official_url='', doi='', access_date='', source_years='Not audited; auxiliary level-reference copy only',
                version='2.11 (version-specific record not verified)',
                version_note='Version-specific DOI/record not located. Zenodo record 24525752 is v2.18 and is not evidence for v2.11.',
                evidence_basis='Snapshot auxiliary input used for level/version reference; version-specific DOI and licence not verified.',
                license_status='needs_review', rights_url='', redistribution_status='needs_review_do_not_publish_until_confirmed',
                clean_tables='', record_note='Not a clean main table; do not cite the v2.18 DOI for v2.11.'))

S.append(source('DOSE_V2_14', title='DOSE v2.14 (referenced by GSM-GDP as input; not separately acquired)', provider='PIK / MCC (DOSE series)',
                citation_key='DOSE',
                citation='DOSE series, version 2.14. Referenced as input in GSM-GDP Zenodo record 25039427; separately acquired version record and DOI not verified.',
                official_url='', doi='', access_date='', source_years='Not separately acquired or audited',
                version='2.14 (named in GSM-GDP record description)',
                version_note='GSM-GDP uses DOSE v2.14 as an upstream input; this is distinct from DOSE v2.18 in the clean DOSE panel.',
                evidence_basis='GSM-GDP Zenodo record 25039427 description names DOSE V2.14; DOSE v2.14 deposit not separately verified here.',
                license_status='needs_review', rights_url='', redistribution_status='needs_review_do_not_publish_until_confirmed',
                clean_tables='', record_note='Do not label GSM observed rows as DOSE v2.18; DOSE v2.18 DOI is not a v2.14 record.'))

S.append(source('GSM_GDP_V1_0', citation_key='GSM',
                citation='Zhang, L., et al. (2026). GSM-GDP: A global dataset of aggregate and sectoral GDP for 3,467 subnational regions, 2001–2025 (V1.0) [Data set]. Zenodo. https://doi.org/10.5281/zenodo.25039427. Accessed 2026-12-15.',
                official_url=GSM_URL, doi='10.5281/zenodo.25039427', access_date=A,
                version='V1.0 (Zenodo record 25039427; published 2026-12-10)',
                source_years='2001–2025 per record description and clean table',
                version_note='Zenodo API record checked 2026-12-15: version V1.0, publication date 2026-12-10, CC BY 4.0.',
                evidence_basis='Zenodo record 25039427 API metadata and file list; archived data workbook and field dictionary; clean status distinguishes compiled and filled rows.',
                license_status='verified_with_caveats', rights_url=CC,
                redistribution_status='allowed_with_attribution_economic_fields_only_no_GADM', clean_tables='dose_gsm_gdp_panel.parquet',
                record_note='Deposit CC BY 4.0 covers GSM workbook, but GADM-derived fields (geo_name_source, gadm_name, related names/levels) require prior permission and are not cleared. The full clean dose_gsm_gdp_panel.parquet is not approved for publication. The shareable variant is an economy-key-only derived table that blanks GADM-derived lookup/name/level fields, sets level=-1 and retains DOSE/GSM values and model-filled status flags; the GADM lookup remains withheld. Economic-variable-only outputs do not convey GADM rights; obtain a separately authorised mapping if geography is required. The source title says 3,467 subnational regions; the current clean GSM sample has 3,466 distinct geo_id codes (346,600 rows), so the title count is nominal and must not be used as the actual distinct-region count.'))

S.append(source('GSM_GDP_CODE_AND_DOCS', citation_key='GSM',
                citation='Zhang, L., et al. GSM-GDP V1.0 supplementary files (Model.py and input sample workbook). Zenodo record 25039427. https://doi.org/10.5281/zenodo.25039427. Accessed 2026-12-15.',
                official_url=GSM_URL, doi='10.5281/zenodo.25039427', access_date=A, version='V1.0 deposit files',
                source_years='Not a time series',
                version_note='Code/documentation files in the V1.0 deposit; not executed for the clean table.',
                evidence_basis='Zenodo record 25039427 file list; archive includes Model.py and an input sample; model was not run.',
                license_status='verified', rights_url=CC, redistribution_status='allowed_with_attribution', clean_tables='',
                record_note='Supplementary documentation/code; dataset terms should be checked separately for each file.'))

S.append(source('GSM_GID_SHAPEFILE', citation_key='GSM',
                citation='Zhang, L., et al. GSM-GDP V1.0 GID_shapfile.rar (geography/name reference). Zenodo record 25039427. https://doi.org/10.5281/zenodo.25039427. Accessed 2026-12-15.',
                official_url=GSM_URL, doi='10.5281/zenodo.25039427', access_date=A, version='V1.0 deposit file',
                source_years='Not a time series',
                version_note='Complete RAR recorded in archived manifest (434,250,587 bytes); attribute-only GID_1.dbf extraction, geometry not extracted.',
                evidence_basis='Zenodo record 25039427 file list shows GID_shapfile.rar; archived download manifest records byte count and hashes; DBF attributes used for names and level evidence only.',
                license_status='verified_with_caveats', rights_url=CC,
                redistribution_status='do_not_redistribute_without_prior_permission', clean_tables='',
                record_note='The RAR was downloaded completely; only GID_1.dbf attributes were extracted for names and level evidence, geometry not used. GADM-derived geographic data require prior permission from the GADM source; do not publish this lookup or derived name/level fields without clearance. Not a GDP amount table.'))

S.append(source('KUMMU_2025_18429133', citation_key='KUMMU',
                citation='Kummu, M., Kosonen, M., & Masoumzadeh Sayyar, S. (2025). Downscaled gridded global GDP per capita PPP (1990–2024; updated method; 2021 international dollars) (v4) [Data set]. Zenodo. https://doi.org/10.5281/zenodo.18429133. Article: https://doi.org/10.1038/s41597-025-04487-x. Accessed 2026-12-15.',
                official_url=KUMMU_URL, doi='10.5281/zenodo.18429133', access_date=A,
                version='v4 (Zenodo 18429133; 2026-03-13; dataset 1990–2024; 2021 international dollars)',
                source_years='1990–2024; cleaned subset 1992–2024',
                version_note='Zenodo record 18429133 is v4; concept DOI 10.5281/zenodo.10976733 resolves to the latest version; older v1–v3 retained only for version reconciliation.',
                evidence_basis='Zenodo record 18429133 file manifest and checksums; tabulated ADM0/1/2 CSVs and metadata; parent crosswalk audit; clean status counts.',
                license_status='verified', rights_url=CC, redistribution_status='allowed_with_attribution',
                clean_tables='kummu_2026_admin_gdp_pc.parquet',
                record_note='GDP per capita only. downscaled_estimate totals 1,548,228 rows (level 1: 23,034; level 2: 1,525,194). estimated_extrapolated totals 33,793 rows across 1992–2024 (5,918 in 2023–2024; 2023–2024 also include 93,832 downscaled_estimate). Parent links omitted where exact ADM1 match is unavailable; geometry is not part of the clean table. The shareable derived export removes GADM-derived parent fields (parent_id_method/raw/reason/source) and blanks parent_id for every row while retaining all values and status flags; the full clean parent-bearing table and GADM workbook are not the shared version.'))

for sid, ver, doi, url, dt in [
    ('KUMMU_2025_16741980', 'v3 (2025-08-06; 1990–2022)', '10.5281/zenodo.16741980', 'https://zenodo.org/records/16741980', '2025-08-06'),
    ('KUMMU_2024_13943886', 'v2 (2024-10-20; 1990–2022)', '10.5281/zenodo.13943886', 'https://zenodo.org/records/13943886', '2024-10-20'),
    ('KUMMU_2024_10976734', 'v1 (2024-04-16; 1990–2022)', '10.5281/zenodo.10976734', 'https://zenodo.org/records/10976734', '2024-04-16'),
]:
    S.append(source(sid, citation_key='KUMMU',
                    citation=f'Kummu, M., Kosonen, M., & Masoumzadeh Sayyar, S. Downscaled gridded global GDP per capita PPP, {ver} [Data set]. Zenodo. https://doi.org/{doi}. Accessed 2026-12-15.',
                    official_url=url, doi=doi, access_date=A, version=ver, source_years='1990–2022',
                    version_note=f'Earlier version ({dt}); downloaded for version reconciliation only, not mixed into the v4 clean table.',
                    evidence_basis='Zenodo version record and archived tabulated files; used only for version/code comparison.',
                    license_status='verified', rights_url=CC, redistribution_status='allowed_with_attribution',
                    clean_tables='', record_note='Earlier version; not part of the clean Kummu table.'))

S.append(source('KUMMU_GITHUB_CODE', citation_key='KUMMU',
                citation='Kummu, M., et al. griddedGDPpc: R/MATLAB code for the Kummu gridded GDP per capita PPP dataset. GitHub. Repository metadata checked 2026-12-15; pushed_at 2026-03-19. https://github.com/mattikummu/griddedGDPpc',
                official_url='https://github.com/mattikummu/griddedGDPpc', access_date=A,
                version='Repository metadata; pushed_at 2026-03-19; default branch main', source_years='Not a time series',
                version_note='Code repository metadata only; repository is not a data download mirror.',
                evidence_basis='GitHub repository metadata in snapshot; snapshot documentation reports MIT for the code repository.',
                license_status='verified_with_caveats', rights_url='https://github.com/mattikummu/griddedGDPpc',
                redistribution_status='code_license_reported_MIT_data_terms_separate', clean_tables='',
                record_note='Code repository licence does not replace CC BY 4.0 dataset terms or upstream input terms.'))

S.append(source('KUMMU_DRYAD_2018', citation_key='KUMMU',
                citation='Kummu, M., Taka, M., & Guillaume, J. H. A. (2020). Gridded global datasets for GDP and HDI 1990–2015, version 2 [Data set]. Dryad. https://doi.org/10.5061/dryad.dk1j0. Accessed 2026-12-15.',
                official_url='https://doi.org/10.5061/dryad.dk1j0', doi='10.5061/dryad.dk1j0', access_date=A,
                version='Dryad dataset version 2 (published 2020-02-13)', source_years='1990–2015',
                version_note='Earlier related dataset by the same author group; distinct from Kummu v4 2026.',
                evidence_basis='Dryad record 10.5061/dryad.dk1j0; archived admin-area NetCDF used only for cross-check, not clean table.',
                license_status='verified', rights_url='https://doi.org/10.5061/dryad.dk1j0',
                redistribution_status='allowed_with_attribution', clean_tables='',
                record_note='Related earlier product; not in clean.'))

for sid, upd in [('EUROSTAT_nama_10r_3gdp', '2026-02-10T11:00:00+0100'), ('EUROSTAT_nama_10r_3gva', '2026-03-23T23:00:00+0100')]:
    code = sid.split('_', 1)[1]
    title = reg[sid]['title']
    doi = '10.2908/' + code.upper()
    S.append(source(sid, citation_key='EUROSTAT-REG',
                    citation=f'Eurostat. {title} ({code}). DOI: {doi}. API updated {upd[:10]}; accessed 2026-12-15. https://ec.europa.eu/eurostat/databrowser/view/{code}/default/table?lang=en',
                    official_url=f'https://ec.europa.eu/eurostat/databrowser/view/{code}/default/table?lang=en', doi=doi, access_date=A,
                    version=f'API version 2.0; updated {upd}; years 2000–2024; NUTS 2024 classification in clean',
                    source_years='2000–2024 in clean table', version_note='Eurostat API version 2.0; source_updated recorded per row.',
                    evidence_basis='Eurostat JSON-stat API metadata and archived response; dataset DOI; source manifest updated date; clean uses NUTS 2024 codes.',
                    license_status='verified_with_caveats', rights_url=EUR_TERMS,
                    redistribution_status=('allowed_with_attribution_with_exceptions_xk_noncommercial' if 'gva' in sid else 'allowed_with_attribution_with_exceptions'),
                    clean_tables='eurostat_gdp_long.parquet' if 'gdp' in sid else 'eurostat_gva_long.parquet',
                    record_note=('Clean regional GVA table contains 24 XK rows subject to the non-commercial exception; do not use commercially without clearance. Eurostat reuse policy with source acknowledgement, change indication and disclaimer; third-party exceptions apply.' if 'gva' in sid else 'Eurostat reuse policy with source acknowledgement, change indication and disclaimer; third-party exceptions may apply. No XK rows appear in the regional GDP clean table.')))

for sid, tab, ver in [('EUROSTAT_NUTS_2021_2024_CORRESPONDENCE', 'NUTS 2021 to NUTS 2024 correspondence table', 'NUTS 2021/NUTS 2024'), ('EUROSTAT_NUTS_CORRESPONDENCE_2024', 'NUTS 2024 correspondence table', 'NUTS 2024')]:
    S.append(source(sid, citation_key='EUROSTAT-REG', title=tab,
                    citation=f'Eurostat. {tab}. NUTS correspondence tables. Accessed 2026-12-15. https://ec.europa.eu/eurostat/web/nuts/correspondence-tables',
                    official_url='https://ec.europa.eu/eurostat/web/nuts/correspondence-tables', access_date=A, version=ver,
                    source_years='Not a time series', version_note='Classification correspondence, not an economic observation table.',
                    evidence_basis='Eurostat NUTS correspondence tables and archived reference workbook; NUTS overview at https://ec.europa.eu/eurostat/web/nuts.',
                    license_status='verified_with_caveats', rights_url=EUR_TERMS,
                    redistribution_status='allowed_with_attribution_with_exceptions', clean_tables='',
                    record_note='Reference only; correspondence does not by itself prove an administrative hierarchy.'))

for sid, flow, ver, upd in [('OECD_REG_ECO_GDP_V2_4', 'DF_GDP', '2.4', '12:49:13Z'), ('OECD_REG_ECO_GVA_V2_4', 'DF_GVA', '2.4', '12:49:42Z')]:
    url = f'https://sdmx.oecd.org/public/rest/data/OECD.CFE.EDS,DSD_REG_ECO@{flow},{ver}/all?format=csv'
    S.append(source(sid, citation_key='OECD-REG',
                    citation=f'OECD. Regional Economy: {"GDP" if flow == "DF_GDP" else "GVA"} (DSD_REG_ECO@{flow}, version {ver}) [Data set]. OECD SDMX API; accessed 2026-12-15. {url}',
                    official_url=url, doi='', access_date=A,
                    version=f'Dataflow {ver}; SDMX metadata prepared 2026-12-15T{upd}',
                    source_years='Bulk table covers multiple territorial levels/years; cleaned combined table 1992–2025 (GDP selected 1995–2025; GVA selected 1992–2024)',
                    version_note='Dataflow 2.4; metadata prepared 2026-12-15.',
                    evidence_basis='OECD SDMX bulk CSV, dataflow 2.4 structural metadata/codelists prepared 2026-12-15, and archived manifest checksums; clean upstream_source records Eurostat for many EU rows.',
                    license_status='needs_review', rights_url=OECD_TERMS,
                    redistribution_status='needs_review_do_not_publish_until_confirmed',
                    clean_tables='oecd_regional_gdp_gva_1992_2025.parquet',
                    record_note='OECD dataset-level reuse terms not confirmed; treat as not cleared for redistribution. EU rows may share Eurostat upstream; do not sum as independent observations.'))

for sid, title, ver in [('OECD_SDMX_METADATA', 'OECD Regional Economy SDMX structural metadata and codelists', 'SDMX metadata prepared 2026-12-15'), ('OECD_TL2024_CORRESPONDENCE', 'OECD Territorial correspondence TL2024c', 'TL2024c'), ('OECD_TL2024_GRID_PDF', 'OECD Territorial Grid TL2024 documentation', 'TL2024')]:
    S.append(source(sid, citation_key='OECD-REG', title=title,
                    citation=f'OECD. {title} ({ver}). OECD Data Explorer; accessed 2026-12-15. https://data-explorer.oecd.org/',
                    official_url='https://data-explorer.oecd.org/', access_date=A, version=ver, source_years='Not a time series',
                    version_note='Reference metadata/correspondence or grid documentation, not an economic observation series.',
                    evidence_basis='OECD SDMX metadata/codelists (prepared 2026-12-15), TL2024c correspondence and grid documentation archived from the OECD source.',
                    license_status='needs_review', rights_url=OECD_TERMS,
                    redistribution_status='needs_review_do_not_publish_until_confirmed', clean_tables='',
                    record_note='Reference only; TL statistical classification is not automatically an administrative level.'))

S.append(source('GITHUB_GENNAIOLI2014', citation_key='GENNAIOLI',
                citation='Gennaioli, N., La Porta, R., Lopez-de-Silanes, F., & Shleifer, A. (2014). Growth in regions. Journal of Economic Growth, 19, 259–309. https://doi.org/10.1007/s10887-014-9105-9. Supplementary workbook 10887_2014_9105_MOESM1_ESM.xlsx.',
                official_url='https://link.springer.com/article/10.1007/s10887-014-9105-9', doi='10.1007/s10887-014-9105-9',
                access_date=A,
                version='Springer article DOI 10.1007/s10887-014-9105-9; supplementary workbook; source years 1992–2010 discrete (19 years)',
                source_years='1992–2010 discrete source years; not a complete annual panel',
                version_note='Only Data Regional Level actual source years are included; interpolated Table 9 rows excluded.',
                evidence_basis='Springer article and supplementary workbook; workbook sheet/header audit; clean flags reported_harmonised and PPP_base_unspecified; no explicit supplementary-data licence found.',
                license_status='needs_review', rights_url='https://link.springer.com/article/10.1007/s10887-014-9105-9',
                redistribution_status='restricted_no_redistribution', clean_tables='gennaioli2014.parquet',
                record_note='Article DOI is not a data reuse licence. Treat supplementary data as restricted; no redistribution without permission. Regional units mix states, provinces, NUTS and combined regions, so level=-1.'))

S.append(source('CN_INTERNAL_PANELS', citation_key='CHINA-INTERNAL',
                citation='Global-RDB-GDP China/HMT internal compilation (1992–2025) [internal data set]. Derived from Chinese statistical yearbooks and other statistical inputs; not for redistribution.',
                title='China / HMT internal subnational GDP and GVA panel',
                provider='Global-RDB-GDP internal compilation (Chinese statistical yearbooks; other statistical inputs)',
                version='Internal panels A/B v3 and derived views; snapshot 2026-12-15',
                source_years='Internal source panels 1949–2025; cleaned table 1992–2025',
                official_url='', doi='', access_date=A, source_kind='internal_compilation', data_scope='gdp_and_gva',
                version_note='Internal project panel; underlying purchased/third-party and reconstructed inputs do not have public redistribution rights.',
                evidence_basis='Internal source audit and clean row flags; year/level/status validation; no public source URL or open licence; mixed/proxy/backcast statuses retained.',
                license_status='internal_only_no_public_license', rights_url='',
                redistribution_status='internal_only_do_not_publish', clean_tables='china_gdp_long_1992_2025.parquet',
                record_note='INTERNAL ONLY. Contains mixed county chains, yearbook/third-party/Wikipedia compilations, interpolations, backcasts and NTL-population proxies. 2025 is predicted_growth, not an official observation. Exclude from any public subset.'))

S.append(source('DOSE_PAPER_PMC10318086', citation_key='DOSE',
                citation='Wenz, L., et al. (2023). DOSE – Global dataset of reported subnational economic output. Scientific Data. https://doi.org/10.1038/s41597-023-02323-8 (PMC10318086). Accessed 2026-12-15.',
                official_url='https://doi.org/10.1038/s41597-023-02323-8', doi='10.1038/s41597-023-02323-8', access_date=A,
                version='Article DOI 10.1038/s41597-023-02323-8; PMC10318086', source_years='Not a time series',
                version_note='Article describes DOSE; article/document licence is separate from the data deposit.',
                evidence_basis='Article text/XML copy and publisher DOI; describes DOSE construction; data licence recorded separately from Zenodo record.',
                license_status='verified_with_caveats', rights_url='https://doi.org/10.1038/s41597-023-02323-8',
                redistribution_status='allowed_with_attribution', clean_tables='',
                record_note='Documentation only; article licence is not a substitute for dataset or upstream-input terms.'))

S.append(source('ARDECO_DATABASE', citation_key='ARDECO',
                citation='European Commission, Joint Research Centre & DG Regional and Urban Policy. Annual Regional Database of the European Commission (ARDECO), NUTS 2024 extract, API snapshot exported 2026-12-15 [Data set]. https://territorial.ec.europa.eu/ardeco/explorer. Methodological note: JRC138212 (2024).',
                title='ARDECO regional accounts database (GDP/GVA, NUTS 2024 extract)',
                provider='European Commission, Joint Research Centre (JRC) and DG Regional and Urban Policy',
                official_url=AR_API + 'SOVGD?versions=2024&unit=MIO_EUR2020&format=csv-row', doi='', access_date=A,
                version='NUTS 2024 master extract from ARDECO API v2; snapshot 2026-12-15; metadata last batch 2026-11-17; NUTS 2016/2021 comparison only',
                source_years='Totals 1992–2026 (1992–1999 backcast; 2025 estimate/forecast; 2026 forecast); sectors 1995–2025',
                version_note='Clean tables use NUTS 2024 only. NUTS 2016/2021 core variables were exported only for version comparison and are not mixed into clean. Metadata lastBatch createdAt 2026-11-17T17:25:22.',
                evidence_basis='ARDECO REST export snapshot (51 requests, all HTTP 200), metadata lastBatch 2026-11-17 and archived checksums; JRC138212 methodology; official explorer/viewer returned maintenance during 2026-12-15 recheck.',
                license_status='needs_review', rights_url=AR_URL,
                redistribution_status='needs_review_do_not_publish_until_confirmed',
                clean_tables='ardeco_gdp_gva_total_nuts.parquet;ardeco_gva_sector_nuts.parquet',
                record_note='Bulk data are served by the ARDECO API; no bulk DOI found. Zenodo 10.5281/zenodo.17244367 (record 17244367) contains two 265-byte demo CSVs, not the bulk data. No dataset-level licence field found; method-note CC BY 4.0 does not license the database. Shared Eurostat/NSO upstream. 2025–2026 are estimates/forecasts; 1992–1999 backcast.'))

S.append(source('ARDECO_METHODOLOGICAL_NOTE', citation_key='ARDECO',
                citation='European Commission, Joint Research Centre. Auteri, D., et al. (2024). The Annual Regional Database of the European Commission (ARDECO) – Methodological Note (JRC138212). https://publications.jrc.ec.europa.eu/repository/handle/JRC138212. Accessed 2026-12-15.',
                official_url=JRC, doi='', access_date=A, version='JRC138212 (publication date 2024-05-24)',
                source_years='Not a time series', version_note='Documents ARDECO methodology; document is separate from the database.',
                evidence_basis='JRC repository handle JRC138212; public page checked 2026-12-15 (date 2024-05-24); snapshot records CC BY 4.0 for the document; database licence remains unconfirmed.',
                license_status='verified_with_caveats', rights_url=JRC,
                redistribution_status='allowed_with_attribution', clean_tables='',
                record_note='Document licence covers the methodological note, not the ARDECO database. The public JRC page did not state an unambiguous reuse licence during recheck.'))

S.append(source('CEPALSTAT_SUBNATIONAL_ACCOUNTS', citation_key='CEPALSTAT',
                citation='Economic Commission for Latin America and the Caribbean (ECLAC/CEPAL). CEPALSTAT Regional Accounts: Sub-national accounts [Data set]. API v2.0.0 extract accessed 2026-12-15. https://statistics.cepal.org/portal/cepalstat/subnational-statistics.html?lang=en',
                title='CEPALSTAT Regional Accounts / Sub-national accounts (11 Latin American countries)',
                provider='Economic Commission for Latin America and the Caribbean (ECLAC/CEPAL), CEPALSTAT',
                official_url='https://statistics.cepal.org/portal/cepalstat/subnational-statistics.html?lang=en', doi='', access_date=A,
                version='API v2.0.0; frozen extract 2026-12-15; 74 indicators retained from 78 catalogued; indicator last_update varies (e.g. indicator 4872: 2026-07-09 15:40)',
                source_years='Observed 2000–2025; no 1992–1999 regional observations',
                version_note='API spec v2.0.0 and indicator metadata checked 2026-12-15; the portal landing page is JavaScript-driven and exposes no single dataset release version. Frozen extract: 74/78 indicators, 11 countries, level 0/1.',
                evidence_basis='CEPALSTAT API v2.0.0 extraction (2026-12-15), indicator metadata and catalog tree, 78-indicator catalogue, API termsOfService; archived snapshot and QA; Ecuador 4951/4955 conflict rows isolated (140).',
                license_status='restricted_no_public_license',
                rights_url='https://www.cepal.org/en/terminos-y-condiciones-sobre-el-uso-del-sitio-web-entre-la-cepal-y-el-usuario',
                redistribution_status='prohibited_without_permission',
                clean_tables='cepalstat_latam_subnational_gdp_1992_latest.parquet',
                record_note='Website terms permit personal non-commercial use and require authorization for redistribution/derivative works; no open-data licence found. Frozen extract: Ecuador 4951 replaces 4950 after scale check; 140 conflict rows are isolated; mirror duplicates excluded. Do not treat sector buckets as a complete canonical A/I/S triplet.'))

S.append(source('ASIA_GEDA_2005', citation_key='GEDA',
                citation='Kumagai, S., et al. (2013). Geo-Economic Dataset for Asia (GEDA), reference year 2005 [Data set]. IDE-JETRO. https://www.ide.go.jp/English/Data/Geda/. Accessed 2026-12-15.',
                official_url='https://www.ide.go.jp/English/Data/Geda/', access_date=A,
                version='GEDA reference year 2005; 19 XLS workbooks (18 economy basic + Thailand industry)', source_years='2005 only',
                version_note='Single reference year; no annual time series.',
                evidence_basis='IDE-JETRO GEDA landing/use pages and archived workbook manifest; 25 Thailand industry columns sum to GDP within 5.2e-8 relative error; clean flags compiled_estimate.',
                license_status='verified_with_caveats', rights_url='https://www.ide.go.jp/English/Data/Geda/use.html',
                redistribution_status='prohibited_redistribution', clean_tables='geda_regional_gdp_2005.parquet',
                record_note='Terms permit free commercial/non-commercial use with citation; redistribution is not permitted. Cite Kumagai et al. (2013). Some units are statistical/unverified (level=-1); 25 industry columns are GDP components, not addable to TOTAL.'))

S.append(source('ASIA_ADB_KIDB', citation_key='KIDB',
                citation='Asian Development Bank. Key Indicators Database (KIDB), National Accounts, SDMX API v5 [Data set]. Accessed 2026-12-15. https://kidb.adb.org/.',
                official_url='https://kidb.adb.org/', access_date=A,
                version='KIDB SDMX API v5; downloaded 2026-12-15; NGDP_XDC, NGDPVA_XDC, NGDPPC_XDC',
                source_years='2000–2025 in clean table',
                version_note='Annual series 2000–2025; KIDB SDMX API v5 snapshot dated 2026-12-15.',
                evidence_basis='ADB KIDB terms page https://kidb.adb.org/terms and archived download manifest; 25-resource SHA-256 verification; clean recomputes OBS_VALUE×10^UNIT_MULT; 2 placeholder rows excluded.',
                license_status='verified_with_caveats', rights_url='https://kidb.adb.org/terms',
                redistribution_status='hold_pending_third_party_clearance', clean_tables='kidb_national_subnational_2000_2025.parquet',
                record_note='KIDB terms allow use with ADB/content-provider attribution but expressly reserve third-party content. Clean table has 52 providers: 51 non-ADB providers contribute 19,756 rows and ADB contributes 105 rows. Provider-specific terms are not established; the full table is on hold and must not be published before each flow is verified. Any cleared ADB-only subset needs separate rights review. General ADB site terms do not replace KIDB terms.'))

S.append(source('ASIA_ADB_KIDB_ADB_ONLY', citation_key='KIDB-ADB',
                citation='Asian Development Bank. Key Indicators Database (KIDB), ADB-only extracted subset (DF_NA, 2000–2025) [Data set]. https://kidb.adb.org/. Accessed 2026-12-15.',
                title='KIDB ADB-only extracted subset (77 rows)', provider='Asian Development Bank (ADB), Key Indicators Database',
                official_url='https://kidb.adb.org/', doi='', access_date=A, source_kind='official_statistical_dataset', data_scope='gdp_and_gva',
                version='KIDB DF_NA(1.0) ADB-only extracted subset; 77 rows x 34 columns cleaned; raw 77 x 15; 2000–2025',
                source_years='2000–2025; 77 rows; economies AFG (30), MMR (24), TKM (16), PLW (6), TJK (1)',
                version_note='Separately reviewed ADB-only subset of KIDB. All 77 rows have DATA_SOURCE=Asian Development Bank (76 estimate_adb, 1 estimate_provisional); these are estimates, not reported actuals. Excludes other KIDB providers and all remaining full-table rows.',
                evidence_basis='KIDB Terms and archived subset QA: 77 rows, all DATA_SOURCE=Asian Development Bank; measures GDP_PC 57, GDP 10, GVA 10; sector TOTAL; no third-party provider rows. Raw, delimited and Parquet forms are listed in release_policy.',
                license_status='verified_with_caveats', rights_url='https://kidb.adb.org/terms',
                redistribution_status='allowed_with_attribution', clean_tables='',
                record_note='Separately cleared ADB-only subset; not the full KIDB table. Full KIDB remains on hold because third-party provider terms are not established. Attribute ADB and its content providers; do not describe the 77 estimate rows as reported actuals or extend permission to other KIDB rows. See 52-provider full-table counts in ASIA_ADB_KIDB.'))

S.append(source('REF_UN_ROSTER_2024', citation_key='UNSD-M49',
                citation='Global-RDB-GDP derived entity roster (2024 snapshot), combining the UN 2024 roster and the World Bank country directory. Reference extract; not a statistical observation source.',
                title='Derived entity roster (2024 snapshot)', provider='Global-RDB-GDP derived extract from UN roster and World Bank directory',
                official_url='', doi='', access_date=A, version='2024 roster derived extract',
                source_years='2024 roster snapshot; not a time series',
                version_note='Derived denominator extract; 223 baseline entities include territories and other economies, not 223 sovereign states.',
                evidence_basis='Derived from UN 2024 roster/M49 and World Bank country directory (source relation E062); audit denominator only.',
                license_status='needs_review', rights_url='', redistribution_status='needs_review_do_not_publish_until_confirmed',
                clean_tables='', record_note='Not a GDP observation table; do not present the 223 baseline entities as sovereign states.'))

S.append(source('LEVELS_LEVEL_CROSSWALK', citation_key='CROSSWALK',
                citation='Global-RDB-GDP metadata level/version crosswalk (2026-12-15 snapshot), compiled from DOSE, Kummu, OECD TL2024 and Eurostat NUTS references. Reference only; not an independent GDP source.',
                title='Level/version crosswalk and administrative-level decisions', provider='Global-RDB-GDP metadata compilation',
                official_url='', doi='', access_date=A, version='Snapshot 2026-12-15', source_years='Not a time series',
                version_note='Crosswalk/reference only; does not alter source values or establish administrative status without evidence.',
                evidence_basis='Crosswalk compiled from DOSE v2.18, Kummu, OECD TL2024 and Eurostat NUTS reference tables; source relationships E069–E072.',
                license_status='needs_review', rights_url='', redistribution_status='needs_review_do_not_publish_until_confirmed',
                clean_tables='', record_note='Reference only; unknown levels remain -1 rather than being forced to administrative 0–3.'))

S.append(source('IBGE_PIB_MUNICIPIOS', citation_key='IBGE',
                citation='Instituto Brasileiro de Geografia e Estatística (IBGE). PIB dos Municípios, 2022–2023 release (reference bases 2002 and 2010) [Data set]. Accessed 2026-12-15. https://www.ibge.gov.br/estatisticas/economicas/contas-nacionais/9088-produto-interno-bruto-dos-municipios.html?=&t=downloads',
                title='PIB dos Municípios (Gross Domestic Product of Municipalities)', provider='Instituto Brasileiro de Geografia e Estatística (IBGE), Brazil',
                official_url='https://www.ibge.gov.br/estatisticas/economicas/contas-nacionais/9088-produto-interno-bruto-dos-municipios.html?=&t=downloads', doi='', access_date=A,
                version='2022–2023 release; base 2002 (2002–2009) and base 2010 (2010–2023) workbooks; files last modified 2025-12-23',
                source_years='2002–2023 candidate; 912,888 rows', version_note='Separate candidate; 912,888 long candidate rows; not part of the 16 main tables.',
                evidence_basis='IBGE publication page and FTP workbook downloads; candidate metadata/footnotes; raw row checks; reference-base break and special-geography flags.',
                license_status='needs_review', rights_url='', redistribution_status='do_not_redistribute_until_verified', clean_tables='',
                record_note='Reference base changes between 2009 and 2010; do not splice levels without harmonisation. 2022–2023 publish GDP/per-capita only; GVA/activity columns blank, not zero. Official public availability does not establish redistribution rights; terms not verified.'))

S.append(source('DANE_VAM_MUNICIPIO', citation_key='DANE',
                citation='Departamento Administrativo Nacional de Estadística (DANE). Valor Agregado por Municipio, Cuentas Nacionales Departamentales, Base 2015 (updated 2026-07-03) [Data set]. Accessed 2026-12-15. https://www.dane.gov.co/index.php/estadisticas-por-tema/cuentas-nacionales/cuentas-nacionales-departamentales',
                title='Valor Agregado por Municipio (municipal gross value added)', provider='Departamento Administrativo Nacional de Estadística (DANE), Colombia',
                official_url='https://www.dane.gov.co/index.php/estadisticas-por-tema/cuentas-nacionales/cuentas-nacionales-departamentales', doi='', access_date=A,
                version='Base 2015; updated 2026-07-03; series 2011–2024p; 2024 provisional', source_years='2011–2024p candidate; 61,656 main rows',
                version_note='Separate candidate; 61,656 main candidate rows; 1,178 special/unconfirmed rows isolated; not part of the 16 main tables.',
                evidence_basis='DANE official workbook, page/workbook notes, candidate metadata and independent candidate checks; source 5-digit codes and provisional/estimate flags.',
                license_status='needs_review', rights_url='', redistribution_status='do_not_redistribute_until_verified', clean_tables='',
                record_note='Publishes municipal GVA only, not GDP; values are official top-down disaggregation, all flagged estimated. 2024p is provisional. Structural zeros for newly created 27493 before 2024 are excluded; source zeros for special-area 94663 are preserved and flagged. Legal municipality status of all units is not independently confirmed.'))

S.append(source('COL_DIVIPOLA_GDXC_W37W', citation_key='DIVIPOLA',
                citation='Departamento Administrativo Nacional de Estadística (DANE). DIVIPOLA – Códigos municipios (dataset gdxc-w37w). Portal de Datos Abiertos, Bogotá. https://www.datos.gov.co/Mapas-Nacionales/DIVIPOLA-C-digos-municipios/gdxc-w37w. Accessed 2026-12-15.',
                title='DIVIPOLA - Códigos municipios (gdxc-w37w)', provider='Departamento Administrativo Nacional de Estadística (DANE) / Portal de Datos Abiertos, datos.gov.co, Colombia',
                official_url='https://www.datos.gov.co/Mapas-Nacionales/DIVIPOLA-C-digos-municipios/gdxc-w37w', doi='', access_date=A,
                source_kind='identifier_directory', data_scope='geographic_reference',
                version='DIVIPOLA gdxc-w37w; dataset reference date 2024-12-30; resource rows updated 2025-01-24; view modified 2026-09-24; 1,122 rows x 7 columns; standalone JSON copied from the cleaning input',
                source_years='Not a time series; dataset reference date 2024-12-30',
                version_note='Geographic code dictionary for Colombian municipalities, not GDP data. Standalone JSON includes 1,122 rows and 7 columns, retained as an independent reference item.',
                evidence_basis='Datos Abiertos Colombia resource gdxc-w37w metadata and archived standalone JSON; 1,122 rows x 7 columns; used for geographic code validation of Colombian municipal data.',
                license_status='verified', rights_url='https://creativecommons.org/licenses/by-sa/4.0/legalcode',
                redistribution_status='allowed_with_attribution_sharealike', clean_tables='',
                record_note='CC BY-SA 4.0; attribution: Departamento Administrativo Nacional de Estadística - DANE; Fuente: Portal de Datos Abiertos www.datos.gov.co. Any adaptation must indicate changes and preserve share-alike; no endorsement. It is a geographic reference, not a GDP/GVA amount table.'))

S.append(source('BPS_PDRB_IDN', citation_key='BPS-IDN',
                citation='Badan Pusat Statistik (BPS), Indonesia. Subnational gross regional domestic product (PDRB) statistics used in PURR, as harmonised to 2000-vintage boundaries in PURR v1.0 (2026); BPS Terms of Use clause 13 citation terms. https://www.bps.go.id/en.',
                title='BPS subnational PDRB statistics (upstream of PURR Indonesia panel)', provider='Badan Pusat Statistik (BPS), Indonesia',
                official_url='https://www.bps.go.id/en', doi='', access_date='', source_kind='official_statistical_source', data_scope='gdp_amount',
                version='BPS PDRB inputs as documented in PURR v1.0; corrected fixed-2000 v2 and native PURR candidate tables kept separate',
                source_years='1996–2025 as represented in PURR; corrected PURR fixed-boundary v2 candidate 23,691 rows, native candidate 31,030 rows; BPS native series must be checked separately',
                version_note='PURR candidate metadata identifies BPS PDRB as upstream. PURR fixed 2000-vintage boundaries aggregate post-2000 splits, with the corrected v2 quarantining alias-overlap rows (51 rows across 11 district-years, not distributed); the native candidate keeps source-native district identities and child districts. Both are promoted as separate tables and must not be mixed. PURR data guide Table 4 lists per-publication BPS citations requirements.',
                evidence_basis='PURR candidate metadata and data guide cite BPS PDRB and BPS Terms of Use clause 13; BPS pages were not separately queried for this snapshot. The corrected fixed v2 and native candidate outputs retain source-native and BPS citation fields.',
                license_status='verified_with_caveats', rights_url='https://purr.purdue.edu/publications/5221/1',
                redistribution_status='allowed_with_attribution_and_citation', clean_tables='',
                record_note='Upstream statistical source, not one of the 16 clean tables. BPS Terms of Use clause 13 requires per-publication citation (title, author if applicable, access date and direct bps.go.id link) for BPS publications used, as listed in PURR data guide Table 4; no BPS or Purdue endorsement is implied. The fixed-2000 harmonised panel and native panel are separate versions and must not be mixed.'))

S.append(source('PURR_IDN_PDRB_2000BOUNDS', citation_key='PURR-IDN',
                citation='Johan, N., & Hillberry, R. (2026). Subnational GDP for Indonesia: A District-Level Panel, 1996–2025 (Version 1.0) [Data set]. Purdue University Research Repository. https://doi.org/10.4231/FWEQ-VE94. Accessed 2026-12-15.',
                title='Subnational GDP for Indonesia: A District-Level Panel, 1996–2025', provider='Nayfa Johan and Russell Hillberry, Purdue University; Purdue University Research Repository (PURR)',
                official_url='https://purr.purdue.edu/publications/5221/1', doi='10.4231/FWEQ-VE94', access_date=A, source_kind='research_compilation', data_scope='gdp_amount',
                version='PURR v1.0 (published 2026-10-12; data guide 2026-09-29); two separate conversions: fixed 2000-vintage boundaries and native',
                source_years='1996–2025 (2024–2025 provisional); corrected fixed-boundary v2 candidate 23,691 rows/57 columns (361 districts, 33 provinces; 51 alias-overlap rows quarantined, not distributed); native candidate 31,030 rows/64 columns plus 4 quarantined header rows',
                version_note='Two distinct promoted tables must not be mixed. Corrected fixed-boundary v2 uses fixed 2000-vintage boundaries and aggregates post-2000 splits to 2000-vintage parents; it adds qa_version, qa_note and qa_multi_identity_code and quarantines rows in years where one bps_code maps to two district-name-derived geo_ids. Native candidate retains source-native district identities and child districts; 4 malformed header rows are excluded to a rejected-rows file. Nominal 2011 SNA2008 break; real bases 1993/2000/2010 distinct; pre-split aggregate rows and oil-excluded variant flagged.',
                evidence_basis='PURR v1.0 deposit, data guide and candidate metadata; corrected fixed v2 23,691 rows/57 columns (the older 23,742 rows/54 columns candidate is retained only in historical v0.1.0 and held out of v0.2.0) and native 31,030 rows/64 columns; 7 fixed child-aggregate rows lack raw unit but have standardized IDR values; PURR page schema.org license and BPS Terms of Use clause 13 citation permission; fixed/native files are separate.',
                license_status='verified_with_caveats', rights_url='https://creativecommons.org/licenses/by/4.0/legalcode',
                redistribution_status='allowed_with_attribution_and_citation', clean_tables='',
                record_note='Separate single-country Indonesia extension, not one of the 16 main tables. In v0.2.0 the corrected fixed-boundary v2 table and native candidate tables (CSV/Parquet) are eligible but are separate versions: do not mix, splice or sum them together. The pre-v2 fixed-boundary candidate is retained only in historical v0.1.0 and held out of v0.2.0. PURR deposit is CC BY 4.0 with citation; BPS Terms of Use clause 13 per-publication citation applies upstream (title, author if applicable, access date, direct bps.go.id link; PURR data guide Table 4). No BPS/Purdue endorsement. Filter pre-split aggregate rows before summing; TOTAL and TOTAL_EX_OILGAS are separate; 2024–2025 provisional; 2011 nominal SNA break. Not gridded; total PDRB only, no sector breakdown.'))

S.append(source('US_BEA_REGIONAL', citation_key='BEA',
                citation='U.S. Bureau of Economic Analysis (BEA). Regional Accounts: GDP by County, Metro, and Other Areas (CAGDP1) [Data set]. https://apps.bea.gov/regional/zip/CAGDP1.zip. Source release note: last updated December 2, 2026; archived and accessed 2026-12-16.',
                title='Regional Accounts CAGDP1: GDP by county, metro and other areas', provider='U.S. Bureau of Economic Analysis (BEA)',
                version='CAGDP1 ZIP archived 2026-12-16; release note: last updated December 2, 2026; series 2001-2025',
                source_years='2001-2025; 51 state/DC and 3,127 county-equivalent rows',
                official_url='https://apps.bea.gov/regional/zip/CAGDP1.zip', doi='', access_date='2026-12-16',
                source_kind='official_statistical_dataset', data_scope='gdp_amount',
                version_note='Official BEA estimates, not directly reported values; current-dollar and real chained-2017-dollar GDP. Connecticut legacy counties cover through 2023 and planning regions from 2024 and must not be summed across definitions. GeoFIPS follows the source; 3,127 county-equivalent units is not the ~3,143 county universe. CAGDP2 is not converted or released.',
                evidence_basis='Official BEA Regional Accounts CAGDP1 ZIP and ALL_AREAS CSV; BEA FAQ 147 states public-domain reuse unless otherwise noted with citation appreciated; archived 2026-12-16; parser validates units and base year.',
                license_status='verified', rights_url='https://www.bea.gov/help/faq/147',
                redistribution_status='allowed_with_attribution', clean_tables='',
                record_note='Separate subnational extension, not one of the 16 clean tables. BEA FAQ 147: U.S. government data are public domain unless otherwise noted, citation appreciated; no BEA endorsement implied. Official estimates, not direct reports. Do not sum Connecticut pre-2024 counties with 2024+ planning regions; 3,127 county-equivalent units is not a complete 3,143 county universe. CAGDP2 is not converted or released.'))

S.append(source('KEN_KNBS_GCP', citation_key='KNBS',
                citation='Kenya National Bureau of Statistics (KNBS). Gross County Product (GCP) by economic activities per county [Data set]. Humanitarian Data Exchange (HDX). https://data.humdata.org/dataset/kenya-gross-county-product-gcp-by-economic-activities-per-county. Accessed 2026-12-16.',
                title='Gross County Product (GCP) by economic activities per county', provider='Kenya National Bureau of Statistics (KNBS), via Humanitarian Data Exchange (HDX)',
                version='HDX dataset metadata license_id cc-by (CC BY 4.0); archived 2026-12-16; current prices 2013-2017 and constant 2017 prices',
                source_years='2013-2017 current prices and constant 2017 prices; 47 counties; 282 total rows and 1,692 activity rows',
                official_url='https://data.humdata.org/dataset/kenya-gross-county-product-gcp-by-economic-activities-per-county', doi='', access_date='2026-12-16',
                source_kind='official_statistical_dataset', data_scope='gcp_amount',
                version_note='GCP is a county gross value-added-type product, not market-price GDP, and excludes taxes less subsidies on products; it must not be summed to national GDP without a bridge. Values are KSh million. Component sums can differ from printed totals by at most 3 KSh million due to rounding and are not altered. County codes 1-47 are the identity; only whitespace/case spelling variants occur.',
                evidence_basis='HDX dataset page and three KNBS XLSX workbooks (Table 4 current-price totals 2013-2017; Table 1 current-price 2017 activities; Table 2 constant-2017-price activities); license_id cc-by; archived 2026-12-16.',
                license_status='verified_with_caveats', rights_url='https://creativecommons.org/licenses/by/4.0/legalcode',
                redistribution_status='allowed_with_attribution', clean_tables='',
                record_note='Separate Kenya subnational extension, not one of the 16 clean tables. CC BY 4.0 via HDX (license_id cc-by); attribute KNBS and HDX. GCP is not GDP and excludes taxes less subsidies on products; do not sum to national GDP without a bridge. 47 counties identified by codes 1-47; only whitespace/case name variants are present. Amounts in KSh million; residual between components and printed total is at most 3 KSh million due to rounding and is not altered.'))

missing = set(reg) - {r['source_id'] for r in S}
assert not missing, missing
fields = list(S[0].keys())
with (root / 'metadata/sources.csv').open('w', encoding='utf-8', newline='') as f:
    w = csv.DictWriter(f, fieldnames=fields)
    w.writeheader()
    w.writerows(S)

import pyarrow.parquet as pq
T = []


def sidlist(table_rel):
    return assign[table_rel]['source_ids']


table_defs = [
    ('T01', '01_national/clean/wdi.parquet', 'World Bank WDI national GDP, GVA and per-capita indicators', ['WDI'], sidlist('01_national/clean/wdi.parquet'),
     'World Bank. World Development Indicators (WDI): 16 GDP and GVA indicators, 1992–2025 [Data set]. API lastupdated 2026-11-11 where recorded; accessed 2026-12-15. https://data.worldbank.org/',
     '', 'No dataset DOI found; WDI indicator codes are listed in other_ids.',
     'NY.GDP.MKTP.CN;NY.GDP.MKTP.KD;NY.GDP.MKTP.PP.KD;NY.GDP.MKTP.PP.CD;NV.AGR.TOTL.CN;NV.IND.TOTL.CN;NV.SRV.TOTL.CN;NV.AGR.TOTL.KD;NV.IND.TOTL.KD;NV.SRV.TOTL.KD;NV.IND.MANF.CN;NV.IND.MANF.KD;NY.GDP.PCAP.CD;NY.GDP.PCAP.KD;NY.GDP.PCAP.PP.KD;NY.GDP.PCAP.PP.CD',
     ['https://api.worldbank.org/v2/country/all/indicator/NY.GDP.MKTP.CN?format=json&date=1992:2026&per_page=20000&source=2'],
     'National level 0 only; 16 indicators in current/constant/PPP bases and per-capita forms.',
     'No 2026 rows; no forecast status observed.',
     'WDI_WBC is an identifier directory, not amounts; within-table indicators share provider and differ by price basis/measure/subsector.',
     'Measured from archived clean parquet and cross-checked against 16 WDI API responses and clean status flags; source series observed 1992–2025.',
     'allowed_with_attribution_and_conditions', 'https://www.worldbank.org/ext/en/legal/terms-conditions/datasets'),
    ('T02', '01_national/clean/unsd_ama.parquet', 'UNSD AMA national GDP and GVA, Table 2 and Table 6', ['UNSD-AMA'], sidlist('01_national/clean/unsd_ama.parquet'),
     'United Nations Statistics Division. National Accounts Main Aggregates Database (AMA), Table 2 (current USD) and Table 6 (constant 2020 USD). January 2026 data page snapshot; accessed 2026-12-15. https://unstats.un.org/unsd/snaama/Downloads',
     '', 'No dataset DOI found; AMA workbook tables 2 and 6.', 'Table 2;Table 6',
     ['https://unstats.un.org/unsd/snaama/Downloads'],
     'National level 0 plus level -1 for UNSD 835 (Tanzania mainland) and 836 (Zanzibar) separate statistical territories; those are not whole-country totals.',
     'No 2025–2026 rows; no forecast status observed.',
     'Table 2 and Table 6 are different price bases from the same database; 835/836 are separate scopes and must not be added to whole-country totals.',
     'Measured from archived clean parquet and source manifest; AMA workbook 2/6 (1970–2024; clean 1992–2024); field dictionary documents derived I/S and non-additivity.',
     'needs_review', 'https://unstats.un.org/unsd/snaama/Downloads'),
    ('T03', '01_national/clean/imf_weo.parquet', 'IMF World Economic Outlook GDP and per-capita series', ['IMF-WEO'], sidlist('01_national/clean/imf_weo.parquet'),
     'International Monetary Fund. World Economic Outlook Database, October 2026: NGDPD, NGDPDPC, PPPGDP, PPPPC. DataMapper API last modified 2026-10-08; accessed 2026-12-15. https://www.imf.org/external/datamapper/api/v1/NGDPD',
     '', 'No dataset DOI found; WEO October 2026 indicator codes.', 'NGDPD;NGDPDPC;PPPGDP;PPPPC',
     ['https://www.imf.org/external/datamapper/api/v1/NGDPD', 'https://www.imf.org/external/datamapper/api/v1/NGDPDPC', 'https://www.imf.org/external/datamapper/api/v1/PPPGDP', 'https://www.imf.org/external/datamapper/api/v1/PPPPC'],
     'National/economy level 0 only (197 economies with values); no sector rows.',
     '2026 rows are inferred_projection (764); 2025 rows are inferred_estimate (780); inferred from WEO October 2026 vintage and 2026-12-15 cutoff, not source-stated per-row status.',
     'Four indicators share provider and differ by price/measure; WEO vintage differs from IMF input used by Kummu (April 2025).',
     'Measured from archived clean parquet and DataMapper responses; API metadata last-modified 2026-10-08; 2025/2026 status inference recorded in status_basis.',
     'hold_pending_IMF_clearance', 'https://www.imf.org/en/About/copyright-and-terms'),
    ('T04', '01_national/clean/eurostat_na.parquet', 'Eurostat national GDP and GVA accounts', ['EUROSTAT-NA'], sidlist('01_national/clean/eurostat_na.parquet'),
     'Eurostat. nama_10_gdp (GDP and main components) and nama_10_a10 (national accounts by industry). JSON-stat API updated 2026-12-09; accessed 2026-12-15. https://ec.europa.eu/eurostat/databrowser/view/nama_10_gdp/default/table?lang=en',
     '', 'No dataset DOI found in snapshot; Eurostat dataset codes are listed in other_ids.', 'nama_10_gdp;nama_10_a10',
     ['https://ec.europa.eu/eurostat/databrowser/view/nama_10_gdp/default/table?lang=en', 'https://ec.europa.eu/eurostat/databrowser/view/nama_10_a10/default/table?lang=en'],
     'National level 0 only (40 reporting countries/economies included); aggregates excluded.',
     'No 2026 rows; no forecast status observed; estimated flags retained.',
     'National Eurostat datasets differ by GDP/GVA and overlap as same national-accounts system; upstream of ARDECO and possible overlap with OECD.',
     'Measured from archived clean parquet; Eurostat JSON-stat API updated 2026-12-09 and archived response; source dictionary records units and derived sectors. Clean table contains 1,080 XK (Kosovo) rows subject to the Eurostat non-commercial exception.',
     'allowed_with_attribution_with_exceptions_xk_noncommercial', 'https://ec.europa.eu/eurostat/help/copyright-notice'),
    ('T05', '02_dose/clean/dose_gsm_gdp_panel.parquet', 'DOSE v2.18 and GSM-GDP V1.0 subnational panel', ['DOSE', 'GSM'], sidlist('02_dose/clean/dose_gsm_gdp_panel.parquet'),
     'Wenz, L., et al. (2023). DOSE – Global dataset of reported subnational economic output. Scientific Data. https://doi.org/10.1038/s41597-023-02323-8. Data: DOSE v2.18 (2026-12-07), https://doi.org/10.5281/zenodo.24525752. Zhang, L., et al. (2026). GSM-GDP V1.0, https://doi.org/10.5281/zenodo.25039427. Accessed 2026-12-15.',
     '10.5281/zenodo.24525752;10.5281/zenodo.25039427', 'Dataset DOIs; article DOI 10.1038/s41597-023-02323-8.', 'DOSE v2.18;GSM-GDP V1.0',
     ['https://zenodo.org/records/24525752', 'https://zenodo.org/records/25039427'],
     'Subnational level 1 and level -1 where source identifies statistical/non-administrative or unresolved units; DOSE and GSM source rows remain separate. GSM title says 3,467 subnational regions; the cleaned GSM sample has 3,466 distinct geo_id codes (346,600 rows), so the title number is nominal, not the observed distinct-region count.',
     'No forecast status; GSM filled values are model predictions (251,085 rows), not observations; DOSE has derived sector amounts (86,732) and inferred KGZ scale correction (20).',
     'GSM observed input uses DOSE v2.14 (not v2.18); GSM filled values derive from model predictions. Do not treat DOSE and GSM rows as independent observations. DOSE v2.18 CSV spans 1953–2020 despite description saying 1953–2019.',
     'Measured from archived clean parquet (split by source column); DOSE v2.18 deposited CSV/change log and GSM V1.0 workbook; field dictionary documents formulas and flags. GSM GADM-derived fields (geo_name_source, gadm_name, related names/levels) require prior permission and full table is not approved for publication; DOSE ERA5-derived T_a/P_a columns require Copernicus attribution if redistributed. Future economic-variable-only non-GADM editions cover economics only; missing geography needs a separately authorised mapping.',
     'needs_review_GADM_fields_not_cleared', 'https://creativecommons.org/licenses/by/4.0/'),
    ('T06', '03_kummu/clean/kummu_2026_admin_gdp_pc.parquet', 'Kummu et al. v4 subnational GDP per capita PPP', ['KUMMU'], sidlist('03_kummu/clean/kummu_2026_admin_gdp_pc.parquet'),
     'Kummu, M., Kosonen, M., & Masoumzadeh Sayyar, S. (2025). Downscaled gridded global GDP per capita PPP (1990–2024; updated method; 2021 international dollars) (v4) [Data set]. Zenodo. https://doi.org/10.5281/zenodo.18429133. Article: https://doi.org/10.1038/s41597-025-04487-x. Accessed 2026-12-15.',
     '10.5281/zenodo.18429133;10.1038/s41597-025-04487-x', 'Dataset v4 DOI and article DOI.', 'KUMMU v4; ADM0/ADM1/ADM2 tabulated CSVs',
     ['https://zenodo.org/records/18429133'],
     'ADM0=0, ADM1=1, ADM2=2; no -1 in clean. All 1,525,194 level-2 rows carry downscaled_estimate, as do 23,034 level-1 rows (total 1,548,228). parent_id blank when exact ADM1 match is unavailable.',
     'No forecast status. downscaled_estimate totals 1,548,228 rows (level 1: 23,034; level 2: 1,525,194). estimated_extrapolated totals 33,793 rows across 1992–2024, only 5,918 in 2023–2024; 2023–2024 also include 93,832 downscaled_estimate. Model/estimated values are not direct observations.',
     'Kummu uses DOSE v2.11 input plus World Bank, IMF and Eurostat/OECD series; earlier versions and Dryad 2018 are distinct. Not to be mixed with DOSE v2.18 or summed.',
     'Measured from archived clean parquet; Zenodo record 18429133 manifest and checksums; source dictionary and parent crosswalk audit. Full clean table includes GADM-derived parent fields and is on hold; only the no-parent derived export and raw tabulated outputs are eligible for sharing.',
     'hold_full_clean_GADM_parent_fields_shared_export_only', 'https://creativecommons.org/licenses/by/4.0/'),
    ('T07', '04_eurostat/clean/eurostat_gdp_long.parquet', 'Eurostat regional GDP and per-capita GDP, NUTS 3', ['EUROSTAT-REG'], sidlist('04_eurostat/clean/eurostat_gdp_long.parquet'),
     'Eurostat. Gross domestic product (GDP) at current market prices by NUTS 3 region (nama_10r_3gdp). DOI: 10.2908/NAMA_10R_3GDP. API updated 2026-02-10; accessed 2026-12-15. https://ec.europa.eu/eurostat/databrowser/view/nama_10r_3gdp/default/table?lang=en',
     '10.2908/NAMA_10R_3GDP', 'Eurostat dataset DOI.', 'nama_10r_3gdp', ['https://ec.europa.eu/eurostat/databrowser/view/nama_10r_3gdp/default/table?lang=en'],
     'Countries level 0; NUTS/statistical regions level -1 (not asserted as administrative levels); NUTS 2024 classification.',
     'No 2026 rows; no forecast status; observed/provisional/break/estimated flags retained.',
     'Same Eurostat regional accounts family as GVA table; possible overlap with OECD; ARDECO compiles Eurostat regional inputs; NUTS correspondence is reference only.',
     'Measured from archived clean parquet; Eurostat JSON-stat API version 2.0, updated 2026-02-10, DOI and manifest; clean NUTS 2024 schema.',
     'allowed_with_attribution_with_exceptions', 'https://ec.europa.eu/eurostat/help/copyright-notice'),
    ('T08', '04_eurostat/clean/eurostat_gva_long.parquet', 'Eurostat regional GVA and sector detail, NUTS 3', ['EUROSTAT-REG'], sidlist('04_eurostat/clean/eurostat_gva_long.parquet'),
     'Eurostat. Gross value added at basic prices by NUTS 3 region (nama_10r_3gva). DOI: 10.2908/NAMA_10R_3GVA. API updated 2026-03-23; accessed 2026-12-15. https://ec.europa.eu/eurostat/databrowser/view/nama_10r_3gva/default/table?lang=en',
     '10.2908/NAMA_10R_3GVA', 'Eurostat dataset DOI.', 'nama_10r_3gva', ['https://ec.europa.eu/eurostat/databrowser/view/nama_10r_3gva/default/table?lang=en'],
     'Countries level 0; NUTS/statistical regions level -1; NUTS 2024 classification.',
     'No 2026 rows; no forecast status; derived/estimated/provisional/break flags retained.',
     'Shares regional-account family with Eurostat GDP and ARDECO; possible overlap with OECD GVA. Native NACE detail and derived canonical I/S coexist and must not be summed together.',
     'Measured from archived clean parquet; Eurostat JSON-stat API version 2.0, updated 2026-03-23, DOI and manifest; clean schema and derived flags. Clean table contains 24 XK (Kosovo) rows subject to the Eurostat non-commercial exception.',
     'allowed_with_attribution_with_exceptions_xk_noncommercial', 'https://ec.europa.eu/eurostat/help/copyright-notice'),
    ('T09', '05_oecd/clean/oecd_regional_gdp_gva_1992_2025.parquet', 'OECD Regional Economy GDP and GVA (CTRY/TL2/TL3)', ['OECD-REG'], sidlist('05_oecd/clean/oecd_regional_gdp_gva_1992_2025.parquet'),
     'OECD. Regional Economy: GDP (DSD_REG_ECO@DF_GDP) and GVA (DSD_REG_ECO@DF_GVA), dataflow version 2.4 [Data set]. OECD SDMX API; accessed 2026-12-15. https://data-explorer.oecd.org/',
     '', 'No dataset DOI found; dataflow identifiers are listed in other_ids.',
     'OECD.CFE.EDS:DSD_REG_ECO@DF_GDP(2.4);OECD.CFE.EDS:DSD_REG_ECO@DF_GVA(2.4)',
     ['https://sdmx.oecd.org/public/rest/data/OECD.CFE.EDS,DSD_REG_ECO@DF_GDP,2.4/all?format=csv', 'https://sdmx.oecd.org/public/rest/data/OECD.CFE.EDS,DSD_REG_ECO@DF_GVA,2.4/all?format=csv'],
     'CTRY level 0 (54 countries); TL2/TL3 statistical units level -1; native_level and grid_family retained, including mixed territorial-grid vintages.',
     'No explicit 2026 rows; no forecast status field; source status A/B/D/E/P and derived rows retained; E=estimated, P=provisional.',
     'EU rows often use Eurostat upstream; may overlap ARDECO (medium confidence); potential overlap with Eurostat regional datasets. Only current-price derived I/S rows pass closure checks.',
     'Measured from archived clean parquet; OECD SDMX dataflow 2.4 bulk CSV, metadata/codelists prepared 2026-12-15 and manifest checksums; clean upstream_source field.',
     'needs_review', 'https://www.oecd.org/en/about/terms-conditions.html'),
    ('T10', '06_github/clean/gennaioli2014.parquet', 'Gennaioli et al. (2014) regional GDP per capita', ['GENNAIOLI'], sidlist('06_github/clean/gennaioli2014.parquet'),
     'Gennaioli, N., La Porta, R., Lopez-de-Silanes, F., & Shleifer, A. (2014). Growth in regions. Journal of Economic Growth, 19, 259–309. https://doi.org/10.1007/s10887-014-9105-9. Supplementary workbook 10887_2014_9105_MOESM1_ESM.xlsx.',
     '10.1007/s10887-014-9105-9', 'Article DOI, not a data reuse licence; supplementary data restricted.', 'Data Regional Level; Table 9 excluded (interpolated)',
     ['https://link.springer.com/article/10.1007/s10887-014-9105-9'],
     'All rows level -1: source mixes states/provinces, NUTS regions, macro regions and combined units; no per-row administrative flag.',
     'No forecast status; 1992–2010 discrete 19 source years; author-harmonised PPP values, base unspecified; not raw national accounts.',
     'No verified upstream edges; distinct from DOSE/Kummu. No redistribution licence found; article DOI is not a data licence.',
     'Measured from archived clean parquet; Springer supplementary workbook sheet/header audit, Table 9 endpoint check, and clean qa flags.',
     'restricted_no_redistribution', 'https://link.springer.com/article/10.1007/s10887-014-9105-9'),
    ('T11', '07_china/clean/china_gdp_long_1992_2025.parquet', 'China/HMT internal GDP and GVA panel', ['CHINA-INTERNAL'], sidlist('07_china/clean/china_gdp_long_1992_2025.parquet'),
     'Global-RDB-GDP China/HMT internal compilation (1992–2025) [internal data set]. Derived from Chinese statistical yearbooks and other statistical inputs; no public source URL and no redistribution licence.',
     '', 'No public dataset DOI; internal compilation.', 'Internal panels A/B v3; provincial, prefectural and county views', [],
     'Levels 0–3 and -1; multiple county/prefecture boundaries and mixed statistical units; native level flags retained.',
     '2025 predicted_growth rows 18,016; interpolated 12,724; parent_backcast 794; mixed chains and proxies; 2026 absent. Do not present 2025 as an official observation.',
     'Internal HMT proxy rows mention World Bank/Maddison partial upstream; statistical yearbooks and third-party compilations have separate restrictions. No public redistribution; excluded from any public subset.',
     'Measured from archived clean parquet and internal source audit; 538,723 rows; status counts retained; no public source URL. Validation and row flags document provenance.',
     'internal_only_no_public_license', ''),
    ('T12', '09_ardeco/clean/ardeco_gdp_gva_total_nuts.parquet', 'ARDECO total GDP, GVA and GDP per capita (NUTS 2024)', ['ARDECO'], sidlist('09_ardeco/clean/ardeco_gdp_gva_total_nuts.parquet'),
     'European Commission, Joint Research Centre & DG Regional and Urban Policy. ARDECO, NUTS 2024 extract, API snapshot exported 2026-12-15 [Data set]. https://territorial.ec.europa.eu/ardeco/explorer. Methodological note JRC138212 (2024).',
     '', 'No bulk dataset DOI found; Zenodo 10.5281/zenodo.17244367 is a two-file demo deposit only; method note handle JRC138212.',
     'SOVGD;SUVGD;SOVGE;SUVGE;SOVGDP;SUVGDP; NUTS 2024',
     ['https://territorial.ec.europa.eu/ardeco/explorer', 'https://territorial.ec.europa.eu/ardeco-api-v2/rest/export/SOVGD?versions=2024&unit=MIO_EUR2020&format=csv-row', 'https://publications.jrc.ec.europa.eu/repository/handle/JRC138212'],
     'NUTS0 confirmed countries level 0; all NUTS1/2/3 statistical units level -1 in clean (native_level NUTS1/2/3); EU27/Extra-Regio isolated outside main table.',
     '2026 status ardeco_forecast_ameco 15,930 rows; 2025 estimate_or_forecast 15,981; 1992–1999 backcast 124,692; 2000–2024 mixed official/estimate. Not observed annual GDP for 2025–2026.',
     'ARDECO compiles Eurostat and national/regional sources (2000–2024 shared upstream), overlaps OECD regional accounts (medium confidence); 1992–1999 backcast; 2025–2026 AMECO-downscaled forecasts. Do not sum with Eurostat/OECD as independent.',
     'Measured from archived clean parquet; ARDECO REST export snapshot 2026-12-15 (51/51 HTTP 200), metadata lastBatch 2026-11-17, JRC138212; official explorer returned maintenance during 2026-12-15 recheck; Zenodo record 17244367 contains only demo CSVs.',
     'needs_review', 'https://territorial.ec.europa.eu/ardeco/explorer'),
    ('T13', '09_ardeco/clean/ardeco_gva_sector_nuts.parquet', 'ARDECO sector GVA (NACE Rev. 2, NUTS 2024)', ['ARDECO'], sidlist('09_ardeco/clean/ardeco_gva_sector_nuts.parquet'),
     'European Commission, Joint Research Centre & DG Regional and Urban Policy. ARDECO sector GVA, NUTS 2024 extract, API snapshot exported 2026-12-15 [Data set]. https://territorial.ec.europa.eu/ardeco/explorer. Methodological note JRC138212 (2024).',
     '', 'No bulk dataset DOI found; Zenodo 10.5281/zenodo.17244367 is a demo deposit only; method note handle JRC138212.',
     'SUVGZ;SOVGZ; NACE Rev.2 detail; derived current-EUR I/S',
     ['https://territorial.ec.europa.eu/ardeco/explorer', 'https://territorial.ec.europa.eu/ardeco-api-v2/rest/export/SOVGZ?versions=2024&unit=MIO_EUR2020&format=csv-row&sector=A', 'https://publications.jrc.ec.europa.eu/repository/handle/JRC138212'],
     'NUTS0 confirmed countries level 0; NUTS1/2/3 statistical units level -1 in clean; no EU27/Extra-Regio rows in main table.',
     '2025 estimate/forecast statuses: 42,418 base + 3,542 derived; 1995–1999 backcast; no 2026 sector rows. Derived current-EUR I/S only where closure within 1%.',
     'Shares Eurostat/NSO upstream and overlaps OECD; native detail and derived I/S coexist and must not be added. 2016/2021 NUTS versions only comparison; clean uses NUTS 2024.',
     'Measured from archived clean parquet; ARDECO REST export snapshot 2026-12-15 (51/51 HTTP 200), metadata lastBatch 2026-11-17, JRC138212; closure audit; explorer maintenance noted during 2026-12-15 recheck.',
     'needs_review', 'https://territorial.ec.europa.eu/ardeco/explorer'),
    ('T14', '10_latam/clean/cepalstat_latam_subnational_gdp_1992_latest.parquet', 'CEPALSTAT Latin America subnational GDP and GVA', ['CEPALSTAT'], sidlist('10_latam/clean/cepalstat_latam_subnational_gdp_1992_latest.parquet'),
     'Economic Commission for Latin America and the Caribbean (ECLAC/CEPAL). CEPALSTAT Regional Accounts: Sub-national accounts, 11 Latin American countries [Data set]. API v2.0.0 extract accessed 2026-12-15. https://statistics.cepal.org/portal/cepalstat/subnational-statistics.html?lang=en',
     '', 'No dataset DOI found; API spec v2.0.0 and indicator IDs.', 'CEPALSTAT API v2.0.0; 74 indicators retained from 78 catalogued; 11 countries',
     ['https://statistics.cepal.org/portal/cepalstat/subnational-statistics.html?lang=en', 'https://api-cepalstat.cepal.org/apispec_1.json'],
     'Level 0 countries (11) and level 1 subnational units (239); no level 2/3 or unverified -1 in main extract.',
     'No forecast status; source_estimate 5,160 rows; preliminary/provisional/special-geography flags separate. Frozen Ecuador 4951/4955 conflicts isolated.',
     'Potential overlap with national accounts/WDI not verified row-by-row; CEPALSTAT indicators come from national statistical sources. Site terms restrict redistribution.',
     'Measured from archived clean parquet; CEPALSTAT API v2.0.0 extraction 2026-12-15, indicator metadata, 78-indicator catalogue, and QA; website terms; portal page has no single dataset version.',
     'restricted_no_public_license', 'https://www.cepal.org/en/terminos-y-condiciones-sobre-el-uso-del-sitio-web-entre-la-cepal-y-el-usuario'),
    ('T15', '11_asia/clean/geda_regional_gdp_2005.parquet', 'IDE-JETRO GEDA 2005 regional GDP', ['GEDA'], sidlist('11_asia/clean/geda_regional_gdp_2005.parquet'),
     'Kumagai, S., et al. (2013). Geo-Economic Dataset for Asia (GEDA), reference year 2005 [Data set]. IDE-JETRO. https://www.ide.go.jp/English/Data/Geda/. Accessed 2026-12-15.',
     '', 'No dataset DOI found; reference year 2005.', 'GEDA 2005; 18 economy basic workbooks; Thailand industry workbook',
     ['https://www.ide.go.jp/English/Data/Geda/', 'https://www.ide.go.jp/English/Data/Geda/use.html'],
     'Levels 0 (4), 1 (2,268), 2 (467) and -1 (2: special aggregate/unverified Nay Pyi Taw); native_level retained; Bangladesh ADM2 parent unknown.',
     'No forecast status; all 2,741 rows status compiled_estimate; reference year 2005 only.',
     'Related Asian coverage overlap with ADB KIDB (low confidence, different provider/year); no same-source evidence. GEDA redistribution prohibited; 25 Thailand industry columns are components of GDP, not addable to TOTAL.',
     'Measured from archived clean parquet; IDE-JETRO GEDA page/use terms; 19 source workbooks and checksum manifest; source dictionary and 25-industry sum check.',
     'restricted_no_redistribution', 'https://www.ide.go.jp/English/Data/Geda/use.html'),
    ('T16', '11_asia/clean/kidb_national_subnational_2000_2025.parquet', 'ADB Key Indicators Database national and subnational GDP/GVA', ['KIDB'], sidlist('11_asia/clean/kidb_national_subnational_2000_2025.parquet'),
     'Asian Development Bank. Key Indicators Database (KIDB), National Accounts, SDMX API v5 [Data set]. Accessed 2026-12-15. https://kidb.adb.org/.',
     '', 'No dataset DOI found; KIDB SDMX API v5.', 'NGDP_XDC;NGDPVA_XDC;NGDPPC_XDC', ['https://kidb.adb.org/', 'https://kidb.adb.org/terms'],
     'Level 0 economies (50), level 1 first-level subnational units, level -1 aggregates/unverified special units (239 rows).',
     'No forecast status; estimate_adb 102 + estimate_provisional 3; provisional 668 and break-in-series 238 retained; no 2026 rows.',
     'Related Asian coverage overlap with GEDA (low confidence, different provider/year); no same-source evidence. KIDB terms allow attribution-based use but retain third-party content exceptions; the table is not cleared for redistribution at this time. Preserve DATA_SOURCE/OBS_STATUS.',
     'Measured from archived clean parquet; KIDB SDMX API v5 download 2026-12-15, terms page, 25-resource SHA-256 verification, and OBS_VALUE×10^UNIT_MULT recomputation. Clean table has 52 providers: 51 non-ADB providers contribute 19,756 rows and ADB contributes 105 rows; third-party content is reserved and the full table is on hold.',
     'hold_pending_third_party_clearance', 'https://kidb.adb.org/terms'),
]
stats = {}
total = 0
for tid, rel, title, ckeys, sids, *rest in table_defs:
    f = panel / rel
    t = pq.read_table(f, columns=['source', 'year', 'level', 'measure', 'status', 'value']).to_pydict()
    rows = len(t['source'])
    assert sids == assign[rel]['source_ids']
    bysrc = {}
    for i, s in enumerate(t['source']):
        bysrc.setdefault(s, []).append(i)
    cov = []
    for s, idx in bysrc.items():
        ys = sorted({t['year'][i] for i in idx})
        lv = Counter(str(t['level'][i]) for i in idx)
        ms = Counter(t['measure'][i] for i in idx)
        st = Counter(t['status'][i] for i in idx)
        z = sum(t['value'][i] == 0 for i in idx)
        ng = sum(t['value'][i] < 0 for i in idx)
        cov.append(OrderedDict(table_id=tid, clean_table=pathlib.PurePosixPath(rel).name, source=s,
                               rows=len(idx), year_min=min(ys), year_max=max(ys), year_count=len(ys),
                               years_present=';'.join(map(str, ys)),
                               levels=';'.join(f'{k}:{v}' for k, v in sorted(lv.items(), key=lambda kv: int(kv[0]))),
                               measures=';'.join(f'{k}:{v}' for k, v in sorted(ms.items())),
                               statuses=';'.join(f'{k}:{v}' for k, v in sorted(st.items())),
                               zero_value_rows=z, negative_value_rows=ng))
    lv = Counter(str(t['level'][i]) for i in range(rows))
    ms = Counter(t['measure'])
    st = Counter(t['status'])
    ys = {y for y in t['year']}
    z = sum(v == 0 for v in t['value'])
    ng = sum(v < 0 for v in t['value'])
    citation, doi, doi_scope, other_ids, official_urls, level_note, forecast_rule, overlap_note, evidence_basis, rights_status, rights_url = rest
    T.append(OrderedDict(table_id=tid, clean_table=pathlib.PurePosixPath(rel).name, snapshot_path=rel, title=title,
                         citation_keys=';'.join(ckeys), source_ids=';'.join(sids), citation=citation, doi=doi,
                         doi_scope=doi_scope, other_ids=other_ids, official_urls=';'.join(official_urls),
                         observed_year_min=min(ys), observed_year_max=max(ys),
                         levels=';'.join(f'{k}:{v}' for k, v in sorted(lv.items(), key=lambda kv: int(kv[0]))),
                         geo_level_note=level_note, rows=rows,
                         measure_counts=';'.join(f'{k}:{v}' for k, v in sorted(ms.items())),
                         status_counts=';'.join(f'{k}:{v}' for k, v in sorted(st.items())),
                         zero_value_rows=z, negative_value_rows=ng, forecast_rule=forecast_rule,
                         overlap_edge_ids='', overlap_note=overlap_note, evidence_basis=evidence_basis,
                         rights_status=rights_status, rights_url=rights_url, coverage_file='metadata/coverage.csv'))
    stats[tid] = cov
    total += rows

wdi_urls = [r['official_url'] for r in S if r['source_id'].startswith('WDI_') and r['source_id'] != 'WDI_WBC']
T[0]['official_urls'] = ';'.join(wdi_urls)

edge_rel = {
    'same_source_database_different_table': 'Same UNSD AMA database, Table 2 (current USD) and Table 6 (constant 2020 USD); different price bases, not interchangeable.',
    'same_provider_world_bank_wdi_different_product': 'Same WDI API family; country directory is an identifier reference, not a GDP/GVA series.',
    'same_measure_different_price_basis': 'Same WDI provider and related measure but different price/currency basis; do not add or treat as independent.',
    'same_provider_aggregate_vs_per_capita': 'Same WDI provider; total and per-capita are different measures.',
    'same_provider_total_vs_manufacturing_subsector': 'Same WDI provider; manufacturing is a subsector of industry and must not be added.',
    'same_provider_eurostat_national_accounts_different_dataset': 'Same Eurostat provider; different national-accounts datasets; not independent observations.',
    'same_provider_eurostat_regional_accounts_different_measure': 'Same Eurostat regional-account family; GDP and GVA are different measures.',
    'same_provider_national_vs_nuts3_regional_dataset': 'Same Eurostat provider; national and NUTS3 regional datasets have different geographic scope.',
    'eurostat_reference_table_for_regional_dataset': 'Eurostat NUTS correspondence supports classification of the regional dataset; reference only.',
    'same_dataset_latest_supersedes_earlier_version': 'Later version supersedes earlier version; versions must not be mixed.',
    'same_dataset_latest_supersedes_earlier_version_not_archived': 'Later version supersedes earlier referenced version; earlier version not separately archived.',
    'same_dataset_adjacent_versions': 'Adjacent DOSE versions; version records remain distinct and not mingled.',
    'paper_describes_dataset_but_document_license_separate': 'Paper describes DOSE but document licence is separate from data deposit.',
    'gsm_uses_dose_version_as_upstream_input': 'GSM-GDP description names DOSE V2.14 as input; this is not DOSE v2.18.',
    'same_zenodo_deposit_supplementary_files': 'Same GSM V1.0 Zenodo deposit; supplementary files are not amount tables.',
    'same_zenodo_deposit_geometry_reference': 'Same GSM V1.0 Zenodo deposit; GID_shapfile.rar is geography/name reference, not GDP data.',
    'same_dataset_version_chain': 'Kummu version chain; later version supersedes earlier; earlier versions only for reconciliation.',
    'kummu_bundled_code_input_data_uses_dose_v2_11_copy': 'Kummu bundled code-input data include DOSE V2.11; auxiliary input, not DOSE v2.18.',
    'kummu_code_input_uses_world_bank_gdp_pc_ppp_series': 'Kummu code input uses World Bank GDP per capita PPP series; same provider but not an independent clean-table source.',
    'kummu_input_uses_weo_apr2025_file_same_imf_family_different_vintage': 'Kummu input uses WEO April 2025 file; same IMF family, different vintage from WEO October 2026 clean table.',
    'kummu_input_uses_oecd_tl3_sep2023_file_same_oecd_family_different_release': 'Kummu input uses OECD TL3 September 2023 file; same OECD family, different release from dataflow 2.4.',
    'kummu_input_uses_eurostat_nuts2_gdp_pps_same_eurostat_family': 'Kummu input uses Eurostat NUTS2 GDP PPS series; same Eurostat family as regional tables.',
    'github_code_repository_generates_or_documents_dataset': 'Kummu code repository documents/generates dataset; code licence is separate from data terms.',
    'related_earlier_product_same_author_distinct_dataset': 'Earlier Dryad 2018 product by same author group; distinct dataset, not in clean.',
    'same_provider_oecd_regional_economy_same_release_different_measure': 'Same OECD Regional Economy release; GDP and GVA are different measures.',
    'same_oecd_tl2024_reference_release': 'Same OECD TL2024 reference release; correspondence and grid documentation.',
    'oecd_reference_correspondence_for_regional_dataset': 'OECD TL2024 correspondence supports regional dataset classification; reference only.',
    'ardeco_compiles_eurostat_and_national_sources': 'ARDECO compiles Eurostat and national sources; not independent and shared upstream.',
    'ardeco_may_overlap_oecd_regional_accounts_compilation': 'ARDECO and OECD regional accounts may overlap through shared national-account inputs; medium confidence, not verified row-by-row.',
    'note_documents_database_document_license_does_not_license_database': 'Methodological note documents ARDECO; note licence does not license the database.',
    'china_internal_hmt_proxy_rows_mention_worldbank_maddison_partial_upstream': 'Internal HMT proxy rows mention World Bank/Maddison as partial upstream; internal source not public.',
    'un_roster_uses_m49_reference_mapping': 'UN roster uses M49 reference mapping.',
    'release_denominator_union_of_un_roster_and_wb217_directory': 'Audit denominator combines UN 2024 roster and World Bank 217-economy directory; 223 baseline entities are not 223 sovereign states.',
    'possible_upstream_overlap_same_national_accounts_system_not_identical_datasets': 'Possible overlap through the same national-accounts system; datasets are not identical and overlap is not verified row-by-row.',
    'ardeco_compiles_eurostat_national_accounts_upstream': 'ARDECO compiles Eurostat national-accounts inputs; shared upstream documented in JRC138212.',
    'related_region_overlap_different_provider_different_period': 'GEDA and KIDB both cover Asian economies but differ in provider, period and design; low-confidence overlap, not same source.',
    'potential_overlap_national_accounts_not_verified': 'CEPALSTAT data come from national statistical offices; potential overlap with national accounts/WDI not verified row-by-row.',
    'crosswalk_uses_dose_level_reference': 'Level crosswalk uses DOSE v2.18 as reference; no GDP values.',
    'crosswalk_uses_kummu_level_reference': 'Level crosswalk uses Kummu adm1/adm2 tables as reference; no GDP values.',
    'crosswalk_uses_oecd_tl2024_reference': 'Level crosswalk uses OECD TL2024 correspondence as reference.',
    'crosswalk_uses_eurostat_nuts_reference': 'Level crosswalk uses Eurostat NUTS correspondence as reference.',
}
raw_edges = list(csv.DictReader((panel / '92_catalog/same_source_edges.csv').open(encoding='utf-8-sig')))
member = {}
for r in T:
    for sid in r['source_ids'].split(';'):
        member.setdefault(sid, set()).add(r['table_id'])
edges = []
bytable = {r['table_id']: [] for r in T}
for e in raw_edges:
    ev = edge_rel.get(e['relation'], 'Recorded source relationship; interpret relation and confidence; see source records.')
    ft = ';'.join(sorted(member.get(e['from_source_id'], [])))
    tt = ';'.join(sorted(member.get(e['to_source_id'], [])))
    edges.append(OrderedDict(edge_id=e['edge_id'], from_source_id=e['from_source_id'], to_source_id=e['to_source_id'],
                             relation=e['relation'], evidence=ev, confidence=e['confidence'], from_tables=ft, to_tables=tt))
    for tid in sorted(member.get(e['from_source_id'], set()) | member.get(e['to_source_id'], set())):
        bytable[tid].append(e['edge_id'])
extra_edges = [
    ('E073', 'PURR_IDN_PDRB_2000BOUNDS', 'BPS_PDRB_IDN', 'purr_compiles_bps_pdrb_into_2000_vintage_panel',
     'PURR candidate metadata identifies BPS subnational PDRB as upstream and harmonises post-2000 splits to fixed 2000-vintage boundaries; PURR data guide quotes BPS Terms of Use clause 13.', 'high'),
    ('E074', 'PURR_IDN_PDRB_2000BOUNDS', 'DOSE_V2_18', 'possible_indonesia_province_overlap_different_granularity',
     'PURR covers 361 Indonesian districts (level 2) under fixed 2000 boundaries; DOSE covers Indonesia at level 1 (33 provinces). Potential province-level overlap is not row-verified; do not sum across sources.', 'medium'),
    ('E075', 'PURR_IDN_PDRB_2000BOUNDS', 'ASIA_ADB_KIDB', 'possible_indonesia_province_overlap_different_granularity',
     'PURR covers 361 Indonesian districts (level 2); KIDB covers Indonesia at level 1 (38 provinces). Potential province-level overlap is not row-verified; do not sum across sources.', 'medium'),
    ('E076', 'PURR_IDN_PDRB_2000BOUNDS', 'ASIA_GEDA_2005', 'possible_indonesia_province_overlap_different_reference_year',
     'PURR covers Indonesian districts 1996–2025; GEDA covers Indonesian provinces for reference year 2005 (33 provinces). Potential overlap differs in year and level and is not row-verified.', 'medium'),
    ('E077', 'ASIA_ADB_KIDB_ADB_ONLY', 'ASIA_ADB_KIDB', 'reviewed_adb_only_subset_of_kidb_full_table',
     'ADB-only subset has 77 rows, all DATA_SOURCE=Asian Development Bank (AFG/MMR/TKM/PLW/TJK, 2000–2025); it is a separately reviewed extract of KIDB. The 52-provider full KIDB table remains on hold, and permission for this subset does not extend to other provider rows.', 'high'),
    ('E078', 'COL_DIVIPOLA_GDXC_W37W', 'DANE_VAM_MUNICIPIO', 'geographic_code_reference_for_municipal_gva',
     'DIVIPOLA gdxc-w37w is DANE’s municipal code/name reference used to validate the Colombian municipal GVA candidate; it is a geographic directory, not an amount source and not a licence for the DANE GVA table.', 'high'),
]
for eid, fr, to, rel, ev, conf in extra_edges:
    ft = ';'.join(sorted(member.get(fr, [])))
    tt = ';'.join(sorted(member.get(to, [])))
    edges.append(OrderedDict(edge_id=eid, from_source_id=fr, to_source_id=to, relation=rel, evidence=ev,
                             confidence=conf, from_tables=ft, to_tables=tt))
    for tid in sorted(member.get(fr, set()) | member.get(to, set())):
        bytable[tid].append(eid)
for r in T:
    if r['table_id'] == 'T05':
        r['overlap_note'] += ' Separate PURR Indonesia district candidate may overlap DOSE at province level (not row-verified; outside the 16 tables).'
    elif r['table_id'] in ('T15', 'T16'):
        r['overlap_note'] += ' Separate PURR Indonesia district candidate may overlap this source at province level (not row-verified; outside the 16 tables).'
    r['overlap_edge_ids'] = ';'.join(bytable[r['table_id']])
with (root / 'metadata/upstream_edges.csv').open('w', encoding='utf-8', newline='') as f:
    w = csv.DictWriter(f, fieldnames=list(edges[0].keys()))
    w.writeheader()
    w.writerows(edges)
with (root / 'metadata/tables.csv').open('w', encoding='utf-8', newline='') as f:
    w = csv.DictWriter(f, fieldnames=list(T[0].keys()))
    w.writeheader()
    w.writerows(T)
allcov = [r for tid in stats for r in stats[tid]]
with (root / 'metadata/coverage.csv').open('w', encoding='utf-8', newline='') as f:
    w = csv.DictWriter(f, fieldnames=list(allcov[0].keys()))
    w.writeheader()
    w.writerows(allcov)

# Optional public-safe snapshot of the final rights allowlist (allow + hold decisions).
# Prefer the v0.2.0 allowlist when present, otherwise fall back to the earlier final allowlist.
final_v020 = panel / '97_distribution/rights/final_v020/allowlist.csv'
final_prev = panel / '97_distribution/rights/final/allowlist.csv'
final_src = final_v020 if final_v020.is_file() else final_prev
release_src = final_src if final_src.is_file() else (panel / '97_distribution/rights/releaseable_subset.csv')
if release_src.is_file():
    def public_text(value):
        text = re.sub(r'\bC0\d\b', '', value or '')
        text = re.sub(r'\bB0\d\b', '', text)
        text = text.replace('formal_final_20261215_v2', '2026-12-15').replace('internal 93 coverage', 'the coverage-export source matrix')
        return ' '.join(text.split())

    rp_fields = ['release_item_id', 'relative_path', 'path_prefix', 'decision', 'source_id', 'scope',
                 'license', 'license_url', 'source_url', 'version', 'attribution',
                 'original_sha256', 'original_bytes', 'note']
    rp_rows = []
    for row in csv.DictReader(release_src.open(encoding='utf-8-sig', newline='')):
        rel = row.get('relative_path', '')
        prefix = ''
        note = ''
        if rel.startswith('02_dose/downloads/gsm_v1.0_xlsx/'):
            prefix = '02_dose/downloads/gsm_v1.0_xlsx/'
            rel = ''
            note = 'GSM V1.0 workbook; held out of the distribution because its container carries document properties and technical packaging restrictions; use the published format-converted economic CSV instead.'
        elif any(x in rel for x in ('{{', 'SECRET')):
            prefix = rel.rsplit('/', 1)[0] + '/' if '/' in rel else ''
            rel = ''
            note = 'Path contains an unresolved placeholder; matched by path_prefix only in this public policy snapshot.'
        rp_rows.append(OrderedDict(release_item_id='', relative_path=rel, path_prefix=prefix,
                                   decision=row.get('decision', ''), source_id=row.get('source_id', ''),
                                   scope=row.get('scope', ''),
                                   license=public_text(row.get('license', '')),
                                   license_url=row.get('license_url', ''),
                                   source_url=row.get('source_url', ''),
                                   version=public_text(row.get('version', '')),
                                   attribution=public_text(row.get('attribution', '')),
                                   original_sha256=row.get('sha256', ''), original_bytes=row.get('bytes', ''),
                                   note=note))
    rp_rows.sort(key=lambda r: (r['relative_path'] or r['path_prefix'], r['source_id'], r['scope'], r['decision']))
    for i, r in enumerate(rp_rows, 1):
        r['release_item_id'] = f'R{i:02d}'
    with (root / 'metadata/release_policy.csv').open('w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=rp_fields)
        w.writeheader()
        w.writerows(rp_rows)
    print('release policy items', len(rp_rows), 'allow', sum(r['decision'] == 'allow' for r in rp_rows))

print('sources', len(S), 'tables', len(T), 'coverage rows', len(allcov), 'edges', len(edges), 'total rows', total)
print('row checks', sum(int(r['rows']) for r in T), sum(int(r['rows']) for r in allcov))
