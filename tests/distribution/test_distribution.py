import csv
import hashlib
import importlib.util
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from xml.sax.saxutils import escape

REPO = Path(__file__).resolve().parents[2]
TOOLS = REPO / 'tools'
PACKAGING = TOOLS / 'packaging'
BUILD = PACKAGING / 'build.py'
REVIEW = PACKAGING / 'content_review.py'
DOWNLOAD = TOOLS / 'download.py'
RESTORE = TOOLS / 'restore.py'
TEST_CLEAN = {'01_national/clean/wdi.parquet': 'wdi.parquet'}
FIELDS = ['relative_path', 'decision', 'source_id', 'scope', 'license', 'license_url',
          'source_url', 'attribution', 'version', 'reason', 'sha256', 'bytes']
DIST_FIELDS = ['asset', 'kind', 'bytes', 'sha256', 'relative_path', 'original_bytes',
               'original_sha256', 'source_id', 'scope', 'license', 'license_url',
               'source_url', 'attribution', 'version', 'cleaning_changes', 'member_count']
MANIFEST_REQUIRED = ['asset', 'kind', 'bytes', 'sha256', 'relative_path', 'original_bytes',
                     'original_sha256', 'source_id', 'scope', 'license', 'license_url',
                     'source_url', 'attribution', 'version']


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def sha(data):
    return hashlib.sha256(data).hexdigest()


def resident_id(prefix17):
    weights = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 5, 8, 4, 2)
    checks = '10X98765432'
    return prefix17 + checks[sum(int(n) * w for n, w in zip(prefix17, weights)) % 11]


def xlsx_parts(cell_text='year', hidden=False, external=False, dtd=False, malformed=False, extra=None):
    text = escape(cell_text)
    content = ('<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
               '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
               '<Default Extension="xml" ContentType="application/xml"/>'
               '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/></Types>')
    if dtd:
        content = '<!DOCTYPE Types [<!ENTITY x "x">]>' + content.split('?>', 1)[1]
    state = ' state="hidden"' if hidden else ''
    sheet = ('<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row r="1">'
             f'<c r="A1" t="inlineStr"><is><t>{text}</t></is></c></row></sheetData></worksheet>')
    if malformed:
        sheet = '<worksheet><sheetData>'
    parts = {
        '[Content_Types].xml': content,
        '_rels/.rels': ('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>'),
        'xl/workbook.xml': ('<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                            f'<sheets><sheet name="Sheet1" sheetId="1"{state} r:id="rId1"/></sheets></workbook>'),
        'xl/_rels/workbook.xml.rels': ('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                                       '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
                                       + ('<Relationship Id="rId9" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" Target="https://example.org/link" TargetMode="External"/>' if external else '')
                                       + '</Relationships>'),
        'xl/worksheets/sheet1.xml': sheet,
    }
    if extra:
        parts.update(extra)
    return {name: value.encode('utf-8') if isinstance(value, str) else value for name, value in parts.items()}


def zip_bytes(parts):
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
        for name, data in parts.items():
            z.writestr(name, data)
    return out.getvalue()


class Fixture:
    def __init__(self, base):
        self.base = Path(base)
        self.panel = self.base / 'panel'
        self.panel.mkdir()
        self.rows = []
        self.notes = []

    def add(self, rel, body, **changes):
        path = self.panel.joinpath(*rel.split('/'))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
        row = {'relative_path': rel, 'decision': 'allow', 'source_id': 'TEST_SRC', 'scope': 'raw',
               'license': 'Test terms', 'license_url': 'https://example.org/license',
               'source_url': 'https://example.org/source', 'attribution': 'Test attribution',
               'version': 'v1', 'reason': 'fixture rights approval', 'sha256': sha(body), 'bytes': str(len(body))}
        row.update(changes)
        self.rows.append(row)
        return row

    def build(self, out=None, notes=True, extra_args=None, expect=0):
        allow = self.panel / '_rights' / 'allowlist.csv'
        allow.parent.mkdir(exist_ok=True)
        with allow.open('w', encoding='utf-8', newline='') as f:
            w = csv.DictWriter(f, fieldnames=FIELDS)
            w.writeheader()
            w.writerows(self.rows)
        notes_path = None
        if notes:
            notes_path = self.base / 'cleaning_notes.csv'
            with notes_path.open('w', encoding='utf-8', newline='') as f:
                w = csv.writer(f)
                w.writerow(['relative_path', 'sha256', 'cleaning_changes'])
                w.writerows(self.notes)
        out = out or (self.base / 'out')
        command = [sys.executable, '-I', str(BUILD), '--panel', str(self.panel),
                   '--allowlist', str(allow), '--output', str(out)]
        if notes_path:
            command += ['--cleaning-notes', str(notes_path)]
        extra_args = list(extra_args or [])
        if '--direct-map' not in extra_args:
            pairs = [(row['relative_path'], TEST_CLEAN[row['relative_path']])
                     for row in self.rows if row['relative_path'] in TEST_CLEAN]
            if pairs:
                direct_map = self.base / 'direct_map.csv'
                with direct_map.open('w', encoding='utf-8', newline='') as f:
                    w = csv.writer(f)
                    w.writerow(['relative_path', 'asset'])
                    w.writerows(pairs)
                extra_args += ['--direct-map', str(direct_map)]
        command += extra_args
        result = subprocess.run(command, capture_output=True, text=True, cwd=self.base)
        if expect == 0:
            assert result.returncode == 0, result.stdout + result.stderr
        else:
            assert result.returncode != 0, result.stdout + result.stderr
        return result, out


def read_rows(path):
    with Path(path).open(encoding='utf-8', newline='') as f:
        return list(csv.DictReader(f))


class ContentReviewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = load_module('_test_content_review', REVIEW)

    def test_clean_xlsx_is_accepted_and_not_rejected_by_extension(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / 'clean.xlsx'
            p.write_bytes(zip_bytes(xlsx_parts()))
            self.assertEqual(self.r.review_file(p), [])

    def test_macro_and_external_link_findings(self):
        with tempfile.TemporaryDirectory() as tmp:
            macro = Path(tmp) / 'macro.xlsx'
            macro.write_bytes(zip_bytes(xlsx_parts(extra={'xl/vbaProject.bin': b'macro bytes'})))
            codes = self.r.review_file(macro)
            self.assertIn('xlsx:macro', codes)
            self.assertIn('xlsx:opaque-binary', codes)
            ext = Path(tmp) / 'ext.xlsx'
            ext.write_bytes(zip_bytes(xlsx_parts(external=True)))
            self.assertIn('xlsx:external-link', self.r.review_file(ext))

    def test_private_path_and_personal_data_findings(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / 'pii.xlsx'
            synthetic_path = 'C' + ':' + chr(92) + 'Users' + chr(92) + 'alice' + chr(92) + 'book.xlsx'
            synthetic_email = 'alice' + '@' + 'example.org'
            synthetic_phone = '138' + '0013' + '8000'
            text = 'owner: ' + synthetic_email + '; ' + synthetic_path + '; +86 ' + synthetic_phone + '; ' + resident_id('110105' + '19491231' + '002')
            p.write_bytes(zip_bytes(xlsx_parts(cell_text=text)))
            codes = self.r.review_file(p)
            for code in ('path:absolute', 'pii:email', 'pii:phone', 'pii:resident-id'):
                self.assertIn(code, codes)
            q = Path(tmp) / 'author.xlsx'
            q.write_bytes(zip_bytes(xlsx_parts(extra={'docProps/core.xml': '<cp:coreProperties xmlns:cp="urn:x"><cp:creator>Alice</cp:creator></cp:coreProperties>'})))
            self.assertIn('xlsx:personal-metadata', self.r.review_file(q))

    def test_hidden_embedded_unsafe_and_malformed_xlsx(self):
        with tempfile.TemporaryDirectory() as tmp:
            cases = [
                (xlsx_parts(hidden=True), 'xlsx:hidden-sheet'),
                (xlsx_parts(extra={'xl/media/image1.png': b'PNGDATA'}), 'xlsx:embedded-object-media'),
                (xlsx_parts(extra={'..' + '/escape.xml': b'<x/>'}), 'xlsx:unsafe-member-path'),
                (xlsx_parts(malformed=True), 'xlsx:xml-malformed'),
                (xlsx_parts(dtd=True), 'xlsx:xml-dtd'),
                (xlsx_parts(extra={'xl/customXml/item1.xml': b'<x/>'}), 'xlsx:custom-xml'),
                (xlsx_parts(extra={'xl/comments1.xml': b'<comments/>'}), 'xlsx:comments-review'),
            ]
            for i, (parts, code) in enumerate(cases):
                p = Path(tmp) / f'case{i}.xlsx'
                p.write_bytes(zip_bytes(parts))
                self.assertIn(code, self.r.review_file(p), code)

    def test_text_scanning_and_review_report_do_not_echo_values(self):
        r = load_module('_test_content_review2', REVIEW)
        found = set()
        synthetic_email = 'x' + '@' + 'example.org'
        synthetic_path = 'D' + ':' + chr(92) + 'Users' + chr(92) + 'bob' + chr(92) + 'x.csv'
        r.scan_text('normal GDP 2000 1234\ncontact ' + synthetic_email + ', ' + synthetic_path, lambda c: found.add(c))
        self.assertIn('pii:email', found)
        self.assertIn('path:absolute', found)


class BuildWorkflowTest(unittest.TestCase):
    def test_allowlisted_clean_and_bundled_raw_xlsx(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Fixture(tmp)
            clean_rel = '01_national/clean/wdi.parquet'
            clean_body = b'PAR1-fake-clean-table'
            f.add(clean_rel, clean_body, scope='clean', version='2026-11', source_id='WDI')
            f.notes.append([clean_rel, sha(clean_body), '保留指标并统一单位为现价美元；仅去除空行。'])
            raw_a = '05_oecd/raw/indicator_a.csv'
            raw_b = '05_oecd/raw/nested/indicator_b.json'
            raw_x = '05_oecd/raw/nested/book.xlsx'
            f.add(raw_a, b'year,value\n2000,1\n')
            f.add(raw_b, b'{"year": 2000, "value": 1}\n')
            f.add(raw_x, zip_bytes(xlsx_parts(cell_text='GDP')))
            bad = f.add('05_oecd/raw/bad_macro.xlsx', zip_bytes(xlsx_parts(extra={'xl/vbaProject.bin': b'macro'})))
            f.add('05_oecd/raw/held.txt', b'safe text', decision='hold')
            f.add('05_oecd/raw/wrong.txt', b'wrong checksum', sha256='0' * 64)
            traversal_row = dict(f.rows[0], relative_path='..' + '/escape.txt', scope='raw', source_id='TEST_SRC')
            f.rows.append(traversal_row)
            result, out = f.build()
            for name in ('distribution.csv', 'members.csv'):
                self.assertNotIn(b'\r\n', (out / name).read_bytes())
            manifest = read_rows(out / 'distribution.csv')
            self.assertEqual({r['asset'] for r in manifest}, {'wdi.parquet', next(r['asset'] for r in manifest if r['kind'] == 'raw')})
            clean = next(r for r in manifest if r['kind'] == 'clean')
            self.assertEqual(clean['relative_path'], clean_rel)
            self.assertEqual(clean['version'], '2026-11')
            self.assertEqual(clean['source_id'], 'WDI')
            self.assertEqual(clean['license_url'], 'https://example.org/license')
            self.assertEqual(clean['source_url'], 'https://example.org/source')
            self.assertEqual(clean['attribution'], 'Test attribution')
            self.assertIn('统一单位', clean['cleaning_changes'])
            self.assertEqual(clean['member_count'], '1')
            self.assertEqual((out / 'assets' / 'wdi.parquet').read_bytes(), clean_body)
            self.assertFalse((out / 'assets' / 'wdi.csv').exists())
            raw_rows = [r for r in manifest if r['kind'] == 'raw']
            self.assertEqual(len(raw_rows), 3)
            raw_asset = {r['asset'] for r in raw_rows}
            self.assertEqual(len(raw_asset), 1)
            raw_name = next(iter(raw_asset))
            self.assertTrue(raw_name.startswith('raw_TEST_SRC_') and raw_name.endswith('.zip'))
            self.assertEqual({r['relative_path'] for r in raw_rows}, {raw_a, raw_b, raw_x})
            self.assertEqual({r['asset'] for r in raw_rows}, {raw_name})
            self.assertEqual(len({(r['bytes'], r['sha256']) for r in raw_rows}), 1)
            self.assertTrue(all(r['member_count'] == '3' for r in raw_rows))
            self.assertTrue(all(r['cleaning_changes'] == '' for r in raw_rows))
            for r in manifest:
                for key in MANIFEST_REQUIRED:
                    self.assertTrue(r[key].strip(), (r['asset'], key))
            members = read_rows(out / 'members.csv')
            self.assertEqual({r['member_path'] for r in members}, {raw_a, raw_b, raw_x})
            expected_shas = {x['relative_path']: x['sha256'] for x in f.rows}
            for m in members:
                self.assertEqual(m['member_sha256'], expected_shas[m['member_path']])
                self.assertEqual(m['source_id'], 'TEST_SRC')
                self.assertEqual(m['license_url'], 'https://example.org/license')
            with zipfile.ZipFile(out / 'assets' / raw_name) as z:
                self.assertEqual(set(z.namelist()), {raw_a, raw_b, raw_x})
            skipped = read_rows(out / 'skipped.csv')
            reasons = {r['relative_path']: r['reason'] for r in skipped}
            self.assertIn('05_oecd/raw/bad_macro.xlsx', reasons)
            self.assertIn('[unsafe path]', {r['relative_path'] for r in skipped})
            self.assertIn('xlsx:macro', reasons['05_oecd/raw/bad_macro.xlsx'])
            self.assertIn('05_oecd/raw/held.txt', reasons)
            review = read_rows(out / 'content_review.csv')
            bad_review = next(r for r in review if r['relative_path'] == '05_oecd/raw/bad_macro.xlsx')
            self.assertEqual(bad_review['status'], 'fail')
            self.assertIn('xlsx:macro', bad_review['findings'])
            self.assertNotIn('alice', bad_review['findings'].lower())
            # Simulate a private gh-downloaded directory and verify only offline.
            private = Path(tmp) / 'private-downloads'
            shutil.copytree(out / 'assets', private)
            cmd = [sys.executable, '-I', str(DOWNLOAD), '--manifest', str(out / 'distribution.csv'),
                   '--members', str(out / 'members.csv'), '--output', str(private), '--verify-only']
            p = subprocess.run(cmd, capture_output=True, text=True, cwd=Path(tmp))
            self.assertEqual(p.returncode, 0, p.stderr + p.stdout)
            # No network is used for --verify-only: remove an asset and it must fail promptly.
            (private / 'wdi.parquet').unlink()
            p = subprocess.run([sys.executable, '-I', str(DOWNLOAD), '--manifest', str(out / 'distribution.csv'),
                                '--members', str(out / 'members.csv'), '--output', str(private), '--verify-only'],
                               capture_output=True, text=True, cwd=Path(tmp))
            self.assertNotEqual(p.returncode, 0)
            # Restore the raw panel-relative tree and verify bytes.
            restored = Path(tmp) / 'restored'
            p = subprocess.run([sys.executable, '-I', str(RESTORE), '--archive', str(private.parent / 'out' / 'assets' / raw_name),
                                '--manifest', str(out / 'distribution.csv'), '--members', str(out / 'members.csv'),
                                '--output', str(restored)], capture_output=True, text=True, cwd=Path(tmp))
            self.assertEqual(p.returncode, 0, p.stderr + p.stdout)
            for rel in (raw_a, raw_b, raw_x):
                expected = next(x['bytes'] for x in f.rows if x['relative_path'] == rel)
                self.assertEqual((restored / rel).stat().st_size, int(expected))
            # Restore must refuse a non-empty destination and never overwrite it.
            p = subprocess.run([sys.executable, '-I', str(RESTORE), '--archive', str(out / 'assets' / raw_name),
                                '--manifest', str(out / 'distribution.csv'), '--members', str(out / 'members.csv'),
                                '--output', str(restored)], capture_output=True, text=True, cwd=Path(tmp))
            self.assertNotEqual(p.returncode, 0)

    def test_bundle_map_groups_same_source_indicators_and_preserves_members(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Fixture(tmp)
            a = '01_national/raw/wdi/a.csv'
            b = '01_national/raw/wdi/b.csv'
            r1 = f.add(a, b'a,1\n', source_id='WDI_A', attribution='World Bank WDI: indicator A')
            f.add(b, b'b,2\n', source_id='WDI_B', attribution='World Bank WDI: indicator B')
            mapping = Path(tmp) / 'bundle_map.csv'
            mapping.write_text('source_id,bundle_id\nWDI_A,WDI\nWDI_B,WDI\n', encoding='utf-8')
            result, out = f.build(extra_args=['--bundle-map', str(mapping)])
            manifest = read_rows(out / 'distribution.csv')
            self.assertEqual(len(manifest), 2)
            self.assertEqual(len({r['asset'] for r in manifest}), 1)
            row = manifest[0]
            self.assertTrue(row['asset'].startswith('raw_WDI_'))
            self.assertEqual({r['source_id'] for r in manifest}, {'WDI_A', 'WDI_B'})
            self.assertEqual({r['attribution'] for r in manifest},
                             {'World Bank WDI: indicator A', 'World Bank WDI: indicator B'})
            self.assertEqual(len({(r['bytes'], r['sha256'], r['member_count']) for r in manifest}), 1)
            members = read_rows(out / 'members.csv')
            self.assertEqual({m['member_path'] for m in members}, {a, b})
            self.assertEqual(next(m['attribution'] for m in members if m['member_path'] == a), 'World Bank WDI: indicator A')
            self.assertEqual(next(m['source_id'] for m in members if m['member_path'] == b), 'WDI_B')

    def test_same_source_splits_when_limit_requires(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Fixture(tmp)
            bodies = [bytes([65 + i]) * 500 for i in range(4)]
            f.add('01_national/raw/a.txt', bodies[0])
            f.add('01_national/raw/b.txt', bodies[1])
            f.add('01_national/raw/c.txt', bodies[2])
            f.add('01_national/raw/d.txt', bodies[3])
            result, out = f.build(extra_args=['--limit-bytes', '2048'])
            manifest = read_rows(out / 'distribution.csv')
            raw = [r for r in manifest if r['kind'] == 'raw']
            self.assertEqual(len(raw), 4)
            asset_names = {r['asset'] for r in raw}
            self.assertEqual(len(asset_names), 2)
            self.assertTrue(all('_part' in r['asset'] and r['asset'].endswith('.zip') for r in raw))
            counts = {r['asset']: int(r['member_count']) for r in raw}
            self.assertEqual(sorted(counts.values()), [1, 3])
            self.assertEqual(sum(counts.values()), 4)
            self.assertEqual({r['relative_path'] for r in raw}, {f'01_national/raw/{x}.txt' for x in 'abcd'})
            self.assertEqual({r['member_path'] for r in read_rows(out / 'members.csv')},
                             {f'01_national/raw/{x}.txt' for x in 'abcd'})
            for row in raw:
                self.assertLess(int(row['bytes']), 2048)

    def test_standalone_coverage_csv_direct_attachment_is_screened_and_verified(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Fixture(tmp)
            rel = '97_distribution/coverage_export/coverage.csv'
            body = b'year,coverage\n2000,1\n'
            f.add(rel, body, scope='coverage_export', source_id='COVERAGE_EXPORT')
            f.notes.append([rel, sha(body), 'Self-authored aggregate coverage export; no monetary values; generated from approved tables.'])
            mapping = Path(tmp) / 'direct_map.csv'
            mapping.write_text('relative_path,asset\n' + rel + ',coverage_export.csv\n', encoding='utf-8')
            result, out = f.build(extra_args=['--direct-map', str(mapping)])
            manifest = read_rows(out / 'distribution.csv')
            self.assertEqual(len(manifest), 1)
            row = manifest[0]
            self.assertEqual(row['asset'], 'coverage_export.csv')
            self.assertEqual(row['kind'], 'clean')
            self.assertEqual(row['relative_path'], rel)
            self.assertEqual(row['original_sha256'], sha(body))
            self.assertIn('no monetary values', row['cleaning_changes'])
            self.assertEqual((out / 'assets' / 'coverage_export.csv').read_bytes(), body)
            self.assertEqual(read_rows(out / 'members.csv'), [])
            p = subprocess.run([sys.executable, '-I', str(DOWNLOAD), '--manifest', str(out / 'distribution.csv'),
                                '--members', str(out / 'members.csv'), '--output', str(out / 'assets'), '--verify-only'],
                               capture_output=True, cwd=tmp)
            self.assertEqual(p.returncode, 0, p.stderr)

    def test_clean_requires_cleaning_note(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Fixture(tmp)
            f.add('01_national/clean/wdi.parquet', b'PAR1', scope='clean')
            result, out = f.build(notes=False)
            self.assertEqual(read_rows(out / 'distribution.csv'), [])
            self.assertIn('missing or stale cleaning change note', read_rows(out / 'skipped.csv')[0]['reason'])

    def test_duplicate_allowlist_path_fails_without_partial_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Fixture(tmp)
            f.add('raw/a.csv', b'a,1\n')
            f.rows.append(dict(f.rows[0]))
            result, out = f.build(expect=1)
            self.assertFalse(out.exists())

    def test_duplicate_asset_name_guard(self):
        b = load_module('_test_build_collision', BUILD)
        rec = {'rel': 'raw/a.csv', 'path': Path('unused'), 'row': {}, 'size': 1}
        chunks = [('one', 1, 1, [rec]), ('two', 1, 1, [rec])]
        with mock.patch.object(b, 'slug_for', return_value='same'):
            with self.assertRaises(b.BuildError):
                b.assign_assets([], chunks)

    def test_existing_local_files_are_preserved_and_artifacts_not_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Fixture(tmp)
            f.add('raw/a.csv', b'a,1\n')
            output = Path(tmp) / 'out'
            output.mkdir()
            (output / 'local_config.txt').write_text('keep me', encoding='utf-8')
            _, out = f.build(out=output)
            self.assertEqual((out / 'local_config.txt').read_text(encoding='utf-8'), 'keep me')
            self.assertTrue((out / 'assets' / next(r['asset'] for r in read_rows(out / 'distribution.csv'))).is_file())
            before = (out / 'distribution.csv').read_bytes()
            result, _ = f.build(out=output, expect=1)
            self.assertIn('existing managed release artifact', result.stdout + result.stderr)
            self.assertEqual((out / 'distribution.csv').read_bytes(), before)
            self.assertEqual((out / 'local_config.txt').read_text(encoding='utf-8'), 'keep me')

    def test_forced_failure_leaves_no_staging_or_partial_output(self):
        b = load_module('_test_build_atomic', BUILD)
        with tempfile.TemporaryDirectory() as tmp:
            f = Fixture(tmp)
            path = f.panel / 'raw' / 'a.txt'
            path.parent.mkdir(parents=True)
            path.write_bytes(b'abc')
            row = {'relative_path': 'raw/a.txt', 'decision': 'allow', 'source_id': 'S', 'scope': 'raw',
                   'license': 'L', 'license_url': 'https://example.org/l', 'source_url': 'https://example.org/s',
                   'attribution': 'A', 'version': 'v1', 'reason': 'r', 'sha256': sha(b'abc'), 'bytes': '3'}
            allow = f.panel / '_rights' / 'allowlist.csv'
            allow.parent.mkdir()
            with allow.open('w', encoding='utf-8', newline='') as out:
                w = csv.DictWriter(out, fieldnames=FIELDS)
                w.writeheader()
                w.writerow(row)
            output = Path(tmp) / 'out'
            output.mkdir()
            args = SimpleNamespace(panel=str(f.panel), allowlist=str(allow), output=str(output),
                                   cleaning_notes=None, bundle_map=None, direct_map=None, limit_bytes=1_800_000_000)
            with mock.patch.object(b, 'assign_assets', side_effect=b.BuildError('forced')):
                with self.assertRaises(b.BuildError):
                    b.stage(args)
            self.assertTrue(output.is_dir() and not any(output.iterdir()))
            self.assertFalse(any(p.name.startswith('.release-staging-') for p in Path(tmp).iterdir()))

    def test_shipped_manifests_match_release_and_docs(self):
        dist = read_rows(REPO / 'metadata' / 'distribution.csv')
        members = read_rows(REPO / 'metadata' / 'members.csv')
        self.assertEqual(len(dist), 55)
        self.assertEqual(len(members), 29)
        self.assertEqual(sum(r['kind'] == 'raw' for r in dist), 29)
        self.assertEqual(sum(r['kind'] == 'clean' for r in dist), 26)
        assets = {r['asset'] for r in dist}
        self.assertEqual(len(assets), 33)
        self.assertEqual(len({r['asset'] for r in dist if r['kind'] == 'clean'}), 26)
        self.assertEqual(len({r['asset'] for r in dist if r['kind'] == 'raw'}), 7)
        for name in ('idn_purr_pdrb_total_2000bounds_candidate_v2.csv',
                     'idn_purr_pdrb_total_2000bounds_candidate_v2.parquet',
                     'us_bea_cagdp1_admin_gdp_total.csv',
                     'us_bea_cagdp1_admin_gdp_total.parquet',
                     'ke_knbs_county_gcp_total.csv',
                     'ke_knbs_county_gcp_total.parquet',
                     'ke_knbs_county_gcp_activities_2017.csv',
                     'ke_knbs_county_gcp_activities_2017.parquet'):
            self.assertIn(name, assets)
        self.assertNotIn('idn_purr_pdrb_total_2000bounds_candidate.csv', assets)
        self.assertNotIn('idn_purr_pdrb_total_2000bounds_candidate.parquet', assets)
        text = (REPO / 'docs' / 'downloads.md').read_text(encoding='utf-8')
        self.assertIn('gh release download v0.2.0 --repo ruiduobao/Global-RDB-GDP --dir downloads', text)
        self.assertIn('--verify-only', text)
        self.assertIn('tools/restore.py', text)
        self.assertIn('public', text.lower())
        self.assertNotIn('private repository', text.lower())
        self.assertFalse((REPO / 'LICENSE').exists())
        help_run = subprocess.run([sys.executable, '-I', str(DOWNLOAD), '--help'],
                                  capture_output=True, text=True)
        self.assertEqual(help_run.returncode, 0, help_run.stderr)
        self.assertIn('--tag v0.2.0', help_run.stdout)
        self.assertIn('Public repository examples', help_run.stdout)
        self.assertNotIn('Private repository example', help_run.stdout)
        self.assertNotIn('v0.1.0', help_run.stdout)


class VerificationSafetyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.f = Fixture(tempfile.mkdtemp())
        cls.f.add('01_national/clean/wdi.parquet', b'PAR1-clean', scope='clean')
        cls.f.notes.append(['01_national/clean/wdi.parquet', sha(b'PAR1-clean'), 'test cleaning change'])
        cls.f.add('raw/a.csv', b'a,1\n')
        cls.f.add('raw/nested/b.json', b'{"b":1}\n')
        _, cls.out = cls.f.build()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.f.base, ignore_errors=True)

    def command(self, out=None, extra=None):
        return [sys.executable, '-I', str(DOWNLOAD), '--manifest', str((out or self.out) / 'distribution.csv'),
                '--members', str((out or self.out) / 'members.csv'), '--output', str((out or self.out) / 'assets'), '--verify-only'] + (extra or [])

    def test_tampered_clean_and_archive_member_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'bundle'
            shutil.copytree(self.out, out)
            (out / 'assets' / 'wdi.parquet').write_bytes(b'tampered')
            p = subprocess.run(self.command(out), capture_output=True, cwd=tmp)
            self.assertNotEqual(p.returncode, 0)
            self.assertIn('checksum', p.stderr.decode('utf-8', 'ignore'))
            shutil.copy2(self.out / 'assets' / 'wdi.parquet', out / 'assets' / 'wdi.parquet')
            raw_asset = next(r['asset'] for r in read_rows(out / 'distribution.csv') if r['kind'] == 'raw')
            archive = out / 'assets' / raw_asset
            with zipfile.ZipFile(self.out / 'assets' / raw_asset) as z:
                contents = {n: z.read(n) for n in z.namelist()}
            contents['raw/a.csv'] = b'evil,2\n'
            with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as z:
                for n, data in contents.items():
                    z.writestr(n, data)
            rows = read_rows(out / 'distribution.csv')
            for r in rows:
                if r['asset'] == raw_asset:
                    r['bytes'] = str(archive.stat().st_size)
                    r['sha256'] = sha(archive.read_bytes())
            with (out / 'distribution.csv').open('w', encoding='utf-8', newline='') as f:
                w = csv.DictWriter(f, fieldnames=DIST_FIELDS)
                w.writeheader()
                w.writerows(rows)
            p = subprocess.run(self.command(out), capture_output=True)
            self.assertNotEqual(p.returncode, 0)
            self.assertIn('member checksum', p.stderr.decode('utf-8', 'ignore'))

    def test_members_table_must_match_distribution_provenance(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'copied'
            shutil.copytree(self.out, out)
            members = read_rows(out / 'members.csv')
            self.assertTrue(members)
            members[0]['attribution'] = 'tampered'
            with (out / 'members.csv').open('w', encoding='utf-8', newline='') as f:
                w = csv.DictWriter(f, fieldnames=list(members[0].keys()))
                w.writeheader()
                w.writerows(members)
            p = subprocess.run(self.command(out), capture_output=True, cwd=tmp)
            self.assertNotEqual(p.returncode, 0)
            self.assertIn('provenance differs', p.stderr.decode('utf-8', 'ignore'))

    def test_bad_manifest_and_member_entries_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            out = base / 'bad'
            shutil.copytree(self.out, out)
            rows = read_rows(out / 'distribution.csv')
            with (out / 'distribution.csv').open('w', encoding='utf-8', newline='') as f:
                w = csv.DictWriter(f, fieldnames=DIST_FIELDS)
                w.writeheader()
                w.writerows(rows + [rows[0]])
            self.assertNotEqual(subprocess.run(self.command(out), capture_output=True).returncode, 0)
            # Path-like asset name.
            out2 = base / 'bad2'
            shutil.copytree(self.out, out2)
            rows2 = read_rows(out2 / 'distribution.csv')
            rows2[0]['asset'] = '..' + '/bad'
            with (out2 / 'distribution.csv').open('w', encoding='utf-8', newline='') as f:
                w = csv.DictWriter(f, fieldnames=DIST_FIELDS)
                w.writeheader()
                w.writerows(rows2)
            self.assertNotEqual(subprocess.run(self.command(out2), capture_output=True).returncode, 0)
            # Oversized attachment.
            out3 = base / 'bad3'
            shutil.copytree(self.out, out3)
            rows3 = read_rows(out3 / 'distribution.csv')
            rows3[0]['bytes'] = '1800000000'
            with (out3 / 'distribution.csv').open('w', encoding='utf-8', newline='') as f:
                w = csv.DictWriter(f, fieldnames=DIST_FIELDS)
                w.writeheader()
                w.writerows(rows3)
            self.assertNotEqual(subprocess.run(self.command(out3), capture_output=True).returncode, 0)
            # Duplicate archive member rows.
            out4 = base / 'bad4'
            shutil.copytree(self.out, out4)
            members = read_rows(out4 / 'members.csv')
            if members:
                with (out4 / 'members.csv').open('w', encoding='utf-8', newline='') as f:
                    w = csv.DictWriter(f, fieldnames=list(members[0].keys()))
                    w.writeheader()
                    w.writerows(members + [members[0]])
                self.assertNotEqual(subprocess.run(self.command(out4), capture_output=True).returncode, 0)

    def test_empty_manifest_rejected_and_restore_bad_archive_atomic(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            self.assertNotEqual(subprocess.run(self.command(self.out, ['--asset', 'not-there']), capture_output=True).returncode, 0)
            p = subprocess.run([sys.executable, '-I', str(DOWNLOAD), '--manifest', str(REPO / 'metadata' / 'distribution.csv'),
                                '--output', str(base), '--verify-only'], capture_output=True)
            self.assertNotEqual(p.returncode, 0)
            # Corrupt a member and update archive-level checksum; member-level check still fails before commit.
            out = base / 'out'
            shutil.copytree(self.out, out)
            raw_asset = next(r['asset'] for r in read_rows(out / 'distribution.csv') if r['kind'] == 'raw')
            archive = out / 'assets' / raw_asset
            with zipfile.ZipFile(self.out / 'assets' / raw_asset) as z:
                contents = {n: z.read(n) for n in z.namelist()}
            contents['raw/a.csv'] = b'evil,2\n'
            with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as z:
                for n, data in contents.items():
                    z.writestr(n, data)
            rows = read_rows(out / 'distribution.csv')
            for r in rows:
                if r['asset'] == raw_asset:
                    r['bytes'] = str(archive.stat().st_size)
                    r['sha256'] = sha(archive.read_bytes())
            with (out / 'distribution.csv').open('w', encoding='utf-8', newline='') as f:
                w = csv.DictWriter(f, fieldnames=DIST_FIELDS)
                w.writeheader()
                w.writerows(rows)
            restored = base / 'restored'
            p = subprocess.run([sys.executable, '-I', str(RESTORE), '--archive', str(archive),
                                '--manifest', str(out / 'distribution.csv'), '--members', str(out / 'members.csv'),
                                '--output', str(restored)], capture_output=True, cwd=base)
            self.assertNotEqual(p.returncode, 0)
            self.assertFalse(restored.exists())
            self.assertFalse(any(x.name.startswith('.restore-staging-') for x in base.iterdir()))


if __name__ == '__main__':
    unittest.main()
