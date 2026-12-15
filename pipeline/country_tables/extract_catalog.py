#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Compatibility entry point; see make_country_catalog.py."""
from __future__ import annotations

import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from make_country_catalog import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
