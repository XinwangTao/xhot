"""xhot — zero-dependency capture of X trends, Chinese hot lists and keyword velocity.

Quick start::

    from xhot import Config, capture, render_digest

    cfg = Config.load()                 # defaults, or ./xhot.json
    result = capture(cfg)               # writes snapshot + latest.md
    print(render_digest(result))        # same Markdown, without touching disk

``capture()`` returns a plain dict (JSON-serialisable) and isolates every source:
a dead channel is recorded as ``FAIL`` with its reason instead of aborting the run.
"""

from __future__ import annotations

__version__ = "1.0.0"

from .config import Config, ConfigError, DEFAULTS  # noqa: E402
from .render import render_digest  # noqa: E402
from .runner import RunError, capture  # noqa: E402
from .state import atomic_write_text, load_state, velocity  # noqa: E402

__all__ = [
    "__version__",
    "Config",
    "ConfigError",
    "DEFAULTS",
    "RunError",
    "capture",
    "render_digest",
    "atomic_write_text",
    "load_state",
    "velocity",
]
