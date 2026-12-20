"""Filesystem paths built from user input, kept inside a known root."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, List, Optional, Union

DV_FILE_ROOTS_ENV = "CHIPSUTRA_DV_FILE_ROOTS"


def contained_path(root: Union[str, Path], rel: Union[str, Path]) -> Path:
    """`root/rel` resolved, or ValueError when it would land outside `root`.

    Absolute `rel` is allowed only if it already lies inside `root`; symlinks are
    resolved before the check. `root` itself is refused: callers name a file.
    """
    base = os.path.realpath(root)
    full = os.path.realpath(os.path.join(base, rel))
    if not full.startswith(base + os.sep):
        raise ValueError("Path escapes its root")
    return Path(full)


def dv_file_roots() -> List[str]:
    """Directories DV config / HJSON files may be read from (`CHIPSUTRA_DV_FILE_ROOTS`)."""
    raw = os.environ.get(DV_FILE_ROOTS_ENV) or ""
    return [r for r in raw.split(os.pathsep) if r.strip()]


def dv_input_file(raw: Any) -> Optional[Path]:
    """An existing file named by user DV config, only inside `dv_file_roots()`.

    Without configured roots no file is read: request text must not be able to
    open arbitrary server files.
    """
    text = str(raw or "").strip().strip('"')
    if not text or "\x00" in text:
        return None
    for root in dv_file_roots():
        try:
            p = contained_path(root, text)
        except ValueError:
            continue
        if p.is_file():
            return p
    return None
