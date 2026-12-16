# -*- coding: utf-8 -*-
from __future__ import annotations
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("verify_sources", ROOT / "metadata/verify_sources.py")
vs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vs)


def test_source_id_resolution_covers_manifest_aliases_and_members():
    import csv
    with (ROOT / "metadata/sources.csv").open(encoding="utf-8-sig", newline="") as fh:
        sources = list(csv.DictReader(fh))
    ids = {r["source_id"] for r in sources}
    resolution = vs.load_source_resolution()
    aliases = resolution["source_ids"]
    assert set(aliases) == {
        "WDI", "EUROSTAT_NA", "DOSE_GSM_PANEL", "GSM_GDP_V1_0_CSV",
        "PURR_IDN_PDRB_TOTAL", "PROJECT_COVERAGE_FLAGS", "GROUP_CODE",
    }
    assert len(vs.resolve_policy_sources("WDI", sources)) == 17
    assert "WDI_WBC" in vs.resolve_policy_sources("WDI", sources)
    assert vs.resolve_policy_sources("PURR_IDN_PDRB_TOTAL", sources) == ["PURR_IDN_PDRB_2000BOUNDS", "BPS_PDRB_IDN"]
    assert vs.resolve_policy_sources("PROJECT_COVERAGE_FLAGS", sources) == []
    assert vs.resolve_policy_sources("GROUP_CODE", sources) == []
    failures = []
    assert vs.validate_source_resolution(sources, failures) == 7
    assert failures == []


def test_source_resolution_negative_detects_missing_member():
    failures = []
    vs.validate_source_resolution([{"source_id": "OTHER"}], failures)
    checks = {f["check"] for f in failures}
    assert "source_resolution_unknown_member" in checks
