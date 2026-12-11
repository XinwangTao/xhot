"""``python -m xhot`` entry point (mirrors the ``xhot`` console script)."""

from __future__ import annotations

from xhot.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
