# -*- coding: utf-8 -*-
"""Output-directory isolation guard for the Indonesian PURR conversion tools."""
from __future__ import annotations

from pathlib import Path


def ensure_isolated_empty_dir(output_dir, input_paths) -> Path:
    """Require an absent or completely empty output directory.

    Refuses an output directory that contains an input file and refuses any
    existing non-empty directory, so original candidates/inputs cannot be
    overwritten by accident.
    """
    outdir = Path(output_dir).resolve()
    inputs = [Path(p).resolve() for p in input_paths if p is not None]
    for inp in inputs:
        try:
            inp.relative_to(outdir)
        except ValueError:
            pass
        else:
            raise ValueError(
                f"refusing output directory that contains an input file: output_dir={outdir}, input={inp}"
            )
    if outdir.exists():
        if not outdir.is_dir():
            raise NotADirectoryError(f"output path exists and is not a directory: {outdir}")
        if any(outdir.iterdir()):
            raise FileExistsError(f"output directory must be empty: {outdir}")
    return outdir
