#!/usr/bin/env python3
"""Offline technical content screening. Findings contain codes only, never matched values."""
import re
import zipfile
from io import BytesIO
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree as ET

TEXT_SUFFIXES = {'.csv', '.tsv', '.json', '.jsonl', '.txt'}
XLSX_SUFFIXES = {'.xlsx', '.xlsm'}
MAX_ENTRIES = 20000
MAX_ENTRY_BYTES = 64 * 1024 * 1024
MAX_TOTAL_BYTES = 512 * 1024 * 1024
MAX_RATIO = 250

SECRET_PATTERNS = [
    ('secret-private-key', re.compile(r'-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----', re.I)),
    ('secret-credential-assignment', re.compile(r'''(?i)\b(?:api[_-]?key|secret(?:[_-]?key)?|access[_-]?token|auth[_-]?token|password|passwd|credential|client[_-]?secret)\b\s*[:=]\s*["']?(?!\s*(?:none|null|false|true|example|placeholder|your[_-]|<|\$\{|\*{3,}|x{3,}|changeme|test[_-]?value)\b)[A-Za-z0-9_./+\-=]{8,}''')),
    ('secret-cloud-key', re.compile(r'\b(?:AKIA|ASIA)[A-Z0-9]{16}\b')),
    ('secret-token-pattern', re.compile(r'\b(?:ghp|github_pat|sk_live|xox[baprs])[_-][A-Za-z0-9_-]{12,}\b')),
]
_ENV_PROFILE = '%' + 'USER' + 'PROFILE%'
_ENV_APPDATA = '%' + 'APPDATA%'
_FILE_URI = 'file:' + '///'
PATH_PATTERNS = [
    ('path:absolute', re.compile(r'(?i)(?<![A-Za-z0-9+.-])[A-Z]:[\\/]|' + _ENV_PROFILE + '|' + _ENV_APPDATA + r'|/(?:Users|home|root|private|mnt|media|var/folders)/|' + _FILE_URI + r'|\\\\\?\\')),
    ('path:unc', re.compile(r'\\\\[A-Za-z0-9_.-]+\\[A-Za-z0-9_.$-]+')),
]
EMAIL = re.compile(r'(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b')
ID_CARD = re.compile(r'(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)')
PHONE_PATTERNS = [
    re.compile(r'(?<![\d.])(?:(?:\+86[-\s]?)?1[3-9]\d(?:[-\s]\d{4}){2}|(?:\+86[-\s]?)1[3-9]\d{9})(?!\d)'),
    re.compile(r'(?i)(?:phone|mobile|tel|telephone|手机|电话|联系电话)\s*[:：=]?\s*(?:\+86[-\s]?)?1[3-9]\d{9}(?!\d)'),
    re.compile(r'(?<!\d)0\d{2,3}-\d{7,8}(?!\d)'),
]
PRIVATE_IP = re.compile(r'(?<![\d.])(?:10(?:\.\d{1,3}){3}|192\.168(?:\.\d{1,3}){2}|172\.(?:1[6-9]|2\d|3[01])(?:\.\d{1,3}){2})(?![\d.])')


def _resident_id_ok(value):
    weights = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 5, 8, 4, 2)
    checks = '10X98765432'
    return checks[sum(int(n) * w for n, w in zip(value[:17], weights)) % 11] == value[-1].upper()


def scan_text(text, add):
    for code, pattern in SECRET_PATTERNS + PATH_PATTERNS:
        if pattern.search(text):
            add(code)
    if EMAIL.search(text):
        add('pii:email')
    if any(pattern.search(text) for pattern in PHONE_PATTERNS):
        add('pii:phone')
    if PRIVATE_IP.search(text):
        add('pii:private-ip')
    for match in ID_CARD.finditer(text):
        if _resident_id_ok(match.group()):
            add('pii:resident-id')


def _decode_xml(data):
    if data.startswith((b'\xff\xfe', b'\xfe\xff')):
        return data.decode('utf-16')
    return data.decode('utf-8-sig')


def _safe_member_name(name):
    if not name or '\\' in name or name.startswith('/') or re.match(r'^[A-Za-z]:', name):
        return False
    if any(part in ('', '.', '..') for part in name.split('/')):
        return False
    return not any(ord(c) < 32 for c in name)


def review_xlsx(path):
    found = set()
    def add(code): found.add(code)
    try:
        with zipfile.ZipFile(path) as z:
            infos = z.infolist()
            names = [i.filename for i in infos]
            if not infos or len(infos) > MAX_ENTRIES:
                add('xlsx:archive-entry-limit'); return sorted(found)
            declared = sum(max(0, i.file_size) for i in infos)
            if declared > MAX_TOTAL_BYTES:
                add('xlsx:archive-expanded-limit'); return sorted(found)
            folded = set()
            for info in infos:
                name = info.filename
                key = name.casefold()
                if not _safe_member_name(name):
                    add('xlsx:unsafe-member-path')
                if key in folded:
                    add('xlsx:duplicate-member')
                folded.add(key)
                if info.flag_bits & 0x1:
                    add('xlsx:encrypted-entry')
                if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                    add('xlsx:unsupported-compression')
                if info.file_size > MAX_ENTRY_BYTES:
                    add('xlsx:entry-too-large')
                if info.compress_size and info.file_size > 32 * 1024 * 1024 and info.file_size / info.compress_size > MAX_RATIO:
                    add('xlsx:compression-ratio')
            lower = {n.casefold() for n in names}
            if '[content_types].xml' not in lower or not any(n in ('xl/workbook.xml', 'xl/workbook.bin') for n in lower):
                add('xlsx:not-ooxml')
            for name in lower:
                if any(x in name for x in ('vbaproject', 'macrosheet', '/macros/', 'xl/macrosheets/', 'xl/workbook.bin')):
                    add('xlsx:macro')
                if name.startswith('xl/externallinks/') or name.startswith('xl/connections') or name.startswith('xl/querytables/'):
                    add('xlsx:external-link')
                if name.startswith('xl/embeddings/') or name.startswith('xl/activex/') or name.startswith('xl/media/'):
                    add('xlsx:embedded-object-media')
                if name.startswith('xl/persons/'):
                    add('xlsx:personal-metadata')
                if name.startswith('xl/customxml/') or name.startswith('customxml/'):
                    add('xlsx:custom-xml')
                if name.startswith('xl/printersettings/') or (name.startswith('xl/') and name.endswith('.bin')):
                    add('xlsx:opaque-binary')
                if name.startswith('xl/comments') or name.startswith('xl/threadedcomments/'):
                    add('xlsx:comments-review')
            total = 0
            for info in infos:
                if info.is_dir():
                    continue
                with z.open(info) as member:
                    data = member.read(MAX_ENTRY_BYTES + 1)
                total += len(data)
                if len(data) > MAX_ENTRY_BYTES or total > MAX_TOTAL_BYTES:
                    add('xlsx:archive-expanded-limit'); break
                name = info.filename
                low = name.casefold()
                if low.endswith(('.xml', '.rels', '.vml')):
                    has_dtd = b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper()
                    if has_dtd:
                        add('xlsx:xml-dtd')
                    try:
                        raw_text = _decode_xml(data)
                        scan_text(raw_text, add)
                        if not has_dtd and '<' in raw_text:
                            for event, elem in ET.iterparse(BytesIO(data), events=('start', 'end')):
                                tag = elem.tag.rsplit('}', 1)[-1].casefold()
                                if event == 'start':
                                    for value in elem.attrib.values(): scan_text(value, add)
                                    if tag == 'relationship':
                                        mode = elem.attrib.get('TargetMode', '').strip().lower()
                                        target = elem.attrib.get('Target', '').strip()
                                        if mode == 'external' or re.match(r'(?i)^(?:https?|file|ftp|mailto):|^\\\\|^//', target):
                                            add('xlsx:external-link')
                                    if tag == 'sheet' and elem.attrib.get('state', '').strip().lower() in ('hidden', 'veryhidden'):
                                        add('xlsx:hidden-sheet')
                                else:
                                    text = elem.text or ''
                                    if text: scan_text(text, add)
                                    if tag in ('creator', 'lastmodifiedby', 'lastprintedby', 'manager', 'author') and text.strip():
                                        add('xlsx:personal-metadata')
                                    if elem.tail: scan_text(elem.tail, add)
                                    elem.clear()
                    except (UnicodeError, ET.ParseError):
                        add('xlsx:xml-malformed')
                elif low.endswith('.bin'):
                    add('xlsx:opaque-binary')
                elif low.endswith('/'):
                    continue
                else:
                    if ('/' + 'media/') in low or ('/' + 'embeddings/') in low or ('/' + 'activex/') in low:
                        add('xlsx:embedded-object-media')
                    else:
                        add('xlsx:opaque-part')
    except (zipfile.BadZipFile, OSError, RuntimeError, ValueError):
        add('xlsx:archive-unreadable')
    except Exception:
        add('xlsx:archive-inspection-failed')
    return sorted(found)


def review_text(path):
    found = set()
    def add(code): found.add(code)
    try:
        with path.open('r', encoding='utf-8-sig') as f:
            carry = ''
            while True:
                chunk = f.read(1024 * 1024)
                if not chunk: break
                text = carry + chunk
                scan_text(text, add)
                carry = text[-512:]
            if carry: scan_text(carry, add)
    except (UnicodeError, OSError):
        add('text:unreadable-or-non-utf8')
    return sorted(found)


def review_file(path, suffix=None):
    suffix = (suffix or Path(path).suffix).lower()
    if suffix in XLSX_SUFFIXES:
        return review_xlsx(path)
    if suffix in TEXT_SUFFIXES:
        return review_text(path)
    return ['content:unsupported-type']
