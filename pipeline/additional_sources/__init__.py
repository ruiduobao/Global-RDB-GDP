# -*- coding: utf-8 -*-
"""Portable cleaning modules for additional national/subnational GDP sources.

Original project-authored cleaning algorithms only (no download code, no raw
third-party data, no external execution). Each module is importable and can be
run standalone with ``python -I <module>.py --root <DATA_ROOT>`` where DATA_ROOT
holds user-obtained licensed inputs in the documented relative layout.

Portability rules applied here:
- No absolute/personal paths, tokens or user identifiers; all inputs resolve
  against --root (default: current working directory) or explicit arguments.
- No network access and no code execution from downloaded files.
- Third-party data remain under their own licenses: this package ships code only.
"""

__all__ = ["common", "unsd_imf_clean", "oecd_regional_clean", "gennaioli2014_clean",
           "ardeco_clean", "cepalstat_latam_clean", "asia_kidb_geda_clean",
           "china_internal_contract"]
