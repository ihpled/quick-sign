"""PyInstaller entrypoint for Quick Sign on Windows."""

from __future__ import annotations

import os
from pathlib import Path
import sys


def _redirect_frozen_stderr() -> None:
    """When frozen with --windowed, send stderr to %LOCALAPPDATA%\\quick-sign\\quick-sign.log."""
    if not getattr(sys, "frozen", False):
        return
    if sys.stderr is not None:
        return
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    log_dir = Path(base) / "quick-sign"
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        log_fh = (log_dir / "quick-sign.log").open("w", encoding="utf-8", buffering=1)
        sys.stderr = log_fh
        sys.stdout = log_fh
    except OSError:
        pass


_redirect_frozen_stderr()

from quick_sign.main import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
