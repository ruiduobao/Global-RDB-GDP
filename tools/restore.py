#!/usr/bin/env python3
"""Verify a release ZIP against manifests and restore its original panel-relative tree."""
import argparse
import hashlib
import importlib.util
import os
import shutil
import stat
import sys
import tempfile
import zipfile
from pathlib import Path

sys.dont_write_bytecode = True


def load_download():
    spec = importlib.util.spec_from_file_location('_rdb_download', Path(__file__).with_name('download.py'))
    if spec is None or spec.loader is None:
        raise ValueError('download verifier unavailable')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--archive', type=Path, required=True)
    p.add_argument('--manifest', type=Path, default=Path(__file__).resolve().parent.parent / 'metadata' / 'distribution.csv')
    p.add_argument('--members', type=Path, default=Path(__file__).resolve().parent.parent / 'metadata' / 'members.csv')
    p.add_argument('--output', type=Path, required=True, help='new or empty directory for restored files')
    a = p.parse_args()
    tmp = None
    try:
        d = load_download()
        rows = d.manifest(a.manifest)
        asset_name = a.archive.name
        matches = [r for r in rows if r['asset'] == asset_name]
        if len(matches) != 1 or matches[0]['kind'] != 'raw':
            raise ValueError('archive not uniquely listed as a raw asset')
        row = matches[0]
        if a.archive.is_symlink() or not a.archive.is_file():
            raise ValueError('archive missing or unsafe')
        if a.archive.stat().st_size != int(row['bytes']) or d.sha(a.archive) != row['sha256']:
            raise ValueError('archive size or checksum mismatch')
        members = d.members(a.members, rows).get(asset_name.casefold())
        if not members:
            raise ValueError('members table missing for archive')
        if a.output.is_symlink():
            raise ValueError('output directory must not be a symlink')
        output = a.output.resolve()
        if not output.parent.is_dir():
            raise ValueError('output parent must exist')
        if output.exists() and (not output.is_dir() or any(output.iterdir())):
            raise ValueError('output must be absent or an empty real directory')
        expected = {r['member_path']: (int(r['member_bytes']), r['member_sha256']) for r in members}
        tmp = Path(tempfile.mkdtemp(prefix='.restore-staging-', dir=output.parent))
        with zipfile.ZipFile(a.archive) as z:
            infos = z.infolist()
            names = [i.filename for i in infos]
            if len(names) != len(expected) or set(names) != set(expected) or len({n.casefold() for n in names}) != len(names):
                raise ValueError('archive member list mismatch')
            for info in infos:
                if info.is_dir() or info.flag_bits & 0x1 or not d.safe_member_path(info.filename):
                    raise ValueError('unsafe archive member')
                if stat.S_ISLNK(info.external_attr >> 16):
                    raise ValueError('symlink archive member rejected')
                target = tmp.joinpath(*info.filename.split('/'))
                target.parent.mkdir(parents=True, exist_ok=True)
                h = hashlib.sha256()
                count = 0
                with z.open(info) as src, target.open('xb') as dst:
                    for block in iter(lambda: src.read(1024 * 1024), b''):
                        count += len(block)
                        if count > expected[info.filename][0]:
                            raise ValueError('member exceeds expected size')
                        h.update(block)
                        dst.write(block)
                if count != expected[info.filename][0] or h.hexdigest() != expected[info.filename][1]:
                    raise ValueError('member checksum mismatch')
        if output.exists():
            output.rmdir()
        try:
            os.replace(tmp, output)
        except OSError:
            if not output.exists():
                output.mkdir()
            raise ValueError('unable to atomically commit restored directory')
        tmp = None
        print('restored', len(expected), 'members; archive', asset_name)
    except (ValueError, OSError, zipfile.BadZipFile, RuntimeError) as e:
        raise SystemExit('restore rejected: ' + (str(e) if isinstance(e, ValueError) else type(e).__name__))
    except Exception as e:
        raise SystemExit('restore failed safely: ' + type(e).__name__)
    finally:
        if tmp is not None and tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    main()
