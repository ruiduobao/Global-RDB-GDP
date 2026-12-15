"""Data-free tests for the Eurostat regional transformation."""
import importlib.util
from pathlib import Path
import unittest


path = Path(__file__).resolve().parents[2] / 'pipeline' / 'eurostat_regional' / 'build_clean.py'
spec = importlib.util.spec_from_file_location('regional_build', path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class RegionalTests(unittest.TestCase):
    def test_jsonstat_decodes_values_and_status_only(self):
        payload = {
            'id': ['freq', 'unit', 'geo', 'time'], 'size': [1, 1, 1, 2],
            'dimension': {
                'freq': {'category': {'index': {'A': 0}}},
                'unit': {'category': {'index': {'MIO_EUR': 0}}},
                'geo': {'category': {'index': {'DE': 0}, 'label': {'DE': 'Germany'}}},
                'time': {'category': {'index': {'2000': 0, '2001': 1}}},
            },
            'value': {'0': 12.5}, 'status': {'0': 'p', '1': 'c'},
        }
        raw, info = module.parse_jsonstat(payload, 'nama_10r_3gdp')
        result = module.build_standard(raw, 'nama_10r_3gdp', module.geo_table_from(payload))
        self.assertEqual(info['status_only_cells'], 1)
        self.assertEqual(result['status'].tolist(), ['provisional', 'confidential'])
        self.assertEqual(result['has_value'].tolist(), [True, False])
        self.assertEqual(result['value'].iloc[0], 12.5)

    def test_geo_and_flags(self):
        self.assertEqual(module.classify_geo('DE11', 'Stuttgart')['parent_id'], 'DE1')
        self.assertTrue(module.classify_geo('DEZZZ', 'Extra-Regio')['is_extra_regio'])
        self.assertEqual(module.combine_status(module.status_tokens('e;p')), 'estimated+provisional')

    def test_repository_is_not_a_working_directory(self):
        with self.assertRaises(ValueError):
            module.configure_base(module.REPO / 'data')


if __name__ == '__main__':
    unittest.main()
