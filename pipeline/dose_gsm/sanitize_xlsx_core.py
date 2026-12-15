#!/usr/bin/env python3
"""Sanitize personal creator/editor fields in docProps/core.xml of an XLSX file.

Only the XLSX package part `docProps/core.xml` is rewritten, and only its
`creator` and `lastModifiedBy` elements are removed. Every other ZIP entry is
preserved byte-for-byte after decompression, in the original order. Workbook
XML, worksheets, values, styles, relationships and other document properties
are not changed. Metadata values are never printed or recorded in the report.

Usage:
  python -I -B sanitize_xlsx_core.py --input GSM.xlsx --output GSM_sanitized.xlsx \
    --report GSM_sanitized_report.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CORE_PART = "docProps/core.xml"
TARGET_LOCALS = {"creator", "lastModifiedBy"}
TARGET_RE = re.compile(
    rb"<(?P<name>(?:[A-Za-z_][\w.-]*:)?(?:creator|lastModifiedBy))"
    rb"(?:\s[^<>]*?)?(?:/>|>.*?</(?P=name)\s*>)",
    re.DOTALL,
)


def sha256sum(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _is_target(element: ET.Element) -> bool:
    return _local_name(element.tag) in TARGET_LOCALS


def _skeleton(element: ET.Element) -> tuple:
    children = tuple(_skeleton(child) for child in element if not _is_target(child))
    return (element.tag, tuple(sorted(element.attrib.items())), (element.text or "").strip(), children)


def _target_counts(root: ET.Element) -> dict[str, int]:
    counts = {name: 0 for name in sorted(TARGET_LOCALS)}
    for element in root.iter():
        if _is_target(element):
            counts[_local_name(element.tag)] += 1
    return counts


def sanitize_core_xml(data: bytes) -> tuple[bytes, dict]:
    """Return sanitized core.xml bytes and a value-free audit dictionary."""
    original_root = ET.fromstring(data)
    original_counts = _target_counts(original_root)
    matches = list(TARGET_RE.finditer(data))
    found = {name: 0 for name in sorted(TARGET_LOCALS)}
    for match in matches:
        qname = match.group("name").decode("utf-8", "replace")
        local = qname.rsplit(":", 1)[-1]
        if local not in found:
            raise ValueError("unexpected matched element")
        found[local] += 1
    if found != original_counts:
        raise ValueError("target element count mismatch between XML parser and byte-level removal")
    sanitized = TARGET_RE.sub(b"", data)
    new_root = ET.fromstring(sanitized)
    if any(_is_target(element) for element in new_root.iter()):
        raise ValueError("target element still present after sanitization")
    if _skeleton(original_root) != _skeleton(new_root):
        raise ValueError("non-target core properties changed")
    remaining = [_local_name(child.tag) for child in list(new_root)]
    audit = {
        "part": CORE_PART,
        "removed_elements": dict(found),
        "remaining_core_elements": remaining,
        "target_elements_absent": True,
        "non_target_metadata_preserved": True,
    }
    return sanitized, audit


def _copy_info(info: zipfile.ZipInfo) -> zipfile.ZipInfo:
    copied = zipfile.ZipInfo(info.filename, date_time=info.date_time)
    copied.compress_type = info.compress_type
    copied.comment = info.comment
    copied.extra = info.extra
    copied.create_system = info.create_system
    copied.external_attr = info.external_attr
    copied.internal_attr = info.internal_attr
    return copied


def sanitize_workbook(input_path: Path, output_path: Path) -> dict:
    if not input_path.is_file():
        raise FileNotFoundError(f"input workbook not found: {input_path}")
    if input_path.resolve() == output_path.resolve():
        raise ValueError("output path must differ from input path")
    if output_path.exists():
        raise FileExistsError(f"output already exists: {output_path}")
    with zipfile.ZipFile(input_path, "r") as source:
        names = [info.filename for info in source.infolist()]
        if CORE_PART not in names:
            raise ValueError(f"workbook has no {CORE_PART}")
        if len(names) != len(set(names)):
            raise ValueError("workbook contains duplicate ZIP entry names")
        core_data = source.read(CORE_PART)
        sanitized_core, core_audit = sanitize_core_xml(core_data)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(output_path, "x", compression=zipfile.ZIP_DEFLATED) as target:
            target.comment = source.comment
            for info in source.infolist():
                data = source.read(info.filename)
                if info.filename == CORE_PART:
                    data = sanitized_core
                target.writestr(_copy_info(info), data, compress_type=info.compress_type)
    with zipfile.ZipFile(input_path, "r") as source, zipfile.ZipFile(output_path, "r") as target:
        source_infos = source.infolist()
        target_infos = target.infolist()
        order_preserved = [a.filename for a in source_infos] == [b.filename for b in target_infos]
        if not order_preserved:
            raise ValueError("ZIP entry order changed")
        parts = []
        non_core_identical = True
        for old, new in zip(source_infos, target_infos):
            old_data = source.read(old.filename)
            new_data = target.read(new.filename)
            if old.filename == CORE_PART:
                old_skeleton = _skeleton(ET.fromstring(old_data))
                new_root = ET.fromstring(new_data)
                if any(_is_target(e) for e in new_root.iter()) or old_skeleton != _skeleton(new_root):
                    raise ValueError("core.xml verification failed")
                identical = False
                non_target_ok = True
            else:
                if old_data != new_data:
                    non_core_identical = False
                    raise ValueError(f"non-core part changed: {old.filename}")
                identical = True
                non_target_ok = True
            parts.append({
                "name": old.filename,
                "bytes": len(new_data),
                "sha256": hashlib.sha256(new_data).hexdigest(),
                "identical_to_input": identical,
                "non_target_metadata_preserved": non_target_ok,
            })
        integrity_ok = target.testzip() is None
    if not integrity_ok:
        raise ValueError("output ZIP integrity check failed")
    return {
        "input_sha256": sha256sum(input_path),
        "input_bytes": input_path.stat().st_size,
        "output_file": output_path.name,
        "output_sha256": sha256sum(output_path),
        "output_bytes": output_path.stat().st_size,
        "zip_entries": len(parts),
        "entry_order_preserved": order_preserved,
        "non_core_parts_checked": len(parts) - 1,
        "non_core_parts_identical": non_core_identical,
        "core_part": core_audit,
        "zip_integrity_ok": integrity_ok,
        "parts": parts,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    args = parser.parse_args()
    output = args.output.resolve()
    report_path = args.report.resolve()
    for path in (output, report_path):
        if path == REPO or REPO in path.parents:
            raise ValueError("output and report paths must be outside the code repository")
    report = sanitize_workbook(args.input.resolve(), output)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: report[k] for k in [
        "input_sha256", "output_sha256", "output_bytes", "zip_entries",
        "entry_order_preserved", "non_core_parts_identical", "core_part", "zip_integrity_ok",
    ]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
