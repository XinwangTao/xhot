"""Optional delegation to the muse ecosystem CLI (``xkit`` / ``muse-xkit``).

``--via muse`` (or ``via: "muse"`` in the config) makes xhot shell out to the
muse skill instead of its built-in adapters, and parse the CLI's text output —
the same data, from the same upstream services, through the muse implementation.

The muse skill is **not** installed as an ``xkit`` executable: it ships as
``scripts/xkit.py`` inside its repository. So the CLI is located in this order:

1. config ``muse.cli`` (explicit path);
2. ``XHOT_MUSE_CLI``;
3. ``xkit`` / ``muse-xkit`` on ``PATH``;
4. ``scripts/xkit.py`` in the usual checkouts (current directory, its
   ``muse-xkit/`` sibling, the xhot repo root, ``~/muse-xkit``,
   ``~/Documents/muse-xkit``, ``~/workspace/custom-skills/muse-xkit`` …),
   invoked with the current interpreter;
5. otherwise the runner falls back to the built-in adapters **and says so**.

Subprocesses always use an argument list (never ``shell=True``) with a hard
timeout and UTF-8 output, and the child's own baseline is redirected into
``<out>/state/`` so nothing is written to the user's home directory.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

SOURCE = "muse"
CLI_NAMES = ("xkit", "muse-xkit")
SCRIPT_RELATIVE = (Path("scripts") / "xkit.py", Path("muse-xkit") / "scripts" / "xkit.py")

TREND_RANK_RE = re.compile(r"^\s*(\d{1,2})\.\s+(?P<rest>.*)$")
TREND_VOLUME_RE = re.compile(r"^([\d,]+)\s+posts$", re.IGNORECASE)
TREND_TAG_RE = re.compile(r"^[▲▼]\d+$|^NEW$|^—$|^[-–—]$")
TREND_CONTEXT_RE = re.compile(r"^\[.*\]$")
HOT_RANK_RE = re.compile(r"^(\d{1,2})\.\s+(.*)$")
POSTS_RE = re.compile(r"posts\s*=\s*(\d+)", re.IGNORECASE)
ENGAGEMENT_RE = re.compile(r"engagement\s*=\s*([\d,]+)", re.IGNORECASE)
RATIO_RE = re.compile(r"\bx([\d.]+)", re.IGNORECASE)
BASELINE_RE = re.compile(r"baseline\s+([\d,]+)", re.IGNORECASE)
CHANNEL_RE = re.compile(r"via\s+([\w\-]+)\(([^)]+)\)", re.IGNORECASE)
NOISE_PREFIXES = ("[xkit]", "<untrusted_post>", "</untrusted_post>", "top:", "http")


# --------------------------------------------------------------------------- #
# CLI discovery
# --------------------------------------------------------------------------- #
def script_candidates(cwd: Optional[str] = None) -> List[Path]:
    """Likely ``scripts/xkit.py`` locations, in priority order."""
    home = Path.home()
    here = Path(cwd) if cwd else Path.cwd()
    repo_root = Path(__file__).resolve().parents[3]
    bases = [
        here,
        repo_root,
        repo_root.parent,
        home,
        home / "Documents",
        home / "workspace" / "custom-skills",
        home / "Documents" / "workspace" / "custom-skills",
    ]
    seen = set()
    candidates: List[Path] = []

    def add(candidate: Path) -> None:
        key = str(candidate)
        if key not in seen:
            seen.add(key)
            candidates.append(candidate)

    for base in bases:
        for relative in SCRIPT_RELATIVE:
            add(base / relative)
    # Bounded search of the workspace next to the xhot checkout: skills are often
    # vendored a few levels down (e.g. research/repos/muse-xkit-lead/scripts/xkit.py).
    for pattern in ("*/scripts/xkit.py", "*/*/scripts/xkit.py", "*/*/*/scripts/xkit.py"):
        try:
            matches = sorted(repo_root.parent.glob(pattern))
        except OSError:
            matches = []
        for match in matches:
            add(match)
    return candidates


def find_cli_detail(
    env: Optional[dict] = None,
    configured: str = "",
    cwd: Optional[str] = None,
) -> Tuple[str, str]:
    """Return ``(path, source)``; source is config/env/path/script or ``""``."""
    environment = os.environ if env is None else env
    for value, source in (
        (str(configured or "").strip(), "config"),
        ((environment.get("XHOT_MUSE_CLI") or "").strip(), "env"),
    ):
        if not value:
            continue
        candidate = Path(value).expanduser()
        if candidate.is_file():
            return str(candidate.resolve()), source
    for name in CLI_NAMES:
        found = shutil.which(name, path=environment.get("PATH"))
        if found:
            return found, "path"
    for candidate in script_candidates(cwd=cwd):
        if candidate.is_file():
            return str(candidate.resolve()), "script"
    return "", ""


def find_cli(env: Optional[dict] = None, configured: str = "", cwd: Optional[str] = None) -> str:
    """Absolute path of the muse CLI, or ``""`` when it is not installed."""
    return find_cli_detail(env=env, configured=configured, cwd=cwd)[0]


def available(env: Optional[dict] = None, configured: str = "") -> bool:
    return bool(find_cli(env=env, configured=configured))


# --------------------------------------------------------------------------- #
# subprocess
# --------------------------------------------------------------------------- #
def run_cli(
    cli: str,
    argv: Sequence[str],
    *,
    timeout: float = 60.0,
    env: Optional[dict] = None,
) -> str:
    """Run ``cli argv...`` and return stdout; raises :class:`FetchError` on failure."""
    from ..http import FetchError

    command = [cli, *argv]
    if Path(cli).suffix.lower() == ".py":
        command = [sys.executable, str(cli), *argv]
    child_env = dict(os.environ if env is None else env)
    child_env["PYTHONIOENCODING"] = "utf-8"
    child_env["PYTHONUTF8"] = "1"
    child_env.setdefault("PYTHONDONTWRITEBYTECODE", "1")
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=float(timeout),
            env=child_env,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise FetchError(
            "{} timed out after {}s".format(" ".join(argv[:2]), timeout), kind="network"
        ) from exc
    except OSError as exc:
        raise FetchError("cannot spawn {}: {}".format(cli, exc), kind="network") from exc
    if completed.returncode != 0:
        detail = " ".join((completed.stderr or completed.stdout or "").split())[:160]
        raise FetchError(
            "{} exited {}: {}".format(" ".join(argv[:2]), completed.returncode, detail),
            kind="network",
        )
    if not (completed.stdout or "").strip():
        raise FetchError("{} produced no output".format(" ".join(argv[:2])), kind="parse")
    return completed.stdout


# --------------------------------------------------------------------------- #
# text parsers (real upstream formats, see tests/fixtures/muse_*.txt)
# --------------------------------------------------------------------------- #
def parse_trends_text(text: str) -> List[Dict[str, object]]:
    """Parse ``xkit trends`` output.

    Real shapes::

         1. #TheGameAwards  —  273,444 posts      (trends24 backend)
          1. #PyaadeAgainstTheSystem  —  [Trending in India]   (fxembed backend)
    """
    rows: List[Dict[str, object]] = []
    for line in (text or "").splitlines():
        if line.strip().startswith(NOISE_PREFIXES) or " trends via " in line:
            continue
        rank = TREND_RANK_RE.match(line)
        if not rank:
            continue
        fields = [field.strip() for field in re.split(r"\s{2,}", rank.group("rest")) if field.strip()]
        if not fields:
            continue
        name_parts = [fields[0]]
        volume = None
        movement = ""
        for field in fields[1:]:
            volume_match = TREND_VOLUME_RE.match(field)
            if volume_match:
                volume = int(volume_match.group(1).replace(",", ""))
                continue
            if TREND_TAG_RE.match(field):
                movement = field
                continue
            if TREND_CONTEXT_RE.match(field):
                continue
            name_parts.append(field)
        name = "  ".join(name_parts).strip()
        if name:
            rows.append(
                {
                    "rank": int(rank.group(1)),
                    "name": name,
                    "volume": volume,
                    "movement": movement,
                    "url": "",
                }
            )
    return rows


def parse_hot_text(text: str) -> List[Dict[str, object]]:
    """Parse ``xkit hot`` output: numbered titles, URL on the next line.

    Real header: ``微博热搜 via newsnow (30)``.
    """
    items: List[Dict[str, object]] = []
    current = None
    for line in (text or "").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("[xkit]") or " via newsnow " in stripped:
            continue
        match = HOT_RANK_RE.match(stripped)
        if match:
            current = {"rank": int(match.group(1)), "title": match.group(2).strip(), "url": ""}
            items.append(current)
            continue
        if current is not None and stripped.startswith("http"):
            current["url"] = stripped
    return items


def parse_watch_text(text: str, keywords: Sequence[str]) -> List[Dict[str, object]]:
    """Parse ``xkit watch`` output.

    Real line::

        DeepSeek: posts=12 engagement=15 via nitter(nitter.mie.foundation) -> RISING x4.0 (baseline 3)

    Followed by indented ``top:`` / ``<untrusted_post>`` evidence lines, which
    are ignored by the runner but kept verbatim in the snapshot's raw section.
    """
    rows: List[Dict[str, object]] = []
    missing = set(keywords)
    for line in (text or "").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(NOISE_PREFIXES):
            continue
        candidates = [word for word in keywords if word and word in stripped]
        keyword = max(candidates, key=len) if candidates else ""
        if not keyword:
            continue
        posts_match = POSTS_RE.search(stripped)
        engagement_match = ENGAGEMENT_RE.search(stripped)
        ratio_match = RATIO_RE.search(stripped)
        baseline_match = BASELINE_RE.search(stripped)
        channel_match = CHANNEL_RE.search(stripped)
        baseline = _number(baseline_match.group(1)) if baseline_match else None
        posts = _number(posts_match.group(1)) if posts_match else None
        missing.discard(keyword)
        rows.append(
            {
                "keyword": keyword,
                "posts": posts,
                "engagement": _number(engagement_match.group(1)) if engagement_match else None,
                "label": _watch_label(stripped),
                "channel_label": _watch_label(stripped),
                "ratio": float(ratio_match.group(1)) if ratio_match else None,
                "baseline": float(baseline) if baseline is not None else None,
                "delta": (posts - baseline) if (posts is not None and baseline is not None) else None,
                "channel": channel_match.group(1) if channel_match else "",
                "instance": channel_match.group(2) if channel_match else "",
                "raw": stripped,
            }
        )
    for keyword in sorted(missing):
        rows.append(
            {
                "keyword": keyword,
                "posts": None,
                "engagement": None,
                "label": "unknown",
                "channel_label": "unknown",
                "ratio": None,
                "baseline": None,
                "delta": None,
                "channel": "",
                "instance": "",
                "raw": "",
            }
        )
    return rows


def _watch_label(line: str) -> str:
    lowered = line.lower()
    for label in ("rising", "falling", "steady", "new"):
        if label in lowered:
            return label.upper() if label == "rising" else label
    return "unknown"


def _number(value: str) -> Optional[int]:
    try:
        return int(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


# --------------------------------------------------------------------------- #
# capture wrappers
# --------------------------------------------------------------------------- #
def capture_trends(
    cli: str,
    region: str,
    limit: int,
    *,
    timeout: float = 90.0,
    env: Optional[dict] = None,
    state_path: str = "",
) -> Dict[str, object]:
    argv = ["trends", "--count", str(int(limit))]
    if (region or "worldwide").lower() not in ("worldwide", "global", "all"):
        argv += ["--region", region]
    if state_path:
        argv += ["--state", str(state_path)]
    text = run_cli(cli, argv, timeout=timeout, env=env)
    rows = parse_trends_text(text)
    if not rows:
        from ..http import ParseError

        raise ParseError("muse trends output had no numbered rows", source=SOURCE)
    return {"region": region, "rows": rows[:limit], "block_at": "", "url": "", "via_cli": cli}


def capture_hot(
    cli: str, platform: str, limit: int, *, timeout: float = 60.0, env: Optional[dict] = None
) -> Dict[str, object]:
    text = run_cli(cli, ["hot", platform], timeout=timeout, env=env)
    items = parse_hot_text(text)
    if not items:
        from ..http import ParseError

        raise ParseError("muse hot output had no numbered items", source=SOURCE)
    return {"platform": platform, "items": items[:limit], "url": "", "via_cli": cli}


def capture_watch(
    cli: str,
    keywords: Sequence[str],
    count: int,
    *,
    timeout: float = 150.0,
    env: Optional[dict] = None,
    state_path: str = "",
) -> Dict[str, object]:
    argv = ["watch", "--count", str(int(count))]
    if state_path:
        argv += ["--state", str(state_path)]
    argv += ["--", *keywords]
    text = run_cli(cli, argv, timeout=timeout, env=env)
    return {"rows": parse_watch_text(text, keywords), "raw": text}
