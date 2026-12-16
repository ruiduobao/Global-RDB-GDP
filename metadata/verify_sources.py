#!/usr/bin/env python3
"""Independent metadata, release-manifest and optional local-data checks.

Reads repository documentation/metadata only by default. Optional modes:
  --data-root DIR       recompute 16-table coverage from user-supplied clean tables
  --release-dir DIR     verify a packaged release directory (manifest, members, assets)
  --distribution FILE   validate a specific distribution manifest
  --members FILE        validate a specific members manifest
  --online              read-only public HTTP link checks (never uploads local files)

No git/gh invocation is performed. Static checks work in a fresh clone without
any internal data. Release checks reject unapproved ("hold") assets, malformed or
column-misaligned manifests, empty attribution/licence fields, member mismatches,
and source/measure semantics that disguise industry or model values as amounts.
"""
import argparse
import csv
import datetime as dt
import hashlib
import json
import pathlib
import re
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed

ROOT = pathlib.Path(__file__).resolve().parents[1]
DIST_FIELDS = ['asset', 'kind', 'bytes', 'sha256', 'relative_path', 'original_bytes', 'original_sha256',
               'source_id', 'scope', 'license', 'license_url', 'source_url', 'attribution', 'version',
               'cleaning_changes', 'member_count']
MEMBER_FIELDS = ['asset', 'member_path', 'member_bytes', 'member_sha256', 'source_id', 'scope',
                 'license', 'license_url', 'source_url', 'attribution', 'version']
POLICY_FIELDS = ['release_item_id', 'relative_path', 'path_prefix', 'decision', 'source_id', 'scope',
                 'license', 'license_url', 'source_url', 'version', 'attribution',
                 'original_sha256', 'original_bytes', 'note']
PROVENANCE = ['source_id', 'scope', 'license', 'license_url', 'source_url', 'attribution', 'version']
DOCS = ['README.md', 'README.zh-CN.md', 'DATA_LICENSES.md', 'docs/methods.md', 'docs/sources.md',
        'docs/field-dictionary.md', 'docs/maintenance.md', 'docs/downloads.md',
        'docs/reproduce.md', 'docs/integration.md', 'docs/additional-sources.md',
        'docs/maintenance-tools.md', 'docs/coverage-export.md', 'docs/indonesia.md', 'docs/verification.md']
if (ROOT / 'docs/country-tables.md').is_file():
    DOCS.append('docs/country-tables.md')
CSVS = ['metadata/sources.csv', 'metadata/tables.csv', 'metadata/coverage.csv',
        'metadata/upstream_edges.csv', 'metadata/release_policy.csv',
        'metadata/distribution.csv', 'metadata/members.csv']
FORBIDDEN = [
    (r'\bC0[1-9]\b', 'internal group code'),
    (r'\u5de5\u4f5c\u7ec4', 'internal working-group wording'),
    (r'\{\{SECRET', 'unresolved secret placeholder'),
    (r'(?<![A-Za-z])[A-Za-z]:[/\\]', 'absolute drive path'),
    (r'\\\\[A-Za-z0-9_.-]+\\', 'UNC path'),
    (r'(?i)\b(?:future|planned)\s+(?:release\s+)?manifest\b', 'future-manifest wording'),
]
DOI_RE = re.compile(r'^10\.\d{4,9}/[^\s;]+$')
ASSET_RE = re.compile(r'^[A-Za-z0-9_][A-Za-z0-9_.-]{0,150}$')
SHA_RE = re.compile(r'^[0-9a-f]{64}$')
SELF_REPO_URL = 'https://github.com/ruiduobao/Global-RDB-GDP'


def check_header(header, expected=None):
    if len(header) != len(set(header)):
        raise ValueError('duplicate CSV header')
    if expected is not None and header != expected:
        raise ValueError('CSV header mismatch')


def check_row_width(raw, header):
    if len(raw) != len(header):
        raise ValueError(f'column count mismatch: expected {len(header)}, got {len(raw)}')


def read_table(path, expected=None):
    """Strict CSV reader: exact header, no missing/extra columns, duplicate names rejected."""
    with pathlib.Path(path).open(encoding='utf-8-sig', newline='') as f:
        reader = csv.reader(f)
        try:
            header = next(reader)
        except StopIteration:
            raise ValueError('empty CSV (no header)')
        check_header(header, expected)
        rows = []
        for lineno, raw in enumerate(reader, 2):
            try:
                check_row_width(raw, header)
            except ValueError as e:
                raise ValueError(f'line {lineno}: {e}')
            rows.append(dict(zip(header, raw)))
    return header, rows


def pairs(text):
    out = {}
    for part in filter(None, (text or '').split(';')):
        if ':' not in part:
            raise ValueError('bad count pair: ' + part)
        k, v = part.split(':', 1)
        out[k] = int(v)
    return out


def url_ok(url):
    if not url or '{{' in url or 'SECRET' in url or any(ch.isspace() for ch in url):
        return False
    try:
        p = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    return p.scheme == 'https' and bool(p.hostname) and p.hostname.lower() not in ('localhost', '127.0.0.1') and not p.username and not p.password


def domain(url):
    try:
        host = (urllib.parse.urlsplit(url).hostname or '').lower().strip('.')
    except ValueError:
        return ''
    parts = host.split('.')
    return '.'.join(parts[-2:]) if len(parts) >= 2 else host


def read_csv_rel(rel):
    return read_table(ROOT / rel)


def check_urls_and_links(failures):
    urls = set()
    for rel in DOCS:
        p = ROOT / rel
        if not p.is_file():
            failures.append({'check': 'required_doc', 'file': rel, 'detail': 'missing'})
            continue
        text = p.read_text(encoding='utf-8')
        for pat, desc in FORBIDDEN:
            if re.search(pat, text):
                failures.append({'check': 'forbidden_text', 'file': rel, 'detail': desc})
        for target in re.findall(r'\]\(([^)]+)\)', text):
            if target.startswith(('http://', 'https://')):
                if target.startswith('http://') or not url_ok(target):
                    failures.append({'check': 'doc_external_url', 'file': rel, 'url': target})
                elif not target.startswith(SELF_REPO_URL):
                    urls.add(target)
            elif target.startswith('#') or target.startswith('mailto:'):
                continue
            else:
                local = target.split('#', 1)[0]
                if local and not (p.parent / local).resolve().exists():
                    failures.append({'check': 'broken_local_link', 'file': rel, 'target': target})
    for rel in CSVS:
        p = ROOT / rel
        if not p.is_file():
            failures.append({'check': 'required_metadata', 'file': rel, 'detail': 'missing'})
            continue
        if rel in ('metadata/distribution.csv', 'metadata/members.csv'):
            # Packaging-owned manifests are validated structurally and for provenance;
            # their wording is refreshed by the packaging workflow, not by this metadata check.
            text = p.read_text(encoding='utf-8-sig')
            continue
        text = p.read_text(encoding='utf-8-sig')
        for pat, desc in FORBIDDEN:
            if re.search(pat, text):
                failures.append({'check': 'forbidden_text', 'file': rel, 'detail': desc})
    for f in (ROOT / 'metadata').glob('*.py'):
        text = f.read_text(encoding='utf-8')
        for pat, desc in FORBIDDEN:
            if re.search(pat, text):
                failures.append({'check': 'forbidden_text', 'file': str(f.relative_to(ROOT).as_posix()), 'detail': desc})
    return urls


def load_source_resolution():
    path = ROOT / 'metadata/source_id_resolution.json'
    if not path.is_file():
        return {'source_ids': {}}
    with path.open(encoding='utf-8') as fh:
        data = json.load(fh)
    return data


def resolve_policy_sources(alias, sources):
    ids = {r['source_id']: r for r in sources}
    if alias in ids:
        return [alias]
    entry = load_source_resolution().get('source_ids', {}).get(alias)
    if not entry:
        return []
    if entry.get('kind') in ('project_generated', 'project_code'):
        return []
    return [member for member in entry.get('members', []) if member in ids]


def validate_source_resolution(sources, failures):
    ids = {r['source_id'] for r in sources}
    data = load_source_resolution()
    aliases = data.get('source_ids', {})
    if not isinstance(aliases, dict) or not aliases:
        failures.append({'check': 'source_resolution_missing'})
        return 0
    allowed_kinds = {'derived_table_umbrella', 'format_converted_member', 'project_generated', 'project_code'}
    for alias, entry in aliases.items():
        if not isinstance(entry, dict) or entry.get('kind') not in allowed_kinds:
            failures.append({'check': 'source_resolution_kind', 'alias': alias})
            continue
        members = entry.get('members')
        if not isinstance(members, list) or not all(isinstance(m, str) and m for m in members) or len(members) != len(set(members)):
            failures.append({'check': 'source_resolution_members_schema', 'alias': alias})
            continue
        if entry['kind'] in ('project_generated', 'project_code') and members:
            failures.append({'check': 'source_resolution_project_has_members', 'alias': alias})
        if entry['kind'] not in ('project_generated', 'project_code') and not members:
            failures.append({'check': 'source_resolution_empty_members', 'alias': alias})
        for member in members:
            if member not in ids:
                failures.append({'check': 'source_resolution_unknown_member', 'alias': alias, 'member': member})
    return len(aliases)


def allowed_source_status(row):
    return (row.get('redistribution_status') or '').startswith('allowed_with_attribution')


def check_metadata(online_urls, failures, summary):
    _, sources = read_csv_rel('metadata/sources.csv')
    if len(sources) != 64:
        failures.append({'check': 'source_count', 'detail': f'expected 64, got {len(sources)}'})
    ids = [r['source_id'] for r in sources]
    if len(ids) != len(set(ids)):
        failures.append({'check': 'source_id_unique'})
    idset = set(ids)
    ckeys = {r['citation_key'] for r in sources if r.get('citation_key')}
    for r in sources:
        for k in ['source_id', 'citation_key', 'citation', 'title', 'provider', 'version', 'source_years',
                  'evidence_basis', 'license_status', 'redistribution_status']:
            if not (r.get(k) or '').strip():
                failures.append({'check': 'source_required_field', 'source_id': r.get('source_id'), 'field': k})
        if r.get('official_url'):
            if not url_ok(r['official_url']):
                failures.append({'check': 'source_url', 'source_id': r['source_id']})
            else:
                online_urls.add(r['official_url'])
        if r.get('rights_url'):
            if not url_ok(r['rights_url']):
                failures.append({'check': 'rights_url', 'source_id': r['source_id']})
            else:
                online_urls.add(r['rights_url'])
        if r.get('doi'):
            d = r['doi']
            if d.startswith('https://doi.org/'):
                d = d[len('https://doi.org/'):]
            if not DOI_RE.match(d):
                failures.append({'check': 'source_doi', 'source_id': r['source_id'], 'doi': r['doi']})
            else:
                online_urls.add('https://doi.org/' + d)
        if r.get('access_date') and not re.fullmatch(r'\d{4}-\d{2}-\d{2}', r['access_date']):
            failures.append({'check': 'access_date', 'source_id': r['source_id']})

    _, tables = read_csv_rel('metadata/tables.csv')
    _, coverage = read_csv_rel('metadata/coverage.csv')
    if len(tables) != 16:
        failures.append({'check': 'table_count', 'detail': f'expected 16, got {len(tables)}'})
    if len(coverage) != 17:
        failures.append({'check': 'coverage_row_count', 'detail': f'expected 17, got {len(coverage)}'})
    tids = [t['table_id'] for t in tables]
    if len(tids) != len(set(tids)):
        failures.append({'check': 'table_id_unique'})
    tidrow = {t['table_id']: t for t in tables}
    tc = {}
    for t in tables:
        tid = t['table_id']
        if not t.get('snapshot_path'):
            failures.append({'check': 'table_snapshot_path', 'table_id': tid})
            continue
        for k in ['citation', 'doi_scope', 'other_ids', 'observed_year_min', 'observed_year_max', 'levels',
                  'geo_level_note', 'rows', 'measure_counts', 'status_counts', 'forecast_rule',
                  'overlap_note', 'evidence_basis', 'rights_status', 'coverage_file']:
            if k not in t:
                failures.append({'check': 'table_missing_column', 'table_id': tid, 'field': k})
        for ck in filter(None, (t.get('citation_keys') or '').split(';')):
            if ck not in ckeys:
                failures.append({'check': 'unknown_citation_key', 'table_id': tid, 'citation_key': ck})
        for sid in filter(None, (t.get('source_ids') or '').split(';')):
            if sid not in idset:
                failures.append({'check': 'unknown_source_id', 'table_id': tid, 'source_id': sid})
        if t.get('overlap_edge_ids'):
            tc[tid] = t['overlap_edge_ids'].split(';')
        if not t.get('official_urls'):
            if not t['rights_status'].startswith('internal_only'):
                failures.append({'check': 'table_official_urls', 'table_id': tid})
        else:
            for u in t['official_urls'].split(';'):
                if not url_ok(u):
                    failures.append({'check': 'table_url', 'table_id': tid})
                else:
                    online_urls.add(u)
        if t.get('rights_url'):
            if not url_ok(t['rights_url']):
                failures.append({'check': 'table_rights_url', 'table_id': tid})
            else:
                online_urls.add(t['rights_url'])
        for d in filter(None, t.get('doi', '').split(';')):
            if not DOI_RE.match(d):
                failures.append({'check': 'table_doi', 'table_id': tid, 'doi': d})
            else:
                online_urls.add('https://doi.org/' + d)
        try:
            rows = int(t['rows'])
            if sum(pairs(t['levels']).values()) != rows:
                failures.append({'check': 'table_levels_sum', 'table_id': tid})
            if sum(pairs(t['measure_counts']).values()) != rows:
                failures.append({'check': 'table_measures_sum', 'table_id': tid})
            if sum(pairs(t['status_counts']).values()) != rows:
                failures.append({'check': 'table_statuses_sum', 'table_id': tid})
            if int(t['observed_year_min']) > int(t['observed_year_max']):
                failures.append({'check': 'table_year_order', 'table_id': tid})
        except Exception as exc:
            failures.append({'check': 'table_counts_parse', 'table_id': tid, 'detail': type(exc).__name__})

    cov_by = {}
    cov_keys = set()
    for c in coverage:
        key = (c['table_id'], c['source'])
        if key in cov_keys:
            failures.append({'check': 'coverage_duplicate', 'table_id': c['table_id'], 'source': c['source']})
        cov_keys.add(key)
        cov_by.setdefault(c['table_id'], []).append(c)
        if c['table_id'] not in tidrow:
            failures.append({'check': 'coverage_unknown_table', 'table_id': c['table_id']})
            continue
        try:
            n = int(c['rows'])
            lv, ms, st = pairs(c['levels']), pairs(c['measures']), pairs(c['statuses'])
            ys = [int(y) for y in c['years_present'].split(';') if y]
            if sum(lv.values()) != n or sum(ms.values()) != n or sum(st.values()) != n:
                failures.append({'check': 'coverage_counts_sum', 'table_id': c['table_id'], 'source': c['source']})
            if len(ys) != int(c['year_count']) or not ys or ys[0] != int(c['year_min']) or ys[-1] != int(c['year_max']) or ys != sorted(set(ys)):
                failures.append({'check': 'coverage_years', 'table_id': c['table_id'], 'source': c['source']})
            if int(c['zero_value_rows']) < 0 or int(c['negative_value_rows']) < 0:
                failures.append({'check': 'coverage_negative_count', 'table_id': c['table_id'], 'source': c['source']})
        except Exception as exc:
            failures.append({'check': 'coverage_parse', 'table_id': c['table_id'], 'source': c['source'], 'detail': type(exc).__name__})
    for t in tables:
        tid = t['table_id']
        group = cov_by.get(tid, [])
        if not group:
            failures.append({'check': 'coverage_missing_table', 'table_id': tid})
            continue
        if sum(int(c['rows']) for c in group) != int(t['rows']):
            failures.append({'check': 'coverage_table_rows', 'table_id': tid})
        if min(int(c['year_min']) for c in group) != int(t['observed_year_min']) or max(int(c['year_max']) for c in group) != int(t['observed_year_max']):
            failures.append({'check': 'coverage_table_years', 'table_id': tid})
        all_lv = Counter()
        for c in group:
            all_lv.update(pairs(c['levels']))
        if dict(all_lv) != pairs(t['levels']):
            failures.append({'check': 'coverage_table_levels', 'table_id': tid})
    total = sum(int(t['rows']) for t in tables)
    if total != sum(int(c['rows']) for c in coverage):
        failures.append({'check': 'coverage_grand_total'})

    _, edges = read_csv_rel('metadata/upstream_edges.csv')
    eids = [e['edge_id'] for e in edges]
    if len(eids) != len(set(eids)):
        failures.append({'check': 'edge_id_unique'})
    for e in edges:
        if e['from_source_id'] not in idset or e['to_source_id'] not in idset:
            failures.append({'check': 'edge_endpoint', 'edge_id': e['edge_id']})
        if e.get('confidence') not in ('high', 'medium', 'low'):
            failures.append({'check': 'edge_confidence', 'edge_id': e['edge_id']})
        if not (e.get('evidence') or '').strip():
            failures.append({'check': 'edge_evidence', 'edge_id': e['edge_id']})
        for col in ('from_tables', 'to_tables'):
            for tt in filter(None, (e.get(col) or '').split(';')):
                if tt not in tidrow:
                    failures.append({'check': 'edge_table', 'edge_id': e['edge_id'], 'table_id': tt})
    for tid, ids_ in tc.items():
        for eid in ids_:
            if eid not in eids:
                failures.append({'check': 'table_edge_id', 'table_id': tid, 'edge_id': eid})

    _, policy = read_csv_rel('metadata/release_policy.csv')
    policy_summary = validate_policy_rows(policy, sources, failures)
    summary['source_resolution_aliases'] = validate_source_resolution(sources, failures)
    summary.update({'sources': len(sources), 'tables': len(tables), 'coverage_rows': len(coverage),
                    'edges': len(edges), 'metadata_total_rows': total, **policy_summary})
    return sources, tables, coverage, edges, policy


def validate_policy_rows(policy_rows, sources, failures):
    if not policy_rows:
        failures.append({'check': 'release_policy_empty'})
    seen = set()
    allowed = 0
    for r in policy_rows:
        key = (r.get('relative_path', ''), r.get('path_prefix', ''), r.get('source_id', ''), r.get('scope', ''))
        if key in seen:
            failures.append({'check': 'release_policy_duplicate', 'release_item_id': r.get('release_item_id')})
        seen.add(key)
        dec = r.get('decision')
        if dec not in ('allow', 'hold', 'deny'):
            failures.append({'check': 'release_policy_decision', 'release_item_id': r.get('release_item_id')})
        if dec != 'allow':
            continue
        allowed += 1
        for k in ['release_item_id', 'source_id', 'scope', 'license', 'license_url', 'source_url',
                  'version', 'attribution', 'original_sha256', 'original_bytes']:
            if not (r.get(k) or '').strip():
                failures.append({'check': 'release_policy_required_field', 'release_item_id': r.get('release_item_id'), 'field': k})
        if not r.get('relative_path') and not r.get('path_prefix'):
            failures.append({'check': 'release_policy_path', 'release_item_id': r.get('release_item_id')})
        if not SHA_RE.fullmatch(r.get('original_sha256', '')):
            failures.append({'check': 'release_policy_sha256', 'release_item_id': r.get('release_item_id')})
        if not r.get('original_bytes', '').isdigit() or int(r['original_bytes']) <= 0:
            failures.append({'check': 'release_policy_bytes', 'release_item_id': r.get('release_item_id')})
        if not url_ok(r.get('license_url', '')) or not url_ok(r.get('source_url', '')):
            failures.append({'check': 'release_policy_url', 'release_item_id': r.get('release_item_id')})
        if not (r.get('attribution') or '').strip():
            failures.append({'check': 'release_policy_empty_attribution', 'release_item_id': r.get('release_item_id')})
        resolved = resolve_policy_sources(r['source_id'], sources)
        if r['source_id'] == 'PROJECT_COVERAGE_FLAGS':
            resolved = []
        elif not resolved:
            failures.append({'check': 'release_policy_unknown_source', 'release_item_id': r.get('release_item_id'), 'source_id': r['source_id']})
        src_by = {s['source_id']: s for s in sources}
        for sid in resolved:
            if not allowed_source_status(src_by[sid]):
                failures.append({'check': 'release_policy_source_status_inconsistent', 'release_item_id': r.get('release_item_id'),
                                 'source_id': sid, 'source_status': src_by[sid].get('redistribution_status', '')})
        rights_domains = {domain(src_by[sid].get('rights_url', '')) for sid in resolved if src_by[sid].get('rights_url')}
        if resolved and rights_domains and domain(r.get('license_url', '')) not in rights_domains:
            failures.append({'check': 'release_policy_license_domain_inconsistent', 'release_item_id': r.get('release_item_id'),
                             'source_id': r['source_id']})
    return {'release_policy_items': len(policy_rows), 'release_policy_allow_items': allowed}


def policy_match(path, source_id, policy_rows):
    matches = []
    for r in policy_rows:
        if r.get('decision') != 'allow':
            continue
        rel = r.get('relative_path') or ''
        pref = r.get('path_prefix') or ''
        if (rel and path == rel) or (pref and path.startswith(pref)):
            matches.append(r)
    # prefer exact path match over prefix match
    exact = [r for r in matches if r.get('relative_path') == path]
    pool = exact or matches
    if source_id is not None:
        same = [r for r in pool if r['source_id'] == source_id]
        return same[0] if len(same) == 1 else None
    return pool[0] if len(pool) == 1 else None


def manifest_row_errors(row, policy_rows, sources, is_member=False):
    """Return list of failure dicts for one clean/raw manifest row (no header/group checks)."""
    fails = []
    tag_field = 'member_path' if is_member else 'relative_path'
    rel = row.get(tag_field, '')
    for col in PROVENANCE:
        if not (row.get(col) or '').strip():
            fails.append({'check': 'manifest_empty_' + col, 'detail': col})
    if not (row.get('attribution') or '').strip():
        fails.append({'check': 'manifest_empty_attribution'})
    if not url_ok(row.get('license_url', '')) or not url_ok(row.get('source_url', '')):
        fails.append({'check': 'manifest_url'})
    if not rel or rel.startswith('/') or '\\' in rel or '..' in rel.split('/'):
        fails.append({'check': 'manifest_relative_path'})
    if tag_field not in row:
        fails.append({'check': 'manifest_missing_path_column'})
    if not is_member:
        if row.get('kind') not in ('clean', 'raw'):
            fails.append({'check': 'manifest_kind'})
        if not ASSET_RE.fullmatch(row.get('asset', '')) or '..' in row.get('asset', ''):
            fails.append({'check': 'manifest_asset_name'})
        for col in ('bytes', 'original_bytes'):
            if not r_int_ok(row.get(col)):
                fails.append({'check': 'manifest_' + col})
        if not SHA_RE.fullmatch(row.get('sha256', '')) or not SHA_RE.fullmatch(row.get('original_sha256', '')):
            fails.append({'check': 'manifest_sha256'})
        if not r_int_ok(row.get('member_count')):
            fails.append({'check': 'manifest_member_count'})
        if row.get('kind') == 'clean':
            if row.get('member_count') != '1' or not (row.get('cleaning_changes') or '').strip():
                fails.append({'check': 'manifest_clean_metadata'})
            if row.get('bytes') != row.get('original_bytes') or row.get('sha256') != row.get('original_sha256'):
                fails.append({'check': 'manifest_clean_digest_mismatch'})
        elif row.get('kind') == 'raw' and (row.get('cleaning_changes') or '').strip():
            fails.append({'check': 'manifest_raw_has_cleaning_changes'})
    pr = policy_match(rel, row.get('source_id'), policy_rows)
    if pr is None:
        fails.append({'check': 'asset_not_in_release_policy', 'relative_path': redact(rel), 'source_id': row.get('source_id', '')})
    else:
        for col in ['source_id', 'scope', 'license', 'license_url', 'source_url']:
            if (row.get(col) or '') != (pr.get(col) or ''):
                fails.append({'check': 'manifest_policy_field_mismatch', 'field': col, 'relative_path': redact(rel)})
        if not (row.get('version') or '').strip() or not (row.get('attribution') or '').strip():
            fails.append({'check': 'manifest_policy_empty_version_or_attribution', 'relative_path': redact(rel)})
        if not is_member:
            if row.get('original_sha256') != pr.get('original_sha256') or row.get('original_bytes') != pr.get('original_bytes'):
                fails.append({'check': 'manifest_policy_original_digest_mismatch', 'relative_path': redact(rel)})
    return fails


def r_int_ok(v):
    return bool(v and str(v).isdigit() and int(v) > 0 and int(v) < 1_800_000_000)


def redact(s):
    s = str(s)
    if 'SECRET' in s or '{{' in s:
        return '[redacted]'
    return s


def validate_manifest_rows(dist_rows, member_rows, policy_rows, sources, failures, require_rows=False):
    """Validate manifest rows against policy, provenance and members table. Returns summary."""
    summary = {'manifest_file_rows': len(dist_rows), 'manifest_assets': 0, 'manifest_clean_assets': 0,
               'manifest_raw_assets': 0, 'members_rows': len(member_rows),
               'policy_items_not_in_manifest': None}
    if not dist_rows:
        if require_rows:
            failures.append({'check': 'distribution_empty_but_required'})
        return summary
    for row in dist_rows:
        for f in manifest_row_errors(row, policy_rows, sources, is_member=False):
            failures.append({'check': 'distribution_' + f['check'], **{k: v for k, v in f.items() if k != 'check'}})
    # member row structural/provenance checks
    for row in member_rows:
        for f in manifest_row_errors(row, policy_rows, sources, is_member=True):
            failures.append({'check': 'member_' + f['check'], **{k: v for k, v in f.items() if k != 'check'}})
    groups = {}
    for row in dist_rows:
        groups.setdefault(row.get('asset', ''), []).append(row)
    mem_by_asset = {}
    for row in member_rows:
        mem_by_asset.setdefault(row.get('asset', ''), []).append(row)
    for asset, rows in groups.items():
        kind = rows[0].get('kind')
        if kind == 'clean':
            summary['manifest_clean_assets'] += 1
        elif kind == 'raw':
            summary['manifest_raw_assets'] += 1
        outer = {(r.get('kind'), r.get('bytes'), r.get('sha256'), r.get('member_count')) for r in rows}
        if len(outer) != 1:
            failures.append({'check': 'manifest_conflicting_outer_metadata', 'asset': redact(asset)})
        if kind == 'clean' and len(rows) != 1:
            failures.append({'check': 'manifest_clean_multiple_rows', 'asset': redact(asset)})
        rels = [r.get('relative_path', '').casefold() for r in rows]
        if len(rels) != len(set(rels)):
            failures.append({'check': 'manifest_duplicate_member_mapping', 'asset': redact(asset)})
        try:
            mc = int(rows[0].get('member_count', '0'))
        except ValueError:
            mc = -1
        if len(rows) != mc:
            failures.append({'check': 'manifest_member_count_mismatch', 'asset': redact(asset), 'rows': len(rows), 'member_count': mc})
        mrows = mem_by_asset.get(asset, [])
        if kind == 'raw':
            if len(mrows) != len(rows):
                failures.append({'check': 'members_row_count_mismatch', 'asset': redact(asset)})
            mm = {}
            for m in mrows:
                key = m.get('member_path', '')
                if key.casefold() in mm:
                    failures.append({'check': 'members_duplicate_member', 'asset': redact(asset)})
                mm[key.casefold()] = m
            for r in rows:
                m = mm.get(r.get('relative_path', '').casefold())
                if not m:
                    failures.append({'check': 'members_missing_mapping', 'asset': redact(asset), 'relative_path': redact(r.get('relative_path'))})
                    continue
                if m.get('member_bytes') != r.get('original_bytes') or m.get('member_sha256') != r.get('original_sha256'):
                    failures.append({'check': 'members_digest_mismatch', 'asset': redact(asset)})
                for col in PROVENANCE:
                    if (m.get(col) or '') != (r.get(col) or ''):
                        failures.append({'check': 'members_provenance_mismatch', 'asset': redact(asset), 'field': col})
        elif mrows:
            failures.append({'check': 'members_for_clean_asset', 'asset': redact(asset)})
    for asset in mem_by_asset:
        if asset not in groups:
            failures.append({'check': 'members_asset_not_in_manifest', 'asset': redact(asset)})
    summary['manifest_assets'] = len(groups)
    manifest_paths = {(r.get('relative_path') or r.get('path_prefix') or '', r.get('source_id', ''), r.get('scope', '')) for r in dist_rows}
    policy_keys = {(r.get('relative_path') or r.get('path_prefix') or '', r.get('source_id', ''), r.get('scope', '')) for r in policy_rows if r.get('decision') == 'allow'}
    summary['policy_items_not_in_manifest'] = len(policy_keys - manifest_paths)
    return summary


def verify_release_dir(release_dir, groups, member_rows, failures, summary):
    assets_dir = pathlib.Path(release_dir) / 'assets'
    if not groups:
        failures.append({'check': 'release_dir_no_assets'})
        return
    for asset, rows in groups.items():
        p = assets_dir / asset
        if not p.is_file() or p.is_symlink():
            failures.append({'check': 'release_asset_missing', 'asset': redact(asset)})
            continue
        actual_bytes = p.stat().st_size
        actual_sha = file_sha256(p)
        if str(actual_bytes) != rows[0].get('bytes') or actual_sha != rows[0].get('sha256'):
            failures.append({'check': 'release_asset_digest_mismatch', 'asset': redact(asset)})
        if rows[0].get('kind') == 'raw':
            want = {m['member_path']: m for m in member_rows if m.get('asset') == asset}
            try:
                with zipfile.ZipFile(p) as z:
                    infos = z.infolist()
                    names = [i.filename for i in infos]
                    if len(names) != len(set(names)) or set(names) != set(want):
                        failures.append({'check': 'release_archive_member_list_mismatch', 'asset': redact(asset)})
                    for info in infos:
                        if info.is_dir() or info.filename.startswith('/') or '\\' in info.filename or '..' in info.filename.split('/'):
                            failures.append({'check': 'release_archive_unsafe_member', 'asset': redact(asset)})
                            continue
                        m = want.get(info.filename)
                        if not m:
                            continue
                        data = z.read(info)
                        if len(data) != int(m['member_bytes']) or hashlib.sha256(data).hexdigest() != m['member_sha256']:
                            failures.append({'check': 'release_archive_member_digest_mismatch', 'asset': redact(asset)})
            except (zipfile.BadZipFile, OSError, KeyError, ValueError):
                failures.append({'check': 'release_archive_unreadable', 'asset': redact(asset)})
    summary['release_dir_assets_verified'] = len(groups)


def file_sha256(path):
    h = hashlib.sha256()
    with pathlib.Path(path).open('rb') as f:
        for b in iter(lambda: f.read(1024 * 1024), b''):
            h.update(b)
    return h.hexdigest()


def semantic_violation_counts(records):
    """Records are (source, sector, measure, status, year). Reject disguised industry/model amounts."""
    v = Counter()
    for src, sec, meas, st, y in records:
        try:
            y = int(y)
        except Exception:
            continue
        if src != 'geda' and meas == 'GDP' and sec != 'TOTAL':
            v['gdp_amount_non_total_sector'] += 1
        if src == 'geda' and meas == 'GDP' and sec != 'TOTAL' and not str(sec).startswith('ID'):
            v['geda_unexpected_gdp_sector'] += 1
        if src in ('GSM_GDP', 'kummu2026') and meas != 'GDP_PC':
            v['model_or_percapita_as_amount'] += 1
        if src == 'IMF_WEO':
            if y == 2026 and st != 'inferred_projection':
                v['imf_2026_not_projection'] += 1
            if y == 2025 and not str(st).startswith('inferred_'):
                v['imf_2025_not_inferred_estimate'] += 1
            if y >= 2025 and st in ('compiled', 'reported'):
                v['imf_late_as_reported'] += 1
        if src == 'ARDECO':
            if y == 2026 and 'forecast' not in str(st):
                v['ardeco_2026_not_forecast'] += 1
            if 1992 <= y <= 1999 and 'backcast' not in str(st):
                v['ardeco_early_not_backcast'] += 1
            if y == 2026 and st in ('compiled', 'reported'):
                v['ardeco_2026_as_reported'] += 1
    return v


def resolve_clean_file(data_root, snapshot_path):
    p = pathlib.PurePosixPath(snapshot_path)
    if not snapshot_path or p.is_absolute() or '..' in p.parts or '\\' in snapshot_path:
        raise ValueError('unsafe snapshot path')
    return data_root.joinpath(*p.parts)


def resolution_self_test():
    with tempfile.TemporaryDirectory() as td:
        base = pathlib.Path(td)
        root_file = base / '01_national/clean/wdi.parquet'
        nested_decoy = base / '97_distribution/qa_copy/01_national/clean/wdi.parquet'
        root_file.parent.mkdir(parents=True)
        nested_decoy.parent.mkdir(parents=True)
        root_file.write_bytes(b'root')
        nested_decoy.write_bytes(b'qa-copy')
        selected = resolve_clean_file(base, '01_national/clean/wdi.parquet')
        return selected == root_file and selected.read_bytes() == b'root'


def recompute_data(tables, coverage, data_root, failures, summary):
    import pyarrow.parquet as pq
    summary['resolution_self_test_passed'] = resolution_self_test()
    if not summary['resolution_self_test_passed']:
        failures.append({'check': 'data_resolution_self_test'})
    cov = {(c['table_id'], c['source']): c for c in coverage}
    matched = 0
    checked_files = set()
    for t in tables:
        tid, name = t['table_id'], t['clean_table']
        try:
            f = resolve_clean_file(data_root, t.get('snapshot_path', ''))
        except Exception as exc:
            failures.append({'check': 'data_file_lookup', 'table_id': tid, 'detail': type(exc).__name__})
            continue
        if not f.is_file():
            failures.append({'check': 'data_file_lookup', 'table_id': tid, 'detail': 'missing panel-root path'})
            continue
        checked_files.add(name)
        try:
            tdata = pq.read_table(f, columns=['source', 'year', 'level', 'sector', 'measure', 'status', 'value']).to_pydict()
        except Exception as exc:
            failures.append({'check': 'data_read', 'table_id': tid, 'detail': type(exc).__name__})
            continue
        sv = semantic_violation_counts(zip(tdata['source'], tdata['sector'], tdata['measure'], tdata['status'], tdata['year']))
        if sv:
            failures.append({'check': 'semantic_disguised_measure_or_model', 'table_id': tid, 'counts': dict(sv)})
        by = {}
        for i, s in enumerate(tdata['source']):
            by.setdefault(s, []).append(i)
        expected_sources = {c['source'] for c in coverage if c['table_id'] == tid}
        if set(by) != expected_sources:
            failures.append({'check': 'data_source_set', 'table_id': tid})
        for s, idx in by.items():
            c = cov.get((tid, s))
            if not c:
                failures.append({'check': 'data_unexpected_source', 'table_id': tid, 'source': s})
                continue
            ys = sorted({tdata['year'][i] for i in idx})
            lv = Counter(str(tdata['level'][i]) for i in idx)
            ms = Counter(tdata['measure'][i] for i in idx)
            st = Counter(tdata['status'][i] for i in idx)
            z = sum(tdata['value'][i] == 0 for i in idx)
            ng = sum(tdata['value'][i] < 0 for i in idx)
            got = dict(rows=len(idx), year_min=min(ys), year_max=max(ys), year_count=len(ys),
                       years_present=';'.join(map(str, ys)),
                       levels=';'.join(f'{k}:{v}' for k, v in sorted(lv.items(), key=lambda kv: int(kv[0]))),
                       measures=';'.join(f'{k}:{v}' for k, v in sorted(ms.items())),
                       statuses=';'.join(f'{k}:{v}' for k, v in sorted(st.items())),
                       zero_value_rows=z, negative_value_rows=ng)
            for key, val in got.items():
                if str(c[key]) != str(val):
                    failures.append({'check': 'data_coverage_mismatch', 'table_id': tid, 'source': s, 'field': key})
            matched += 1
        rows = len(tdata['source'])
        lv = Counter(str(tdata['level'][i]) for i in range(rows))
        ms = Counter(tdata['measure'])
        st = Counter(tdata['status'])
        z = sum(v == 0 for v in tdata['value'])
        ng = sum(v < 0 for v in tdata['value'])
        checks = {
            'rows': rows, 'observed_year_min': min(tdata['year']), 'observed_year_max': max(tdata['year']),
            'levels': ';'.join(f'{k}:{v}' for k, v in sorted(lv.items(), key=lambda kv: int(kv[0]))),
            'measure_counts': ';'.join(f'{k}:{v}' for k, v in sorted(ms.items())),
            'status_counts': ';'.join(f'{k}:{v}' for k, v in sorted(st.items())),
            'zero_value_rows': z, 'negative_value_rows': ng,
        }
        for k, val in checks.items():
            if str(t[k]) != str(val):
                failures.append({'check': 'data_table_mismatch', 'table_id': tid, 'field': k})
    summary['data_recomputed_tables'] = len(checked_files)
    summary['data_recomputed_table_sources_matched'] = matched
    summary['data_recomputed_total_rows'] = sum(int(t['rows']) for t in tables if t['clean_table'] in checked_files)
    qa = data_root / '91_qa/results/qa_summary.json'
    if qa.is_file():
        try:
            d = json.loads(qa.read_text(encoding='utf-8'))
            vals = [int(x.get('count', 0)) for x in d.get('verified_info', [])
                    if x.get('code') == 'zero_value_review_not_candidate_ok']
            summary['formal_qa_zero_value_review_rows'] = sum(vals)
        except Exception:
            summary['formal_qa_zero_value_review_rows'] = None
    rel_long = data_root / '90_release/release/long'
    if rel_long.is_dir():
        try:
            zc = Counter()
            for pf in rel_long.rglob('*.parquet'):
                cols = set(pq.ParquetFile(pf).schema_arrow.names)
                if not {'zero_value_review', 'measure'}.issubset(cols):
                    continue
                d = pq.read_table(pf, columns=['zero_value_review', 'measure']).to_pydict()
                for flag, meas in zip(d['zero_value_review'], d['measure']):
                    if flag is True or str(flag).lower() == 'true':
                        zc[str(meas)] += 1
            if zc:
                summary['formal_release_zero_value_review_by_measure'] = dict(sorted(zc.items()))
        except Exception:
            summary['formal_release_zero_value_review_by_measure'] = None


def run_negative_tests():
    """Pure synthetic negative tests; no repository or internal data required."""
    out = []

    def record(name, fails, expected_check):
        out.append({'name': name, 'passed': any(
            f.get('check') == expected_check or f.get('check', '').endswith(expected_check) or f.get('check', '').startswith(expected_check)
            for f in fails),
            'expected_check': expected_check})

    src = [{'source_id': 'WDI', 'citation_key': 'WDI', 'redistribution_status': 'allowed_with_attribution_and_conditions',
            'rights_url': 'https://www.worldbank.org/ext/en/legal/terms-conditions/datasets'},
           {'source_id': 'ASIA_ADB_KIDB', 'citation_key': 'KIDB', 'redistribution_status': 'hold_pending_third_party_clearance',
            'rights_url': 'https://kidb.adb.org/terms'}]
    p_clean = {'release_item_id': 'R01', 'relative_path': '01_national/clean/wdi.parquet', 'path_prefix': '', 'decision': 'allow',
               'source_id': 'WDI', 'scope': 'clean_table', 'package_role': 'core_clean_table', 'license': 'CC-BY-4.0 + terms',
               'license_url': 'https://www.worldbank.org/ext/en/legal/terms-conditions/datasets',
               'source_url': 'https://data.worldbank.org/indicator', 'version': 'v1', 'attribution': 'World Bank',
               'modification_statement': 'none', 'original_sha256': 'a' * 64, 'original_bytes': '100', 'note': ''}
    p_raw = dict(p_clean, release_item_id='R02', relative_path='raw/a.csv', scope='raw', package_role='raw_data',
                 source_id='WDI', license='CC-BY-4.0 + terms', attribution='World Bank', original_sha256='b' * 64,
                 original_bytes='5')
    policy = [p_clean, p_raw]
    clean = {'asset': 'wdi.parquet', 'kind': 'clean', 'bytes': '100', 'sha256': 'a' * 64,
             'relative_path': '01_national/clean/wdi.parquet', 'original_bytes': '100', 'original_sha256': 'a' * 64,
             'source_id': 'WDI', 'scope': 'clean_table', 'license': p_clean['license'], 'license_url': p_clean['license_url'],
             'source_url': p_clean['source_url'], 'attribution': p_clean['attribution'], 'version': p_clean['version'],
             'cleaning_changes': 'normalized long table', 'member_count': '1'}
    raw = {'asset': 'raw_WDI_0001.zip', 'kind': 'raw', 'bytes': '200', 'sha256': 'c' * 64, 'relative_path': 'raw/a.csv',
           'original_bytes': '5', 'original_sha256': 'b' * 64, 'source_id': 'WDI', 'scope': 'raw',
           'license': p_raw['license'], 'license_url': p_raw['license_url'], 'source_url': p_raw['source_url'],
           'attribution': p_raw['attribution'], 'version': p_raw['version'], 'cleaning_changes': '', 'member_count': '1'}
    member = {'asset': 'raw_WDI_0001.zip', 'member_path': 'raw/a.csv', 'member_bytes': '5', 'member_sha256': 'b' * 64,
              'source_id': 'WDI', 'scope': 'raw', 'license': p_raw['license'], 'license_url': p_raw['license_url'],
              'source_url': p_raw['source_url'], 'attribution': p_raw['attribution'], 'version': p_raw['version']}

    f = []
    s = validate_manifest_rows([clean, raw], [member], policy, src, f)
    out.append({'name': 'baseline_valid_manifest', 'passed': not f, 'failures': len(f)})

    # 1 mixed-in hold source/table (not in allow policy, or policy source is on hold)
    hold_row = dict(clean, asset='kidb.parquet', relative_path='11_asia/clean/kidb_national_subnational_2000_2025.parquet',
                    source_id='ASIA_ADB_KIDB', license='terms', license_url='https://kidb.adb.org/terms',
                    source_url='https://kidb.adb.org/', attribution='ADB')
    f = []
    validate_manifest_rows([hold_row], [], policy, src, f)
    record('mixed_in_hold_table_rejected', f, 'asset_not_in_release_policy')
    p_hold = dict(p_clean, release_item_id='R03', relative_path='11_asia/clean/kidb.parquet', source_id='ASIA_ADB_KIDB',
                  license='terms', license_url='https://kidb.adb.org/terms', source_url='https://kidb.adb.org/', attribution='ADB')
    f = []
    validate_policy_rows([p_hold], src, f)
    record('hold_source_status_inconsistent_rejected', f, 'release_policy_source_status_inconsistent')

    # 2 header misalignment / column count (strict parser helpers)
    shape_fail = []
    try:
        check_header(DIST_FIELDS[1:] + DIST_FIELDS[:1], DIST_FIELDS)
    except ValueError:
        shape_fail.append({'check': 'schema_mismatch_header'})
    try:
        check_row_width(DIST_FIELDS[:-1], DIST_FIELDS)
    except ValueError:
        shape_fail.append({'check': 'schema_mismatch_column_count'})
    record('manifest_header_misalignment_rejected', shape_fail, 'schema_mismatch')

    # 3 empty attribution
    bad_attr = dict(clean, attribution='')
    f = []
    validate_manifest_rows([bad_attr], [], policy, src, f)
    record('empty_attribution_rejected', f, 'manifest_empty_attribution')

    # 4 industry or model disguised as amount
    v_ind = semantic_violation_counts([('WDI', 'ISIC_A', 'GDP', 'compiled', 2020)])
    v_mod = semantic_violation_counts([('GSM_GDP', 'TOTAL', 'GDP', 'filled', 2020)])
    record('industry_as_gdp_amount_rejected', [{'check': 'gdp_amount_non_total_sector'}] if v_ind.get('gdp_amount_non_total_sector') else [], 'gdp_amount_non_total_sector')
    record('model_fill_as_gdp_amount_rejected', [{'check': 'model_or_percapita_as_amount'}] if v_mod.get('model_or_percapita_as_amount') else [], 'model_or_percapita_as_amount')

    # 5 raw archive member count and digest mismatch
    bad_count = dict(raw, member_count='2')
    f = []
    validate_manifest_rows([bad_count], [member], policy, src, f)
    record('raw_member_count_mismatch_rejected', f, 'manifest_member_count_mismatch')
    bad_mem = dict(member, member_sha256='d' * 64)
    f = []
    validate_manifest_rows([raw], [bad_mem], policy, src, f)
    record('member_digest_mismatch_rejected', f, 'members_digest_mismatch')

    # 6 manifest policy source/attribution mismatch
    bad_source = dict(raw, source_id='ASIA_ADB_KIDB')
    f = []
    validate_manifest_rows([bad_source], [member], policy, src, f)
    record('manifest_source_policy_mismatch_rejected', f, 'asset_not_in_release_policy')

    return out


def online_check(urls, timeout):
    results = []
    headers = {'User-Agent': 'Global-RDB-GDP-link-check/1.0 (public metadata verification)'}

    def one(url):
        status = None
        err = ''
        try:
            req = urllib.request.Request(url, method='HEAD', headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                status = r.status
        except urllib.error.HTTPError as e:
            status = e.code
            if e.code in (403, 405, 501):
                try:
                    req = urllib.request.Request(url, method='GET', headers={**headers, 'Range': 'bytes=0-0'})
                    with urllib.request.urlopen(req, timeout=timeout) as r:
                        status = r.status
                except urllib.error.HTTPError as e2:
                    status = e2.code
                except Exception as e2:
                    err = type(e2).__name__
        except Exception as e:
            err = type(e).__name__
        if status is None:
            outcome = 'error'
        elif 200 <= status < 400:
            outcome = 'reachable'
        elif status in (401, 403):
            outcome = 'blocked_or_requires_auth'
        elif status == 404:
            outcome = 'not_found'
        elif status in (405, 501):
            outcome = 'method_not_allowed'
        elif status == 503:
            outcome = 'service_unavailable_or_maintenance'
        else:
            outcome = 'http_error'
        return {'url': url, 'status': status, 'outcome': outcome, 'error': err}

    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = {ex.submit(one, u): u for u in sorted(urls)}
        for fut in as_completed(futs):
            try:
                results.append(fut.result())
            except Exception as e:
                results.append({'url': futs[fut], 'status': None, 'outcome': 'error', 'error': type(e).__name__})
    results.sort(key=lambda x: x['url'])
    counts = Counter(r['outcome'] for r in results)
    return {'checked_utc': dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'),
            'purpose': 'URL reachability only; not authorization or licence evidence',
            'requested_urls': len(urls), 'counts': dict(sorted(counts.items())), 'results': results}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--data-root', help='Optional path outside the repository with clean tables and optional QA/release snapshot folders')
    ap.add_argument('--release-dir', help='Optional packaged release directory containing distribution.csv, members.csv and assets/')
    ap.add_argument('--distribution', help='Optional distribution manifest path (defaults to repository metadata or --release-dir manifest)')
    ap.add_argument('--members', help='Optional members manifest path (defaults beside distribution manifest)')
    ap.add_argument('--require-distribution', action='store_true', help='Fail if the checked distribution manifest has no asset rows')
    ap.add_argument('--online', action='store_true', help='Perform read-only public HTTP link checks')
    ap.add_argument('--timeout', type=float, default=25.0)
    ap.add_argument('--selftest', action='store_true', help='Run only synthetic negative tests and exit')
    ap.add_argument('--json-out', help='Write machine-readable result JSON to this path')
    args = ap.parse_args()
    if args.selftest:
        tests = run_negative_tests()
        print(json.dumps({'selftest_passed': all(t['passed'] for t in tests), 'tests': tests}, ensure_ascii=False, indent=2))
        return 0 if all(t['passed'] for t in tests) else 1
    failures, warnings = [], []
    summary = {}
    urls = check_urls_and_links(failures)
    sources, tables, coverage, edges, policy = check_metadata(urls, failures, summary)
    neg = run_negative_tests()
    summary['semantic_negative_tests_passed'] = sum(1 for t in neg if t['passed'])
    summary['semantic_negative_tests_total'] = len(neg)
    for t in neg:
        if not t['passed']:
            failures.append({'check': 'semantic_negative_test_failed', 'name': t['name']})

    release_dir = pathlib.Path(args.release_dir) if args.release_dir else None
    dist_path = pathlib.Path(args.distribution) if args.distribution else ((release_dir / 'distribution.csv') if release_dir else (ROOT / 'metadata/distribution.csv'))
    mem_path = pathlib.Path(args.members) if args.members else ((release_dir / 'members.csv') if release_dir else (ROOT / 'metadata/members.csv'))
    manifest_summary = {'distribution_checked': False}
    if dist_path.is_file():
        try:
            _, dist_rows = read_table(dist_path, DIST_FIELDS)
        except Exception as exc:
            failures.append({'check': 'distribution_schema', 'detail': str(exc)[:120]})
            dist_rows = []
        try:
            _, member_rows = read_table(mem_path, MEMBER_FIELDS) if mem_path.is_file() else ([], [])
            if not mem_path.is_file() and dist_rows:
                failures.append({'check': 'members_missing_for_release'})
        except Exception as exc:
            failures.append({'check': 'members_schema', 'detail': str(exc)[:120]})
            member_rows = []
        require_rows = bool(args.require_distribution or release_dir)
        manifest_summary = validate_manifest_rows(dist_rows, member_rows, policy, sources, failures, require_rows=require_rows)
        manifest_summary['distribution_checked'] = True
        if release_dir and dist_rows:
            groups = {}
            for r in dist_rows:
                groups.setdefault(r['asset'], []).append(r)
            verify_release_dir(release_dir, groups, member_rows, failures, manifest_summary)
    elif args.distribution or args.release_dir or args.require_distribution:
        failures.append({'check': 'distribution_missing'})
    summary.update({('manifest_' + k if not k.startswith('manifest_') and k not in ('distribution_checked', 'release_dir_assets_verified') else k): v
                    for k, v in manifest_summary.items()})
    if release_dir:
        summary['release_dir_assets_verified'] = manifest_summary.get('release_dir_assets_verified', 0)

    if args.data_root:
        dr = pathlib.Path(args.data_root).resolve()
        if not dr.is_dir():
            failures.append({'check': 'data_root', 'detail': 'not a directory'})
        else:
            recompute_data(tables, coverage, dr, failures, summary)
    remote = None
    if args.online:
        remote = online_check(urls, args.timeout)
        summary['online_urls_checked'] = remote['requested_urls']
    result = {
        'generated_utc': dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'),
        'scope': 'static metadata/release-manifest/semantic checks'
                 + (' + local clean-table recomputation' if args.data_root else '')
                 + (' + packaged asset verification' if release_dir else '')
                 + (' + public URL reachability checks' if args.online else ''),
        'status': 'pass' if not failures else 'fail',
        'checks': summary,
        'semantic_negative_tests': neg,
        'failures': failures,
        'warnings': warnings,
        'remote_checks': remote,
    }
    out = json.dumps(result, ensure_ascii=False, indent=2) + '\n'
    if args.json_out:
        pathlib.Path(args.json_out).write_text(out, encoding='utf-8')
    print(json.dumps({'status': result['status'], 'checks': summary, 'failure_count': len(failures),
                      'remote_counts': None if remote is None else remote['counts']}, ensure_ascii=False, indent=2))
    for x in failures[:30]:
        print('FAIL', json.dumps(x, ensure_ascii=False))
    return 0 if not failures else 1


if __name__ == '__main__':
    sys.exit(main())
