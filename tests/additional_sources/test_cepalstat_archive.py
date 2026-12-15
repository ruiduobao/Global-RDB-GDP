#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Synthetic archive-layout regression tests for the portable CEPALSTAT cleaner.

All inputs/outputs are created in an isolated temporary directory; no private
paths and no research data are used.
Run with: python -I -B tests/additional_sources/test_cepalstat_archive.py -v
"""
from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
MOD_PATH = REPO_ROOT / "pipeline" / "additional_sources" / "cepalstat_latam_clean.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("cepalstat_portable_test_mod", MOD_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _payload(title, unit, data, *, activity="[B1GQ] Gross domestic product", years=(2018, 2019)):
    return {
        "body": {
            "metadata": {
                "indicator_name": title,
                "unit": unit,
                "note": "",
                "calculation_methodology": "",
            },
            "dimensions": [
                {
                    "name": "Subnational administrative division",
                    "id": "geo",
                    "members": [
                        {"id": 84482, "name": "Country", "parent": 84443},
                        {"id": 84444, "name": "Region A", "parent": 84482},
                    ],
                },
                {
                    "name": "Years__ESTANDAR",
                    "id": "year",
                    "members": [{"id": i + 1, "name": str(y)} for i, y in enumerate(years)],
                },
                {
                    "name": "Economic activity",
                    "id": "act",
                    "members": [{"id": 1, "name": activity}],
                },
            ],
            "data": data,
            "footnotes": [],
        },
        "footer": {"records": len(data)},
    }


def _row(geo, year_idx, value):
    return {"dim_geo": geo, "dim_year": year_idx, "dim_act": 1, "value": value, "notes_ids": ""}


class CepalstatArchiveTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="cepalstat_archive_test_")
        self.root = Path(self._tmp.name) / "archive"
        self.out = Path(self._tmp.name) / "isolated_out"
        self.mod = _load_module()

    def tearDown(self):
        self._tmp.cleanup()

    def _write_indicator(self, iid, item, payload):
        cat_dir = self.root / "manifests"
        cat_dir.mkdir(parents=True, exist_ok=True)
        cat_path = cat_dir / "indicator_catalog.json"
        if cat_path.exists():
            catalog = json.loads(cat_path.read_text(encoding="utf-8"))
        else:
            catalog = {"indicators": []}
        catalog["indicators"].append(item)
        cat_path.write_text(json.dumps(catalog, ensure_ascii=False), encoding="utf-8")
        d = self.root / "downloads" / ("cepalstat_ind_%d" % iid)
        d.mkdir(parents=True, exist_ok=True)
        (d / ("indicator_%d.json" % iid)).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    def _make_archive(self):
        title = ("ECUADOR Total annual gross domestic product (GDP) by economic activity "
                 "at current prices in dollars by sub-national area")
        unit = "Millions of dollars"
        # 4951 vs 4948: 2018 region mismatch must be frozen; country equal stays.
        p4951 = _payload(title, unit, [
            _row(84482, 1, 1000.0), _row(84444, 1, 500.0), _row(84444, 2, 600.0),
        ])
        p4948 = _payload(title, unit, [
            _row(84482, 1, 1000.0), _row(84444, 1, 499.0), _row(84444, 2, 600.0),
        ])
        self._write_indicator(4951, {"indicator_id": 4951, "country_token": "ECUADOR"}, p4951)
        self._write_indicator(4948, {"indicator_id": 4948, "country_token": "ECUADOR"}, p4948)

    def test_archive_config_overrides_and_exclusions(self):
        cfg = self.mod.DEFAULT_ARCHIVE_CONFIG
        self.assertEqual(cfg["root_geo_id"], 84443)
        self.assertEqual(set(int(k) for k in cfg["excluded_indicators"]), {4949, 4950, 4952, 4953})
        self.assertEqual(cfg["conflict_pairs"], [[4951, 4948], [4955, 4954]])
        # 5048 has no country in title and is overridden to PER.
        payload = _payload("Total annual gross domestic product (GDP) at current prices in local currency", "Millions",
                           [])
        c5048 = self.mod.parse_indicator({"indicator_id": 5048, "country_token": "Total"}, payload, cfg)
        self.assertEqual(c5048["iso3"], "PER")
        # 4998 price method override is chained.
        payload2 = _payload("CHILE Total annual gross domestic product at constant prices in dollars", "Millions of dollars", [])
        c4998 = self.mod.parse_indicator({"indicator_id": 4998, "country_token": "CHILE"}, payload2, cfg)
        self.assertEqual(c4998["price_method"], "chained")
        # Native-level special case uses an explicit pair list (JSON-safe).
        self.assertEqual(
            dict((tuple(k), v) for k, v in cfg["native_level_special"]),
            {("ARG", "Ciudad Autónoma de Buenos Aires"): "ciudad autónoma",
             ("BRA", "Distrito Federal"): "distrito federal",
             ("COL", "Bogotá, Distrito Capital"): "distrito capital"},
        )

    def test_archive_layout_build_and_isolation(self):
        self._make_archive()
        summary = self.mod.build_all(self.root, out_root=self.out, layout="archive")
        self.assertEqual(summary["layout"], "archive")
        self.assertEqual(summary["clean_rows"], 5)
        self.assertEqual(summary["auxiliary_rows"], 0)
        self.assertEqual(summary["frozen_rows"], 1)
        clean = pd.read_parquet(self.out / "clean" / "cepalstat_latam_subnational_gdp_1992_latest.parquet")
        frozen = pd.read_parquet(self.out / "auxiliary" / "qa_ecuador_4951_4955_frozen_conflicts.parquet")
        self.assertEqual(list(clean.columns), self.mod.ALL_COLUMNS)
        self.assertEqual(list(frozen.columns), self.mod.ALL_COLUMNS + ["freeze_reason", "verified_against_indicator", "expected_value"])
        self.assertEqual(len(clean), 5)
        self.assertEqual(len(frozen), 1)
        fr = frozen.iloc[0]
        self.assertEqual(fr["indicator_id"], 4951)
        self.assertEqual(fr["geo_id"], "84444")
        self.assertEqual(fr["year"], 2018)
        self.assertEqual(fr["freeze_reason"], "2018_value_mismatch_vs_4948")
        self.assertEqual(fr["status"], "frozen_conflict_unusable")
        self.assertEqual(fr["quality_flag"], "frozen_base_year_conflict")
        self.assertEqual(fr["expected_value"], 499.0)
        self.assertEqual(fr["quality_note"], "2018 4951 value differs from 4948 for the same geography and sector; frozen as a base-year conflict.")
        # Frozen 2018 region is removed; 2019 region and 2018 country stay.
        self.assertTrue(clean[(clean.indicator_id == 4951) & (clean.geo_id == "84444") & (clean.year == 2018)].empty)
        self.assertEqual(len(clean[(clean.indicator_id == 4951) & (clean.geo_id == "84444") & (clean.year == 2019)]), 1)
        # Archive outputs were written only to the isolated out-root.
        self.assertFalse((self.root / "clean").exists())
        self.assertFalse((self.root / "auxiliary").exists())

    def test_archive_layout_requires_isolated_out_root(self):
        self._make_archive()
        with self.assertRaisesRegex(ValueError, "requires an explicit isolated --out-root"):
            self.mod.build_all(self.root, layout="archive")
        with self.assertRaisesRegex(ValueError, "outside the source root"):
            self.mod.build_all(self.root, out_root=self.root / "nested", layout="archive")
        # Existing output targets are not overwritten.
        self.mod.build_all(self.root, out_root=self.out, layout="archive")
        with self.assertRaises(FileExistsError):
            self.mod.build_all(self.root, out_root=self.out, layout="archive")

    def test_country_native_label_is_pais(self):
        title = "CHILE Total annual gross domestic product (GDP) at current prices in local currency"
        payload = _payload(title, "Millions", [_row(84482, 1, 10.0)])
        item = {"indicator_id": 101, "country_token": "CHILE"}
        cfg = self.mod.parse_indicator(item, payload, self.mod.DEFAULT_ARCHIVE_CONFIG)
        main, aux = self.mod.build_indicator_frame(cfg, payload, self.mod.DEFAULT_ARCHIVE_CONFIG, root_geo_id=84443)
        self.assertEqual(len(main), 1)
        self.assertEqual(main.iloc[0]["native_level"], "país")
        self.assertTrue(aux.empty)


if __name__ == "__main__":
    unittest.main(verbosity=2)
