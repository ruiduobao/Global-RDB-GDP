"""Positive and negative tests for the amount-free coverage flag export.

All tests use synthetic fixtures and temporary output directories; they do not
read local research inputs or any locally generated distribution artifact.
"""
from __future__ import annotations

import csv
import hashlib
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "pipeline" / "coverage_export" / "build_coverage_export.py"
DOC = REPO / "docs" / "coverage-export.md"


def load_module():
    spec = importlib.util.spec_from_file_location("_coverage_export", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mod = load_module()


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_csv(path: Path):
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        return list(reader), list(reader.fieldnames or [])


SYNTH_SOURCE_COLUMNS = [
    "entity_key", "iso3", "name_en", "year", "level",
    "有任意值", "严格统计或汇编GDP总额", "完整三行业_统计",
    "完整三行业_含可追溯派生", "仅模型或人均", "无记录",
    "统计GDP+仅其他核算", "有派生GDP总额", "有混合GDP总额",
    "有估计或模型GDP总额", "有预测GDP总额", "缺失/覆盖状态",
    "有统计GVA总额", "有统计或明确派生/混合GVA总额",
    "有统计或明确派生/混合行业金额", "GVA总额支撑来源", "行业金额支撑来源",
]


def synthetic_rows():
    rows = []
    for i in range(223):
        entity_key = f"E{i:03d}"
        for year in range(1992, 2027):
            for level in range(4):
                row = {col: "" for col in SYNTH_SOURCE_COLUMNS}
                for col in mod.SOURCE_BOOLEAN_COLUMNS:
                    row[col] = "否"
                row.update({
                    "entity_key": entity_key,
                    "iso3": entity_key,
                    "name_en": "Synthetic",
                    "year": str(year),
                    "level": str(level),
                    "有任意值": "否",
                    "无记录": "是",
                    "缺失/覆盖状态": "无记录(0-3级)",
                })
                rows.append(row)
    return rows


def set_flags(row, true_names, status):
    for source_column in mod.SOURCE_BOOLEAN_COLUMNS:
        row[source_column] = "否"
    source_for = {name: source for name, source in mod.BOOLEAN_FIELDS}
    for name in true_names:
        row[source_for[name]] = "是"
    row["缺失/覆盖状态"] = status


def exercise_status_paths(rows):
    cases = [
        (
            {"any_record", "statistical_gdp_total", "complete_three_sector_statistical",
             "complete_three_sector_statistical_or_derived",
             "statistical_gva_total", "statistical_or_derived_mixed_gva_total",
             "statistical_or_derived_mixed_sector_amount"},
            "有统计GDP+统计完整三行业",
            "statistical_gdp_and_complete_sector_triplet_statistical",
        ),
        (
            {"any_record", "model_or_per_capita_only"},
            "仅模型或人均",
            "model_or_per_capita_only",
        ),
        (
            {"any_record", "statistical_gdp_total", "statistical_gdp_other_accounting_only"},
            "有统计GDP但无完整三行业",
            "statistical_gdp_without_complete_sector_triplet",
        ),
        (
            {"any_record", "statistical_gva_total", "statistical_or_derived_mixed_gva_total"},
            "有统计GVA总额但无GDP/完整三行业",
            "statistical_gva_total_without_gdp_or_complete_sector_triplet",
        ),
        (
            {"any_record", "statistical_or_derived_mixed_gva_total"},
            "有明确派生或混合GVA总额但无GDP/完整三行业",
            "derived_or_mixed_gva_total_without_gdp_or_complete_sector_triplet",
        ),
        (
            {"any_record", "statistical_or_derived_mixed_sector_amount"},
            "有行业金额支撑但无GDP/完整三行业",
            "sector_amount_support_without_gdp_or_complete_sector_triplet",
        ),
        (
            {"any_record", "forecast_gdp_total", "estimated_or_model_gdp_total",
             "model_or_per_capita_only"},
            "仅模型或人均",
            "model_or_per_capita_only",
        ),
        (
            {"any_record", "mixed_gdp_total"},
            "有其他金额/非金额",
            "other_amount_or_non_amount",
        ),
        (
            {"any_record", "statistical_gdp_total",
             "complete_three_sector_statistical_or_derived"},
            "有统计GDP+含派生完整三行业",
            "statistical_gdp_and_complete_sector_triplet_including_derived",
        ),
    ]
    for row, (true_names, source_status, _expected) in zip(rows, cases):
        set_flags(row, true_names, source_status)


def write_fixture(path: Path, *, mutate_rows=None, drop_column=None, encoding="utf-8-sig"):
    rows = synthetic_rows()
    if mutate_rows is not None:
        mutate_rows(rows)
    columns = [col for col in SYNTH_SOURCE_COLUMNS if col != drop_column]
    with path.open("w", encoding=encoding, newline="") as f:
        writer = csv.DictWriter(
            f, fieldnames=columns, lineterminator="\n", extrasaction="ignore"
        )
        writer.writeheader()
        writer.writerows(rows)
    return path


# ---------------------------------------------------------------------------
# Positive tests
# ---------------------------------------------------------------------------

def test_positive_full_lattice_transform_matches_synthetic_source(tmp_path):
    source = write_fixture(tmp_path / "source.csv", mutate_rows=exercise_status_paths)
    out_dir = tmp_path / "out"
    manifest = mod.build_export(source, out_dir)

    assert manifest["output"]["rows"] == 31220
    assert manifest["dimensions"] == {
        "entity_count": 223,
        "year_min": 1992,
        "year_max": 2026,
        "year_count": 35,
        "levels": [0, 1, 2, 3],
        "expected_entity_year_level_cells": 31220,
        "actual_entity_year_level_cells": 31220,
    }
    assert (out_dir / mod.EXPORT_FILENAME).exists()
    assert (out_dir / mod.DICTIONARY_FILENAME).exists()
    assert (out_dir / mod.MANIFEST_FILENAME).exists()

    source_rows, _ = read_csv(source)
    out_rows, out_fields = read_csv(out_dir / mod.EXPORT_FILENAME)
    assert out_fields == list(mod.OUTPUT_COLUMNS)
    assert len(source_rows) == len(out_rows) == 31220

    source_by_key = {
        (r["entity_key"], int(r["year"]), int(r["level"])): r for r in source_rows
    }
    out_by_key = {
        (r["entity_key"], int(r["year"]), int(r["level"])): r for r in out_rows
    }
    assert len(source_by_key) == len(out_by_key) == 31220
    assert set(source_by_key) == set(out_by_key)

    for key, source_row in source_by_key.items():
        out_row = out_by_key[key]
        for out_name, source_column in mod.BOOLEAN_FIELDS:
            expected = "true" if source_row[source_column] == "是" else "false"
            assert out_row[out_name] == expected, (key, out_name)
        assert out_row["coverage_status"] == mod.STATUS_EN[source_row["缺失/覆盖状态"]], key

    assert len({r["entity_key"] for r in out_rows}) == 223
    assert {int(r["year"]) for r in out_rows} == set(range(1992, 2027))
    assert {int(r["level"]) for r in out_rows} == {0, 1, 2, 3}

    # The first nine synthetic cells exercise the documented status paths.
    expected_first = [
        ("E000", "1992", "0", "statistical_gdp_and_complete_sector_triplet_statistical"),
        ("E000", "1992", "1", "model_or_per_capita_only"),
        ("E000", "1992", "2", "statistical_gdp_without_complete_sector_triplet"),
        ("E000", "1992", "3", "statistical_gva_total_without_gdp_or_complete_sector_triplet"),
        ("E000", "1993", "0", "derived_or_mixed_gva_total_without_gdp_or_complete_sector_triplet"),
        ("E000", "1993", "1", "sector_amount_support_without_gdp_or_complete_sector_triplet"),
        ("E000", "1993", "2", "model_or_per_capita_only"),
        ("E000", "1993", "3", "other_amount_or_non_amount"),
        ("E000", "1994", "0", "statistical_gdp_and_complete_sector_triplet_including_derived"),
    ]
    for entity_key, year, level, status in expected_first:
        row = out_by_key[(entity_key, int(year), int(level))]
        assert row["coverage_status"] == status

    assert manifest["source"]["sha256"] == sha256_file(source)
    assert manifest["output"]["sha256"] == sha256_file(out_dir / mod.EXPORT_FILENAME)
    assert manifest["dictionary"]["sha256"] == sha256_file(out_dir / mod.DICTIONARY_FILENAME)
    assert manifest["source"]["path"] == "source.csv"
    for out_name in mod.BOOLEAN_NAMES:
        assert sum(manifest["flag_counts"][out_name].values()) == 31220


def test_positive_schema_is_english_flags_only_and_excludes_names_amounts(tmp_path):
    source = write_fixture(tmp_path / "source.csv")
    out_dir = tmp_path / "out"
    mod.build_export(source, out_dir)
    out_rows, fields = read_csv(out_dir / mod.EXPORT_FILENAME)
    assert fields == list(mod.OUTPUT_COLUMNS)
    assert len(out_rows) == 31220

    forbidden = {
        "iso3", "name_en", "geo_name", "geo_id",
        "value", "amount", "gdp_value", "gva_value",
        "GVA总额支撑来源", "行业金额支撑来源",
        "table_id", "clean_table", "rows", "year_min", "measures", "statuses",
        "zero_value_rows", "negative_value_rows",
    }
    assert not (set(fields) & forbidden)
    status_values = set(mod.STATUS_EN.values())
    for row in out_rows:
        assert row["coverage_status"] in status_values
        for name in mod.BOOLEAN_NAMES:
            assert row[name] in {"true", "false"}

    dict_rows, dict_fields = read_csv(out_dir / mod.DICTIONARY_FILENAME)
    assert dict_fields == ["field_name", "data_type", "allowed_values", "source_field", "description"]
    assert [r["field_name"] for r in dict_rows] == list(mod.OUTPUT_COLUMNS)
    for row in dict_rows:
        assert row["description"].strip()
        assert row["source_field"].strip()


def test_positive_rebuild_is_deterministic(tmp_path):
    source = write_fixture(tmp_path / "source.csv")
    out1 = tmp_path / "out1"
    out2 = tmp_path / "out2"
    manifest1 = mod.build_export(source, out1)
    manifest2 = mod.build_export(source, out2)
    assert manifest1 == manifest2
    for name in (mod.EXPORT_FILENAME, mod.DICTIONARY_FILENAME, mod.MANIFEST_FILENAME):
        assert (out1 / name).read_bytes() == (out2 / name).read_bytes()


def test_positive_manifest_scope_rights_and_reference_fields(tmp_path):
    source = write_fixture(tmp_path / "source.csv")
    out_dir = tmp_path / "out"
    manifest = mod.build_export(source, out_dir)
    scope = manifest["scope_statement"].lower()
    assert "project-level" in scope
    assert "entire internal research library" in scope
    assert "not a downloadable subset" in scope
    assert "complete jurisdiction census" in scope
    assert "no monetary values" in scope
    assert "entity names" in scope
    assert "geographic dictionaries" in scope

    refs = manifest["related_references"]
    assert refs["source_table_coverage_summary"] == "Global-RDB-GDP/metadata/coverage.csv"
    assert "not duplicated" in refs["note"].lower()
    assert "distribution.csv" in refs["distribution_manifest"]
    assert "currently" not in refs["distribution_manifest"].lower()

    rights = manifest["rights"]
    assert "no unified project license" in rights["license_status"].lower()
    assert "no external license" in rights["license_status"].lower()
    registration = rights["registration"]
    assert registration["scope"] == "project_generated_material"
    assert registration["source_id"] == "PROJECT_COVERAGE_FLAGS"
    assert registration["decision"] == "allow"
    assert registration["external_license"] == "none"
    assert registration["unified_project_license"] == "not selected"
    assert "third-party" in rights["third_party_terms"].lower()
    assert "not a third-party data licence grant" in rights["third_party_terms"].lower()
    assert "project_generated_material" in rights["redistribution_status"]
    assert "distribution.csv" in rights["redistribution_status"]
    assert "no website" in rights["website"].lower()

    limitations = " ".join(manifest["limitations"]).lower()
    assert "entire research library" in limitations
    assert "downloadable subset" in limitations
    assert "distribution.csv" in limitations


def test_positive_docs_scope_rights_and_no_snapshot_claim():
    text = DOC.read_text(encoding="utf-8").lower()
    assert "entire internal research library" in text
    assert "github-downloadable subset" in text
    assert "complete jurisdiction" in text
    assert "no unified project licence" in text
    assert "project_generated_material" in text
    assert "project_coverage_flags" in text
    assert "third-party" in text
    assert "metadata/coverage.csv" in text
    assert "no website" in text
    assert "metadata/distribution.csv" in text


# ---------------------------------------------------------------------------
# Negative tests
# ---------------------------------------------------------------------------

def assert_build_rejected(source_path: Path, tmp_path: Path, match: str):
    out_dir = tmp_path / "out"
    with pytest.raises(mod.ExportError, match=match):
        mod.build_export(source_path, out_dir)
    assert not (out_dir / mod.EXPORT_FILENAME).exists()
    assert not (out_dir / mod.DICTIONARY_FILENAME).exists()
    assert not (out_dir / mod.MANIFEST_FILENAME).exists()


def test_negative_missing_required_column(tmp_path):
    source = write_fixture(tmp_path / "source.csv", drop_column="有统计GVA总额")
    assert_build_rejected(source, tmp_path, "missing required columns")


def test_negative_duplicate_or_missing_cell(tmp_path):
    def duplicate(rows):
        rows[1] = dict(rows[0])

    source = write_fixture(tmp_path / "source.csv", mutate_rows=duplicate)
    assert_build_rejected(source, tmp_path, "duplicate entity_key/year/level")

    def drop_one(rows):
        rows.pop()

    source2 = write_fixture(tmp_path / "source2.csv", mutate_rows=drop_one)
    assert_build_rejected(source2, tmp_path, "row count 31219")


def test_negative_invalid_boolean(tmp_path):
    def bad_bool(rows):
        rows[0]["有任意值"] = "maybe"

    source = write_fixture(tmp_path / "source.csv", mutate_rows=bad_bool)
    assert_build_rejected(source, tmp_path, "must be '是' or '否'")


def test_negative_unknown_status(tmp_path):
    def bad_status(rows):
        rows[0]["缺失/覆盖状态"] = "未知状态"

    source = write_fixture(tmp_path / "source.csv", mutate_rows=bad_status)
    assert_build_rejected(source, tmp_path, "unknown source coverage status")


def test_negative_status_flag_mismatch(tmp_path):
    def mismatch(rows):
        rows[0]["缺失/覆盖状态"] = "仅模型或人均"

    source = write_fixture(tmp_path / "source.csv", mutate_rows=mismatch)
    assert_build_rejected(source, tmp_path, "disagrees with boolean flags")


def test_negative_boolean_invariant_violation(tmp_path):
    def overlap(rows):
        rows[0]["有任意值"] = "是"

    source = write_fixture(tmp_path / "source.csv", mutate_rows=overlap)
    assert_build_rejected(source, tmp_path, "no_record must be the complement of any_record")


def test_negative_year_level_out_of_range(tmp_path):
    def bad_year(rows):
        rows[0]["year"] = "1991"

    source = write_fixture(tmp_path / "source.csv", mutate_rows=bad_year)
    assert_build_rejected(source, tmp_path, "outside 1992-2026")

    def bad_level(rows):
        rows[0]["level"] = "4"

    source2 = write_fixture(tmp_path / "source2.csv", mutate_rows=bad_level)
    assert_build_rejected(source2, tmp_path, "outside 0-3")


def test_negative_expected_source_hash_mismatch(tmp_path):
    source = write_fixture(tmp_path / "source.csv")
    out_dir = tmp_path / "out"
    with pytest.raises(mod.ExportError, match="expected"):
        mod.build_export(source, out_dir, expected_source_sha256="0" * 64)
    assert not out_dir.exists()


def test_negative_missing_source_file(tmp_path):
    missing = tmp_path / "missing.csv"
    out_dir = tmp_path / "out"
    with pytest.raises(mod.ExportError, match="source file not found"):
        mod.build_export(missing, out_dir)
    assert not out_dir.exists()


def test_negative_cli_requires_explicit_source_and_out_dir():
    result = subprocess.run(
        [sys.executable, "-I", "-B", str(SCRIPT)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert result.returncode == 2
    assert "--source" in result.stderr
    assert "--out-dir" in result.stderr


def test_negative_cli_rejects_bad_source_without_writing_outputs(tmp_path):
    def bad_bool(rows):
        rows[0]["有任意值"] = "yes"

    source = write_fixture(tmp_path / "source.csv", mutate_rows=bad_bool)
    out_dir = tmp_path / "out"
    result = subprocess.run(
        [
            sys.executable, "-I", "-B", str(SCRIPT),
            "--source", str(source),
            "--out-dir", str(out_dir),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert result.returncode == 2
    assert "ERROR:" in result.stderr
    assert not out_dir.exists()


# ---------------------------------------------------------------------------
# Substantive negative tests: grid, conflicts, status mutual exclusion
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "true_names,match",
    [
        pytest.param(set(), "no_record must be the complement of any_record", id="no_record_any_both_false"),
        pytest.param(
            {"no_record", "any_record"}, "no_record must be the complement of any_record",
            id="no_record_any_both_true",
        ),
        pytest.param(
            {"no_record", "statistical_gdp_total"},
            "no_record cannot coexist with other positive flags",
            id="no_record_with_other_flag",
        ),
        pytest.param(
            {"any_record", "statistical_gdp_other_accounting_only"},
            "statistical_gdp_other_accounting_only requires statistical_gdp_total",
            id="other_accounting_without_gdp_total",
        ),
        pytest.param(
            {"any_record", "statistical_gdp_total", "statistical_gdp_other_accounting_only",
             "complete_three_sector_statistical", "complete_three_sector_statistical_or_derived"},
            "requires statistical_gdp_total and excludes complete_three_sector_statistical_or_derived",
            id="other_accounting_with_complete_triplet",
        ),
        pytest.param(
            {"any_record", "statistical_gva_total"},
            "statistical_gva_total requires statistical_or_derived_mixed_gva_total",
            id="gva_stat_without_support",
        ),
        pytest.param(
            {"any_record", "complete_three_sector_statistical"},
            "complete_three_sector_statistical requires complete_three_sector_statistical_or_derived",
            id="complete_stat_without_derived",
        ),
        pytest.param(
            {"any_record", "model_or_per_capita_only", "statistical_gdp_total"},
            "model_or_per_capita_only cannot coexist",
            id="model_only_with_stat_gdp",
        ),
        pytest.param(
            {"any_record", "model_or_per_capita_only", "complete_three_sector_statistical",
             "complete_three_sector_statistical_or_derived"},
            "model_or_per_capita_only cannot coexist",
            id="model_only_with_complete_triplet",
        ),
        pytest.param(
            {"any_record", "model_or_per_capita_only", "statistical_gva_total",
             "statistical_or_derived_mixed_gva_total"},
            "model_or_per_capita_only cannot coexist",
            id="model_only_with_gva",
        ),
        pytest.param(
            {"any_record", "model_or_per_capita_only", "statistical_or_derived_mixed_sector_amount"},
            "model_or_per_capita_only cannot coexist",
            id="model_only_with_sector_amount",
        ),
    ],
)
def test_negative_boolean_conflicts(tmp_path, true_names, match):
    def conflict(rows):
        set_flags(rows[0], true_names, "无记录(0-3级)")

    source = write_fixture(tmp_path / "source.csv", mutate_rows=conflict)
    assert_build_rejected(source, tmp_path, match)


@pytest.mark.parametrize(
    "true_names,source_status",
    [
        pytest.param({"no_record"}, "仅模型或人均", id="no_record_status_says_model"),
        pytest.param(
            {"any_record", "model_or_per_capita_only"},
            "有统计GDP但无完整三行业",
            id="model_only_status_says_gdp",
        ),
        pytest.param(
            {"any_record", "statistical_gdp_total", "complete_three_sector_statistical",
             "complete_three_sector_statistical_or_derived"},
            "仅模型或人均",
            id="complete_stat_status_says_model",
        ),
        pytest.param(
            {"any_record", "statistical_gdp_total", "complete_three_sector_statistical_or_derived"},
            "有统计GDP+统计完整三行业",
            id="derived_complete_status_says_stat_only",
        ),
        pytest.param(
            {"any_record", "statistical_gva_total", "statistical_or_derived_mixed_gva_total"},
            "有明确派生或混合GVA总额但无GDP/完整三行业",
            id="stat_gva_status_says_derived_gva",
        ),
        pytest.param(
            {"any_record", "statistical_or_derived_mixed_sector_amount"},
            "仅模型或人均",
            id="sector_support_status_says_model",
        ),
        pytest.param({"any_record"}, "无记录(0-3级)", id="other_status_says_no_record"),
    ],
)
def test_negative_status_flag_mutual_exclusion(tmp_path, true_names, source_status):
    def mismatch(rows):
        set_flags(rows[0], true_names, source_status)

    source = write_fixture(tmp_path / "source.csv", mutate_rows=mismatch)
    assert_build_rejected(source, tmp_path, "disagrees with boolean flags")


def test_negative_same_row_count_relabel_to_duplicate_cell(tmp_path):
    # Same 31,220 rows, but one entity-year-level cell is relabelled onto an
    # existing cell: total row count is unchanged while the grid is broken.
    def relabel(rows):
        rows[0]["entity_key"] = "E001"
        rows[0]["year"] = "1992"
        rows[0]["level"] = "0"

    source = write_fixture(tmp_path / "source.csv", mutate_rows=relabel)
    assert_build_rejected(source, tmp_path, "duplicate entity_key/year/level")


def test_negative_same_row_count_new_entity_breaks_grid(tmp_path):
    def new_entity(rows):
        rows[0]["entity_key"] = "E999"

    source = write_fixture(tmp_path / "source.csv", mutate_rows=new_entity)
    assert_build_rejected(source, tmp_path, "entity_key count 224")


def test_negative_same_row_count_entity_year_permutation_rejected_by_hash(tmp_path):
    base = write_fixture(tmp_path / "base.csv")
    expected = sha256_file(base)

    def swap_entity(rows):
        # Swapping two entity labels preserves 31,220 rows and a full Cartesian
        # grid, but changes the identity of the source cells; the pinned source
        # hash rejects this same-total permutation.
        first = rows[0]
        other = rows[140]  # E001, 1992, level 0
        assert first["entity_key"] == "E000" and first["year"] == "1992" and first["level"] == "0"
        assert other["entity_key"] == "E001" and other["year"] == "1992" and other["level"] == "0"
        first["entity_key"], other["entity_key"] = other["entity_key"], first["entity_key"]

    swapped = write_fixture(tmp_path / "swapped.csv", mutate_rows=swap_entity)
    out_dir = tmp_path / "out"
    with pytest.raises(mod.ExportError, match="expected"):
        mod.build_export(swapped, out_dir, expected_source_sha256=expected)
    assert not out_dir.exists()


def test_negative_empty_entity_key(tmp_path):
    def empty_key(rows):
        rows[0]["entity_key"] = "   "

    source = write_fixture(tmp_path / "source.csv", mutate_rows=empty_key)
    assert_build_rejected(source, tmp_path, "empty entity_key")
