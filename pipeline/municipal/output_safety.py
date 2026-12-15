# -*- coding: utf-8 -*-
"""Guards that prevent municipal builders from overwriting original outputs."""
from __future__ import annotations

from pathlib import Path


def ensure_safe_outputs(output_dir, filenames, input_paths, overwrite: bool = False) -> list[Path]:
    """Validate output targets before any directory/file is created.

    Refuses:
      * an output directory that contains an input file (including root == input root);
      * an output target equal to an input file;
      * existing output files unless overwrite=True is explicit.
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
    targets = [outdir / name for name in filenames]
    for target in targets:
        if target in inputs:
            raise ValueError(f"refusing to overwrite an input file: {target}")
    if not overwrite:
        existing = [str(t) for t in targets if t.exists()]
        if existing:
            raise FileExistsError(
                "refusing to overwrite existing output file(s) without --overwrite: " + "; ".join(existing)
            )
    return targets
