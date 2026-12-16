#!/usr/bin/env python3
"""Download public release assets or verify local/gh-downloaded assets offline.

The repository is public; no authentication is required. --verify-only never imports
or calls a network client. It performs no git/gh calls.
"""
import argparse
import csv
import hashlib
import os
import re
import stat
import tempfile
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

MAX_SIZE = 1_800_000_000
DIST_FIELDS = ['asset', 'kind', 'bytes', 'sha256', 'relative_path', 'original_bytes',
               'original_sha256', 'source_id', 'scope', 'license', 'license_url',
               'source_url', 'attribution', 'version', 'cleaning_changes', 'member_count']
MEMBER_FIELDS = ['asset', 'member_path', 'member_bytes', 'member_sha256', 'source_id',
                 'scope', 'license', 'license_url', 'source_url', 'attribution', 'version']
PROVENANCE_FIELDS = ['source_id', 'scope', 'license', 'license_url', 'source_url', 'attribution', 'version']
NAME = re.compile(r'^[A-Za-z0-9_][A-Za-z0-9_.-]{0,150}$')
SAFE_PATH = re.compile(r'^[A-Za-z0-9_./-]+$')
RESERVED = {'con', 'prn', 'aux', 'nul', *{'com' + str(i) for i in range(1, 10)}, *{'lpt' + str(i) for i in range(1, 10)}}


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def safe_asset_name(name):
    return bool(NAME.fullmatch(name) and '..' not in name and name.casefold() not in RESERVED)


def safe_member_path(value):
    if not value or len(value) > 240 or not SAFE_PATH.fullmatch(value) or '..' in value:
        return False
    p = PurePosixPath(value)
    if p.is_absolute() or '\\' in value:
        return False
    parts = value.split('/')
    return all(part not in ('', '.', '..') and not part.endswith('.') and part.casefold() not in RESERVED for part in parts)


def read_csv(path, fields):
    try:
        with path.open(encoding='utf-8-sig', newline='') as f:
            reader = csv.DictReader(f)
            headers = reader.fieldnames or []
            if len(headers) != len(set(headers)) or set(headers) != set(fields):
                raise ValueError('invalid columns in ' + path.name)
            rows = []
            for row in reader:
                if None in row:
                    raise ValueError('extra fields in ' + path.name)
                rows.append(row)
        return rows
    except (OSError, UnicodeError, csv.Error) as e:
        raise ValueError('unreadable CSV: ' + path.name + ' (' + type(e).__name__ + ')')


def valid_https_url(value):
    try:
        parsed = urllib.parse.urlsplit(value)
    except ValueError:
        return False
    return (parsed.scheme == 'https' and bool(parsed.hostname) and parsed.username is None
            and parsed.password is None and parsed.netloc != '' and not any(c.isspace() for c in value))


def manifest(path):
    """Return one audited asset record per attachment, with per-member manifest rows attached."""
    rows = read_csv(path, DIST_FIELDS)
    assets = {}
    for row in rows:
        name = row['asset']
        if not safe_asset_name(name):
            raise ValueError('invalid asset name')
        kind = row['kind']
        if kind not in ('clean', 'raw'):
            raise ValueError('invalid asset kind')
        if not row['bytes'].isdigit() or not (0 < int(row['bytes']) < MAX_SIZE):
            raise ValueError('invalid asset size')
        if not re.fullmatch('[0-9a-f]{64}', row['sha256']):
            raise ValueError('invalid asset checksum')
        if not row['member_count'].isdigit() or int(row['member_count']) < 1:
            raise ValueError('invalid member count')
        rel = row['relative_path']
        if not safe_member_path(rel):
            raise ValueError('invalid relative_path in manifest')
        for col in PROVENANCE_FIELDS:
            if not row[col].strip():
                raise ValueError('required manifest provenance missing: ' + col)
        if not valid_https_url(row['license_url']) or not valid_https_url(row['source_url']):
            raise ValueError('invalid license or source URL in manifest')
        if not row['original_bytes'].isdigit() or not (0 < int(row['original_bytes']) < MAX_SIZE):
            raise ValueError('invalid original_bytes in manifest')
        if not re.fullmatch('[0-9a-f]{64}', row['original_sha256']):
            raise ValueError('invalid original_sha256 in manifest')
        if kind == 'clean':
            if rel == '' or int(row['member_count']) != 1 or not row['cleaning_changes'].strip():
                raise ValueError('invalid clean table manifest entry')
            if int(row['original_bytes']) != int(row['bytes']) or row['original_sha256'] != row['sha256']:
                raise ValueError('clean table original digest must match the attachment')
        elif row['cleaning_changes'].strip():
            raise ValueError('raw archive member must not claim clean-table changes')
        key = name.casefold()
        common = (kind, row['bytes'], row['sha256'], row['member_count'])
        if key not in assets:
            assets[key] = {'asset': name, 'kind': kind, 'bytes': int(row['bytes']),
                           'sha256': row['sha256'], 'member_count': int(row['member_count']), 'rows': []}
        elif common != (assets[key]['kind'], str(assets[key]['bytes']), assets[key]['sha256'],
                        str(assets[key]['member_count'])):
            raise ValueError('conflicting outer asset metadata for ' + name)
        assets[key]['rows'].append(row)
    for key, asset in assets.items():
        rows_for_asset = asset['rows']
        rels = [r['relative_path'].casefold() for r in rows_for_asset]
        if len(rels) != len(set(rels)):
            raise ValueError('duplicate member mapping for ' + asset['asset'])
        if asset['kind'] == 'clean' and len(rows_for_asset) != 1:
            raise ValueError('clean asset must have exactly one manifest row')
        if len(rows_for_asset) != asset['member_count']:
            raise ValueError('manifest member count mismatch for ' + asset['asset'])
    return sorted(assets.values(), key=lambda x: x['asset'])


def members(path, asset_rows):
    if not path.is_file():
        return {}
    rows = read_csv(path, MEMBER_FIELDS)
    by_asset, seen = {}, set()
    raw_assets = {r['asset'].casefold(): r for r in asset_rows if r['kind'] == 'raw'}
    for row in rows:
        asset = row['asset']
        key = asset.casefold()
        member = row['member_path']
        if key not in raw_assets or not safe_asset_name(asset) or not safe_member_path(member):
            raise ValueError('invalid archive member metadata')
        pair = (key, member.casefold())
        if pair in seen:
            raise ValueError('duplicate archive member entry')
        seen.add(pair)
        if not row['member_bytes'].isdigit() or not (0 < int(row['member_bytes']) < MAX_SIZE):
            raise ValueError('invalid member size')
        if not re.fullmatch('[0-9a-f]{64}', row['member_sha256']):
            raise ValueError('invalid member checksum')
        for col in PROVENANCE_FIELDS:
            if not row[col].strip():
                raise ValueError('required member provenance missing: ' + col)
        by_asset.setdefault(key, []).append(row)
    for key, asset in raw_assets.items():
        member_rows = by_asset.get(key, [])
        if len(member_rows) != asset['member_count']:
            raise ValueError('member count mismatch for ' + asset['asset'])
        dist_by_path = {r['relative_path'].casefold(): r for r in asset['rows']}
        for member in member_rows:
            match = dist_by_path.get(member['member_path'].casefold())
            if match is None or match['relative_path'] != member['member_path']:
                raise ValueError('members.csv path not in distribution manifest')
            if (int(match['original_bytes']) != int(member['member_bytes'])
                    or match['original_sha256'] != member['member_sha256']):
                raise ValueError('members.csv digest differs from distribution manifest')
            for col in PROVENANCE_FIELDS:
                if match[col] != member[col]:
                    raise ValueError('members.csv provenance differs from distribution manifest')
    return by_asset


def verify_archive(path, expected):
    expected_map = {r['member_path']: (int(r['member_bytes']), r['member_sha256']) for r in expected}
    with zipfile.ZipFile(path) as z:
        infos = z.infolist()
        names = [i.filename for i in infos]
        if len(names) != len(expected_map) or set(names) != set(expected_map) or len({n.casefold() for n in names}) != len(names):
            raise ValueError('archive member list mismatch: ' + path.name)
        for info in infos:
            if info.is_dir() or info.flag_bits & 0x1 or not safe_member_path(info.filename):
                raise ValueError('unsafe archive member: ' + path.name)
            if stat.S_ISLNK(info.external_attr >> 16):
                raise ValueError('archive symlink rejected: ' + path.name)
            size, digest = expected_map[info.filename]
            h = hashlib.sha256()
            count = 0
            with z.open(info) as f:
                for block in iter(lambda: f.read(1024 * 1024), b''):
                    count += len(block)
                    h.update(block)
            if count != size or h.hexdigest() != digest:
                raise ValueError('archive member checksum mismatch: ' + path.name)


def verify_one(output, asset, member_rows):
    dest = output / asset['asset']
    if dest.is_symlink() or not dest.is_file():
        raise ValueError('missing or unsafe local asset: ' + asset['asset'])
    if dest.stat().st_size != asset['bytes'] or sha(dest) != asset['sha256']:
        raise ValueError('asset size or checksum mismatch: ' + asset['asset'])
    if asset['kind'] == 'raw':
        if not member_rows:
            raise ValueError('members table required for raw asset: ' + asset['asset'])
        verify_archive(dest, member_rows)
    print('verified', asset['asset'])


def download_one(output, asset, repo, tag, member_rows):
    name = asset['asset']
    dest = output / name
    if dest.is_symlink():
        raise ValueError('refusing symlink destination')
    if dest.is_file() and dest.stat().st_size == asset['bytes'] and sha(dest) == asset['sha256']:
        verify_one(output, asset, member_rows)
        return
    url = ('https://github.com/' + repo + '/releases/download/' +
           urllib.parse.quote(tag, safe='') + '/' + urllib.parse.quote(name, safe=''))
    fd, tmp_name = tempfile.mkstemp(prefix='.download-', dir=output)
    try:
        h = hashlib.sha256()
        count = 0
        expected = asset['bytes']
        with os.fdopen(fd, 'wb') as out, urllib.request.urlopen(url, timeout=60) as response:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                count += len(chunk)
                if count > expected:
                    raise ValueError('download exceeds expected size: ' + name)
                h.update(chunk)
                out.write(chunk)
        if count != expected or h.hexdigest() != asset['sha256']:
            raise ValueError('download size or checksum mismatch: ' + name)
        os.replace(tmp_name, dest)
        verify_one(output, asset, member_rows)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def main():
    p = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            'Public repository examples (no authentication required; this tool never calls gh/git):\n'
            '  python -I tools/download.py --output downloads\n'
            '  python -I tools/download.py --output downloads --verify-only\n'
            '  python -I tools/download.py --repo OWNER/REPO --tag v0.2.0 --output downloads --verify-only\n'
            'A release is only an intended target, not an assertion that it exists.'
        )
    )
    p.add_argument('--manifest', type=Path, default=Path(__file__).resolve().parent.parent / 'metadata' / 'distribution.csv')
    p.add_argument('--members', type=Path, help='member audit table; defaults beside the manifest')
    p.add_argument('--repo', default='ruiduobao/Global-RDB-GDP', help='OWNER/REPO for public HTTPS downloads')
    p.add_argument('--tag', default='v0.2.0')
    p.add_argument('--output', type=Path, default=Path('downloads'))
    p.add_argument('--asset', action='append', help='asset name to select (repeatable)')
    p.add_argument('--verify-only', action='store_true', help='offline verification only; never use the network')
    a = p.parse_args()
    try:
        parts = a.repo.split('/')
        if len(parts) != 2 or any(not re.fullmatch(r'[A-Za-z0-9_.-]+', v) or v in ('.', '..') or '..' in v for v in parts):
            raise ValueError('invalid repository')
        if not re.fullmatch(r'[A-Za-z0-9_.-]+', a.tag) or a.tag in ('.', '..') or '..' in a.tag:
            raise ValueError('invalid tag')
        assets = manifest(a.manifest)
        wanted = set(a.asset or [])
        if wanted - {r['asset'] for r in assets}:
            raise ValueError('unknown asset selection')
        selected = [r for r in assets if not wanted or r['asset'] in wanted]
        if not selected:
            raise ValueError('manifest has no selected assets')
        member_path = a.members or a.manifest.parent / 'members.csv'
        member_rows = members(member_path, assets) if member_path.is_file() else {}
        if any(r['kind'] == 'raw' for r in selected) and not member_rows:
            raise ValueError('members table missing')
        if a.output.is_symlink():
            raise ValueError('output directory must not be a symlink')
        if a.verify_only:
            if not a.output.is_dir():
                raise ValueError('verification directory missing')
        else:
            a.output.mkdir(parents=True, exist_ok=True)
        for asset in selected:
            key = asset['asset'].casefold()
            if a.verify_only:
                verify_one(a.output, asset, member_rows.get(key))
            else:
                download_one(a.output, asset, a.repo, a.tag, member_rows.get(key))
    except ValueError as e:
        raise SystemExit('download/verification rejected: ' + str(e))
    except Exception as e:
        raise SystemExit('download/verification failed safely: ' + type(e).__name__)


if __name__ == '__main__':
    main()
