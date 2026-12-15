#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Portable path resolution helpers for the integration pipeline.

No workspace-specific absolute paths are stored in the repository.  Callers may
pass ``--root``/``--release-dir`` explicitly, use environment variables, or rely
on the documented candidate locations relative to the current directory/repo.
"""
from __future__ import annotations

import os
from pathlib import Path

RULES_DIR = Path(__file__).resolve().parent / "rules"


def _env_path(name: str) -> Path | None:
    val = os.environ.get(name)
    if val and val.strip():
        return Path(val).expanduser().resolve()
    return None


def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def resolve_panel_root(explicit: str | os.PathLike | None = None,
                       must_exist: bool = False) -> Path:
    """Resolve the panel root containing NN_*/clean/*.parquet.

    Order: explicit argument; env GDP_PANEL_ROOT; current directory; a sibling
    directory named "panel" next to cwd or the repository.
    """
    if explicit not in (None, ""):
        p = Path(explicit).expanduser().resolve()
        if must_exist and not p.exists():
            raise FileNotFoundError(f"panel root not found: {p}")
        return p
    env = _env_path("GDP_PANEL_ROOT")
    if env is not None:
        if must_exist and not env.exists():
            raise FileNotFoundError(f"GDP_PANEL_ROOT not found: {env}")
        return env
    candidates = [
        Path.cwd().resolve(),
        (Path.cwd() / "panel").resolve(),
        (Path(__file__).resolve().parents[3] / "panel").resolve(),
    ]
    for p in candidates:
        if p.exists() and (p / "01_national").exists():
            return p
    for p in candidates:
        if p.exists():
            return p
    if must_exist:
        raise FileNotFoundError("panel root not found; pass --root or set GDP_PANEL_ROOT")
    return candidates[0]


def resolve_release_dir(explicit: str | os.PathLike | None = None,
                        root: str | os.PathLike | None = None) -> Path:
    if explicit not in (None, ""):
        return Path(explicit).expanduser().resolve()
    env = _env_path("GDP_RELEASE_DIR")
    if env is not None:
        return env
    if root not in (None, ""):
        r = Path(root).expanduser().resolve()
        for cand in (r / "release", r / "integration_release"):
            if cand.exists():
                return cand
    return (Path.cwd() / "integration_release").resolve()


def resolve_catalog(explicit: str | os.PathLike | None = None,
                    root: str | os.PathLike | None = None) -> Path:
    if explicit not in (None, ""):
        return Path(explicit).expanduser().resolve()
    env = _env_path("GDP_ENTITY_CATALOG")
    if env is not None:
        return env
    candidates = []
    if root not in (None, ""):
        r = Path(root).expanduser().resolve()
        candidates += [r / "reference" / "entity_catalog.csv", r / "entity_catalog.csv"]
    candidates += [
        RULES_DIR / "entity_catalog.csv",
        Path.cwd() / "reference" / "entity_catalog.csv",
        Path.cwd() / "entity_catalog.csv",
    ]
    for p in candidates:
        if p.exists():
            return p.resolve()
    return (RULES_DIR / "entity_catalog.csv").resolve()


def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except Exception:
        return False


def ensure_safe_output_dir(out: str | os.PathLike, root: str | os.PathLike | None = None,
                           existing_markers: tuple[str, ...] = ("manifest/release_manifest.json",)) -> Path:
    """Refuse outputs inside the source repository/root or overwriting unrelated directories.

    Existing output directory is allowed only when it is empty or contains a
    recognised marker (e.g. a previous release/coverage output), enabling
    deliberate re-runs without accidentally clobbering arbitrary folders.
    """
    out_p = Path(out).expanduser().resolve()
    repo = Path(__file__).resolve().parents[2].resolve()
    if out_p == repo or _is_within(out_p, repo):
        raise ValueError(f"refusing output inside the code repository ({out_p}); use an external work directory")
    if root not in (None, ""):
        root_p = Path(root).expanduser().resolve()
        if out_p == root_p or _is_within(out_p, root_p):
            raise ValueError(f"refusing output inside the panel input root ({out_p}); inputs are read-only")
    if out_p.exists():
        if not out_p.is_dir():
            raise ValueError(f"output path exists and is not a directory: {out_p}")
        if any(out_p.iterdir()) and not any((out_p / m).exists() for m in existing_markers):
            raise ValueError(f"refusing to overwrite non-empty non-output directory: {out_p}")
    return out_p
