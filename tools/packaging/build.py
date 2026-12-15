#!/usr/bin/env python3
"""Offline, allowlist-driven, atomic release staging. Run with python -I.

Rights come from an explicit local rights allowlist. Technical content screening is separate.
All paths, direct-asset mappings, cleaning notes and bundle mappings are CLI parameters.
No network, git, or GitHub operations are performed.
"""
import argparse
import csv
import hashlib
import importlib.util
import os
import re
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit
from zipfile import ZipInfo

sys.dont_write_bytecode = True

ABSOLUTE_LIMIT = 1_800_000_000  # strictly less than 1.8 GB decimal
MANAGED_OUTPUTS = {'assets', 'distribution.csv', 'members.csv', 'skipped.csv', 'content_review.csv'}
FIELDS = ['relative_path', 'decision', 'source_id', 'scope', 'license', 'license_url',
          'source_url', 'attribution', 'version', 'reason', 'sha256', 'bytes']
DIST_FIELDS = ['asset', 'kind', 'bytes', 'sha256', 'relative_path', 'original_bytes',
               'original_sha256', 'source_id', 'scope', 'license', 'license_url',
               'source_url', 'attribution', 'version', 'cleaning_changes', 'member_count']
MEMBER_FIELDS = ['asset', 'member_path', 'member_bytes', 'member_sha256', 'source_id',
                 'scope', 'license', 'license_url', 'source_url', 'attribution', 'version']
REVIEW_FIELDS = ['relative_path', 'sha256', 'status', 'findings']
SECRET_TEXT = re.compile(r'(?i)(password|passwd|secret|token|api[_-]?key|authorization|private[_ -]?key|bearer\s+\S+|(?<![A-Za-z])[A-Z]:[/\\]|\.\.)|' + r'/' + r'(?:users|home)/')
EMAIL = re.compile(r'(?i)[\w.+-]+@[\w.-]+\.[a-z]{2,}')
SAFE_PATH = re.compile(r'^[A-Za-z0-9_./-]+$')
SAFE_ID = re.compile(r'^[A-Za-z0-9_.-]+$')
WINDOWS_RESERVED = {'con', 'prn', 'aux', 'nul', *{'com' + str(i) for i in range(1, 10)}, *{'lpt' + str(i) for i in range(1, 10)}}


class BuildError(Exception):
    pass


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def load_reviewer():
    module_path = Path(__file__).with_name('content_review.py')
    spec = importlib.util.spec_from_file_location('_rdb_content_review', module_path)
    if spec is None or spec.loader is None:
        raise BuildError('content reviewer unavailable')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def safe_path(value):
    if not value or len(value) > 240 or not SAFE_PATH.fullmatch(value) or SECRET_TEXT.search(value):
        return False
    p = PurePosixPath(value)
    if p.is_absolute() or '\\' in value:
        return False
    parts = value.split('/')
    if any(part in ('', '.', '..') or part.endswith('.') or part.casefold() in WINDOWS_RESERVED for part in parts):
        return False
    return True


def safe_text(value):
    return bool(value and not SECRET_TEXT.search(value) and not any(ord(c) < 32 for c in value) and not EMAIL.search(value))


def safe_metadata(value):
    return bool(safe_text(value) and value == value.strip())


def valid_https_url(value):
    if not safe_metadata(value) or ' ' in value:
        return False
    try:
        parsed = urlsplit(value)
    except ValueError:
        return False
    return parsed.scheme == 'https' and bool(parsed.hostname) and parsed.username is None and parsed.password is None and parsed.netloc != ''


def same_path_key(value):
    return value.casefold()


def read_allowlist(path):
    try:
        with path.open('r', encoding='utf-8-sig', newline='') as f:
            reader = csv.DictReader(f)
            headers = reader.fieldnames or []
            if len(headers) != len(set(headers)) or not set(FIELDS).issubset(headers):
                raise BuildError('invalid or duplicate allowlist columns')
            rows = list(reader)
            if any(None in row for row in rows):
                raise BuildError('allowlist row has extra fields')
    except (OSError, UnicodeError, csv.Error) as e:
        raise BuildError('allowlist unreadable: ' + type(e).__name__)
    return rows


def read_cleaning_notes(path):
    notes = {}
    if path is None:
        return notes
    try:
        with path.open('r', encoding='utf-8-sig', newline='') as f:
            reader = csv.DictReader(f)
            if reader.fieldnames != ['relative_path', 'sha256', 'cleaning_changes']:
                raise BuildError('cleaning notes require columns relative_path,sha256,cleaning_changes')
            for row in reader:
                if None in row:
                    raise BuildError('cleaning notes row has extra fields')
                rel = row['relative_path'].strip()
                key = same_path_key(rel)
                if not safe_path(rel) or key in notes:
                    raise BuildError('unsafe or duplicate cleaning note path')
                if not re.fullmatch('[0-9a-f]{64}', row['sha256']):
                    raise BuildError('invalid cleaning note checksum')
                if not safe_metadata(row['cleaning_changes']):
                    raise BuildError('unsafe or empty cleaning change note')
                notes[key] = (row['sha256'], row['cleaning_changes'])
    except (OSError, UnicodeError, csv.Error) as e:
        raise BuildError('cleaning notes unreadable: ' + type(e).__name__)
    return notes


def read_bundle_map(path):
    mapping = {}
    if path is None:
        return mapping
    try:
        with path.open('r', encoding='utf-8-sig', newline='') as f:
            reader = csv.DictReader(f)
            if reader.fieldnames != ['source_id', 'bundle_id']:
                raise BuildError('bundle map requires columns source_id,bundle_id')
            for row in reader:
                if None in row:
                    raise BuildError('bundle map row has extra fields')
                sid, bid = row['source_id'].strip(), row['bundle_id'].strip()
                if not SAFE_ID.fullmatch(sid) or '..' in sid or not safe_text(sid):
                    raise BuildError('invalid bundle map source_id')
                if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', bid) or bid.casefold() in WINDOWS_RESERVED:
                    raise BuildError('invalid bundle_id')
                if sid in mapping:
                    raise BuildError('duplicate bundle map source_id')
                mapping[sid] = bid
    except (OSError, UnicodeError, csv.Error) as e:
        raise BuildError('bundle map unreadable: ' + type(e).__name__)
    return mapping


def read_direct_map(path):
    mapping = {}
    if path is None:
        return mapping
    try:
        with path.open('r', encoding='utf-8-sig', newline='') as f:
            reader = csv.DictReader(f)
            if reader.fieldnames != ['relative_path', 'asset']:
                raise BuildError('direct asset map requires columns relative_path,asset')
            for row in reader:
                if None in row:
                    raise BuildError('direct asset map row has extra fields')
                rel, asset = row['relative_path'].strip(), row['asset'].strip()
                key = same_path_key(rel)
                if not safe_path(rel):
                    raise BuildError('unsafe direct asset path')
                if not windows_safe_asset(asset) or Path(asset).suffix.lower() not in ('.parquet', '.csv', '.tsv', '.json', '.jsonl', '.txt'):
                    raise BuildError('unsafe or unsupported direct asset name')
                if key in mapping:
                    raise BuildError('duplicate direct asset mapping')
                if asset.casefold() in {v.casefold() for v in mapping.values()}:
                    raise BuildError('duplicate direct asset name')
                mapping[key] = asset
    except (OSError, UnicodeError, csv.Error) as e:
        raise BuildError('direct asset map unreadable: ' + type(e).__name__)
    return mapping


def slug_for(group_key):
    readable = re.sub(r'[^A-Za-z0-9_-]+', '_', group_key).strip('_')[:56] or 'source'
    suffix = hashlib.sha256(group_key.encode('utf-8')).hexdigest()[:10]
    return readable + '_' + suffix


def windows_safe_asset(name):
    return bool(re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,150}', name) and name.casefold() not in WINDOWS_RESERVED)


def ensure_within(path, root):
    try:
        path.resolve().relative_to(root)
        return True
    except (OSError, ValueError):
        return False


def check_source_path(root, rel):
    current = root
    for part in rel.split('/'):
        current = current / part
        if current.is_symlink():
            return False
    return current.is_file() and ensure_within(current, root)


def write_csv(path, fields, rows):
    with path.open('w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore', lineterminator='\n')
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def prepare_groups(raw, limit, bundle_map):
    grouped = {}
    for rec in raw:
        group_key = bundle_map.get(rec['row']['source_id'], rec['row']['source_id'])
        rec['group_key'] = group_key
        grouped.setdefault(group_key, []).append(rec)
    chunks = []
    reserve = max(64, min(limit // 100, 16 * 1024 * 1024))
    budget = limit - reserve
    for group_key in sorted(grouped, key=lambda x: (x.casefold(), x)):
        members = sorted(grouped[group_key], key=lambda r: r['rel'])
        current, total = [], 0
        group_chunks = []
        for rec in members:
            size = rec['size']
            if current and total + size > budget:
                group_chunks.append(current)
                current, total = [], 0
            current.append(rec)
            total += size
            if size > budget and len(current) == 1:
                group_chunks.append(current)
                current, total = [], 0
        if current:
            group_chunks.append(current)
        for i, chunk in enumerate(group_chunks, 1):
            chunks.append((group_key, i, len(group_chunks), chunk))
    return chunks


def assign_assets(clean_candidates, chunks):
    assignments = []
    folded_names = {}
    def claim(name):
        if not windows_safe_asset(name):
            raise BuildError('unsafe generated asset name')
        key = name.casefold()
        if key in folded_names:
            raise BuildError('duplicate asset name: ' + name)
        folded_names[key] = name
    for rec in clean_candidates:
        name = rec['asset']
        claim(name)
        assignments.append(('clean', name, [rec]))
    for group_key, part, count, chunk in chunks:
        base = 'raw_' + slug_for(group_key)
        name = base + '.zip' if count == 1 else base + '_part' + str(part).zfill(2) + '.zip'
        claim(name)
        assignments.append(('raw', name, chunk))
    return assignments


def copy_clean(src, dest, expected_hash):
    with src.open('rb') as inp, dest.open('wb') as out:
        h = hashlib.sha256()
        for block in iter(lambda: inp.read(1024 * 1024), b''):
            h.update(block)
            out.write(block)
    if digest(dest) != expected_hash:
        raise BuildError('clean asset copy verification failed')


def build_archive(asset_path, chunk, limit):
    with zipfile.ZipFile(asset_path, 'w', compression=zipfile.ZIP_DEFLATED,
                         allowZip64=True, compresslevel=6) as z:
        for rec in sorted(chunk, key=lambda r: r['rel']):
            info = ZipInfo(rec['rel'], date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = (0o100644 & 0xFFFF) << 16
            info.flag_bits |= 0x800
            h = hashlib.sha256()
            written = 0
            with rec['path'].open('rb') as src, z.open(info, 'w', force_zip64=True) as dst:
                for block in iter(lambda: src.read(1024 * 1024), b''):
                    h.update(block)
                    written += len(block)
                    dst.write(block)
            if written != rec['size'] or h.hexdigest() != rec['row']['sha256']:
                raise BuildError('raw member changed while packaging: ' + rec['rel'])
    if asset_path.stat().st_size >= limit:
        raise BuildError('attachment exceeds strict size limit: ' + asset_path.name)
    verify_archive(asset_path, chunk)


def verify_archive(asset_path, chunk):
    expected = {rec['rel']: (rec['size'], rec['row']['sha256']) for rec in chunk}
    with zipfile.ZipFile(asset_path) as z:
        infos = z.infolist()
        names = [i.filename for i in infos]
        if len(names) != len(expected) or set(names) != set(expected):
            raise BuildError('archive member list mismatch: ' + asset_path.name)
        if len({n.casefold() for n in names}) != len(names):
            raise BuildError('duplicate archive member name')
        for info in infos:
            if info.flag_bits & 0x1 or info.is_dir() or not safe_path(info.filename):
                raise BuildError('unsafe archive member metadata')
            h = hashlib.sha256()
            count = 0
            with z.open(info) as member:
                for block in iter(lambda: member.read(1024 * 1024), b''):
                    count += len(block)
                    h.update(block)
            size, sha = expected[info.filename]
            if count != size or h.hexdigest() != sha:
                raise BuildError('archive member checksum mismatch: ' + info.filename)


def stage(args):
    root = Path(args.panel).resolve()
    allowlist = Path(args.allowlist).resolve()
    output_arg = Path(args.output)
    if output_arg.is_symlink():
        raise BuildError('output symlink is not allowed')
    output = output_arg.resolve()
    limit = args.limit_bytes
    if not isinstance(limit, int) or limit < 1024 or limit > ABSOLUTE_LIMIT:
        raise BuildError('invalid attachment size limit')
    if not root.is_dir() or not allowlist.is_file():
        raise BuildError('panel or allowlist unavailable')
    if not ensure_within(allowlist, root):
        raise BuildError('allowlist must be inside panel')
    if output == root or not output.parent.is_dir():
        raise BuildError('output parent must already exist and output cannot be the panel root')
    existing_items = []
    if output.exists():
        if not output.is_dir():
            raise BuildError('output must be a real directory')
        existing_items = list(output.iterdir())
        managed_keys = {name.casefold() for name in MANAGED_OUTPUTS}
        if any(item.is_symlink() or item.name.casefold() in managed_keys for item in existing_items):
            raise BuildError('output contains a symlink or existing managed release artifact')
    rows = read_allowlist(allowlist)
    cleaning_notes = read_cleaning_notes(Path(args.cleaning_notes).resolve() if args.cleaning_notes else None)
    bundle_map = read_bundle_map(Path(args.bundle_map).resolve() if args.bundle_map else None)
    direct_map = read_direct_map(Path(args.direct_map).resolve() if args.direct_map else None)
    reviewer = load_reviewer()
    tmp = Path(tempfile.mkdtemp(prefix='.release-staging-', dir=output.parent))
    try:
        assets = tmp / 'assets'
        assets.mkdir()
        skipped, review_rows = [], []
        seen_paths, clean_candidates, raw_candidates = set(), [], []
        for row in rows:
            rel = (row.get('relative_path') or '').strip()
            key = same_path_key(rel)
            if key in seen_paths:
                raise BuildError('duplicate allowlist relative_path: ' + (rel if safe_path(rel) else '[unsafe path]'))
            seen_paths.add(key)
            reason_code = ''
            if not safe_path(rel):
                skipped.append({'relative_path': '[unsafe path]', 'reason': 'unsafe relative path'})
                continue
            if row.get('decision') != 'allow':
                skipped.append({'relative_path': rel, 'reason': 'not explicitly allowed'})
                continue
            if not all(safe_metadata(row.get(k, '')) for k in
                       ('source_id', 'scope', 'license', 'license_url', 'source_url', 'attribution', 'version', 'reason')):
                skipped.append({'relative_path': rel, 'reason': 'missing or unsafe public provenance metadata'})
                continue
            if not re.fullmatch('[A-Za-z0-9_.-]{1,100}', row['source_id']) or '..' in row['source_id']:
                skipped.append({'relative_path': rel, 'reason': 'invalid source identifier'})
                continue
            if not all(valid_https_url(row[k]) for k in ('license_url', 'source_url')):
                skipped.append({'relative_path': rel, 'reason': 'provenance URLs must use HTTPS'})
                continue
            if not re.fullmatch('[0-9a-f]{64}', row['sha256']) or not row['bytes'].isdigit():
                skipped.append({'relative_path': rel, 'reason': 'invalid checksum or byte count'})
                continue
            direct_asset = direct_map.get(key)
            if direct_asset is None and row['scope'].strip().lower() != 'raw':
                skipped.append({'relative_path': rel, 'reason': 'unsupported scope for raw attachment'})
                continue
            source_path = root.joinpath(*rel.split('/'))
            try:
                if not check_source_path(root, rel):
                    skipped.append({'relative_path': rel, 'reason': 'missing, linked, or outside panel'})
                    continue
                if source_path.stat().st_size != int(row['bytes']):
                    skipped.append({'relative_path': rel, 'reason': 'byte count mismatch'})
                    continue
                if source_path.stat().st_size >= limit:
                    skipped.append({'relative_path': rel, 'reason': 'file exceeds strict attachment limit'})
                    continue
                if digest(source_path) != row['sha256']:
                    skipped.append({'relative_path': rel, 'reason': 'SHA-256 mismatch'})
                    continue
                if direct_asset is not None:
                    note = cleaning_notes.get(key)
                    if not note or note[0] != row['sha256']:
                        skipped.append({'relative_path': rel, 'reason': 'missing or stale cleaning change note'})
                        continue
                    if not safe_metadata(note[1]):
                        skipped.append({'relative_path': rel, 'reason': 'unsafe cleaning change note'})
                        continue
                    if source_path.suffix.lower() not in ('.parquet', '.csv', '.tsv', '.json', '.jsonl', '.txt'):
                        skipped.append({'relative_path': rel, 'reason': 'unsupported direct attachment type'})
                        continue
                    if source_path.suffix.lower() != '.parquet':
                        findings = reviewer.review_file(source_path)
                        if findings:
                            review_rows.append({'relative_path': rel, 'sha256': row['sha256'], 'status': 'fail',
                                                'findings': ';'.join(findings)})
                            skipped.append({'relative_path': rel, 'reason': 'content review findings: ' + ';'.join(findings)})
                            continue
                        if not check_source_path(root, rel) or source_path.stat().st_size != int(row['bytes']) or digest(source_path) != row['sha256']:
                            raise BuildError('source changed during content review: ' + rel)
                        review_rows.append({'relative_path': rel, 'sha256': row['sha256'], 'status': 'pass', 'findings': ''})
                    clean_candidates.append({'rel': rel, 'asset': direct_asset, 'path': source_path, 'row': row,
                                             'size': source_path.stat().st_size, 'cleaning_changes': note[1]})
                else:
                    findings = reviewer.review_file(source_path)
                    if findings:
                        review_rows.append({'relative_path': rel, 'sha256': row['sha256'], 'status': 'fail',
                                            'findings': ';'.join(findings)})
                        skipped.append({'relative_path': rel, 'reason': 'content review findings: ' + ';'.join(findings)})
                        continue
                    if not check_source_path(root, rel) or source_path.stat().st_size != int(row['bytes']) or digest(source_path) != row['sha256']:
                        raise BuildError('source changed during content review: ' + rel)
                    review_rows.append({'relative_path': rel, 'sha256': row['sha256'], 'status': 'pass', 'findings': ''})
                    raw_candidates.append({'rel': rel, 'path': source_path, 'row': row, 'size': source_path.stat().st_size})
            except OSError:
                skipped.append({'relative_path': rel, 'reason': 'file unreadable'})
                continue

        chunks = prepare_groups(raw_candidates, limit, bundle_map)
        assignments = assign_assets(clean_candidates, chunks)
        distribution, members = [], []
        for kind, asset_name, chunk in assignments:
            asset_path = assets / asset_name
            if kind == 'clean':
                rec = chunk[0]
                copy_clean(rec['path'], asset_path, rec['row']['sha256'])
                size, sha = asset_path.stat().st_size, digest(asset_path)
                row = rec['row']
                distribution.append({'asset': asset_name, 'kind': 'clean', 'bytes': size, 'sha256': sha,
                                     'relative_path': rec['rel'], 'original_bytes': size, 'original_sha256': sha,
                                     'source_id': row['source_id'], 'scope': row['scope'], 'license': row['license'],
                                     'license_url': row['license_url'], 'source_url': row['source_url'],
                                     'attribution': row['attribution'], 'version': row['version'],
                                     'cleaning_changes': rec['cleaning_changes'], 'member_count': 1})
            else:
                build_archive(asset_path, chunk, limit)
                size, sha = asset_path.stat().st_size, digest(asset_path)
                for rec in sorted(chunk, key=lambda r: r['rel']):
                    mr = rec['row']
                    distribution.append({
                        'asset': asset_name, 'kind': 'raw', 'bytes': size, 'sha256': sha,
                        'relative_path': rec['rel'], 'original_bytes': rec['size'],
                        'original_sha256': mr['sha256'], 'source_id': mr['source_id'],
                        'scope': mr['scope'], 'license': mr['license'], 'license_url': mr['license_url'],
                        'source_url': mr['source_url'], 'attribution': mr['attribution'],
                        'version': mr['version'], 'cleaning_changes': '', 'member_count': len(chunk)})
                    members.append({'asset': asset_name, 'member_path': rec['rel'], 'member_bytes': rec['size'],
                                    'member_sha256': mr['sha256'], 'source_id': mr['source_id'], 'scope': mr['scope'],
                                    'license': mr['license'], 'license_url': mr['license_url'],
                                    'source_url': mr['source_url'], 'attribution': mr['attribution'],
                                    'version': mr['version']})
        write_csv(tmp / 'distribution.csv', DIST_FIELDS, sorted(distribution, key=lambda r: r['asset']))
        write_csv(tmp / 'members.csv', MEMBER_FIELDS, sorted(members, key=lambda r: (r['asset'], r['member_path'])))
        write_csv(tmp / 'skipped.csv', ['relative_path', 'reason'], skipped)
        write_csv(tmp / 'content_review.csv', REVIEW_FIELDS, sorted(review_rows, key=lambda r: r['relative_path']))
        for item in existing_items:
            target = tmp / item.name
            if target.exists() or target.is_symlink():
                raise BuildError('output entry conflicts with managed artifact')
            if item.is_dir():
                shutil.copytree(item, target, symlinks=False)
            else:
                shutil.copy2(item, target)
        if output.exists():
            backup = Path(tempfile.mkdtemp(prefix='.release-backup-', dir=output.parent))
            backup.rmdir()
            try:
                os.replace(output, backup)
            except OSError:
                raise BuildError('unable to stage existing output for atomic commit')
            try:
                os.replace(tmp, output)
            except OSError:
                if backup.exists():
                    try:
                        os.replace(backup, output)
                    except OSError:
                        raise BuildError('output commit failed and rollback also failed')
                raise BuildError('unable to atomically commit output')
            shutil.rmtree(backup, ignore_errors=True)
        else:
            try:
                os.replace(tmp, output)
            except OSError:
                raise BuildError('unable to atomically commit output')
        print('staged', len(distribution), 'assets; skipped', len(skipped), '; archive members', len(members))
    except Exception:
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)
        raise


def main():
    ap = argparse.ArgumentParser(description='Offline allowlist-based release package staging.')
    ap.add_argument('--panel', required=True)
    ap.add_argument('--allowlist', required=True)
    ap.add_argument('--output', required=True)
    ap.add_argument('--cleaning-notes', help='CSV: relative_path,sha256,cleaning_changes (required for direct/clean tables)')
    ap.add_argument('--bundle-map', help='Optional CSV: source_id,bundle_id for reviewed same-source grouping')
    ap.add_argument('--direct-map', help='Optional CSV: relative_path,asset for reviewed standalone direct tables')
    ap.add_argument('--limit-bytes', type=int, default=ABSOLUTE_LIMIT, help=argparse.SUPPRESS)
    args = ap.parse_args()
    try:
        stage(args)
    except BuildError as e:
        raise SystemExit('build rejected: ' + str(e))
    except Exception as e:
        raise SystemExit('build failed safely: ' + type(e).__name__)


if __name__ == '__main__':
    main()
