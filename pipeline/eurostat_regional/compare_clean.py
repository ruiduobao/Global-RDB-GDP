"""Compare rebuilt Eurostat clean tables against a reference directory.

Usage: python -I compare_clean.py --actual WORK/clean --reference REFERENCE/clean
The comparison is read-only and checks all columns and rows in their stored order.
"""
import argparse
from pathlib import Path

import pandas as pd
from pandas.testing import assert_frame_equal


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--actual', required=True, type=Path)
    parser.add_argument('--reference', required=True, type=Path)
    args = parser.parse_args()
    for name in ('eurostat_gdp_long.parquet', 'eurostat_gva_long.parquet'):
        actual = pd.read_parquet(args.actual / name)
        reference = pd.read_parquet(args.reference / name)
        assert_frame_equal(actual, reference, check_dtype=False, check_exact=True)
        print(f'{name}: {len(actual)} rows, {len(actual.columns)} columns match')


if __name__ == '__main__':
    main()
