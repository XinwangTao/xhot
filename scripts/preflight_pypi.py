#!/usr/bin/env python3
"""PyPI preflight for ``xhot``: the checks that catch a rejected or ugly release.

Run from the repository root::

    python scripts/preflight_pypi.py

The script builds a fresh sdist + wheel into a scratch directory (never into the
repository), runs ``twine check`` on both artifacts, then validates the metadata
(PEP 639 / long description), the archive payloads, and a few portability
invariants of ``src/xhot``. Every check prints ``PASS`` / ``WARN`` / ``FAIL`` /
``SKIP`` with its evidence.

Severity contract:

``FAIL``  the upload would be rejected or the installed package would be broken
          (bad core metadata, wrong payload, wrong filename, unimportable).
``WARN``  PyPI accepts it, but the project page or a user would look bad
          (a relative link that 404s on PyPI, stale ``egg-info`` in the sdist).
          WARNs are listed again under ADVISORY; ``--strict`` promotes them to
          failures for a zero-blemish release gate.
``SKIP``  the check needs a tool that is not available (e.g. no network to
          fetch ``build``/``twine``).

The process exits ``0`` when nothing failed, ``1`` when a check failed (or, with
``--strict``, when anything is a WARN).

Only the standard library is imported. ``build`` and ``twine`` are development
tools and are invoked as subprocesses; when they are missing they are installed
into the scratch directory (``pip --target``) instead of the running interpreter.

Options::

    --dist DIR      check pre-built artifacts in DIR instead of building
    --out-dir DIR   scratch root (default: $XHOT_PREFLIGHT_TMP, else
                    F:\\cache\\temp\\pypi-preflight on Windows when F: exists,
                    else <tmp>/pypi-preflight)
    --strict        treat WARN as a failure
    --json FILE     also write the results as JSON
    --verbose       print the evidence of passing checks too
"""

from __future__ import annotations

import argparse
import email.parser
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

PASS = "PASS"
WARN = "WARN"
FAIL = "FAIL"
SKIP = "SKIP"

REPO_ROOT = Path(__file__).resolve().parents[1]

DEFAULT_SCRATCH = Path("F:/cache/temp/pypi-preflight")
PEP508_NAME_RE = re.compile(r"^([A-Za-z0-9]|[A-Za-z0-9][A-Za-z0-9._-]*[A-Za-z0-9])$")
PEP440_VERSION_RE = re.compile(
    r"^(?:[1-9]\d*!)?\d+(?:\.\d+)*(?:[._-]?(?:a|b|c|rc|alpha|beta|pre|preview)[._-]?\d+)?"
    r"(?:[._-]?(?:post|rev|r)[._-]?\d+)?(?:[._-]?dev[._-]?\d+)?(?:\+[a-z0-9]+(?:[._-][a-z0-9]+)*)?$",
    re.IGNORECASE,
)

#: Wheel entries that must never ship: test/docs trees, secret files, caches, snapshots.
FORBIDDEN_WHEEL_DIRS = ("tests/", "test/", "docs/", "integrations/", "scripts/", ".github/")
FORBIDDEN_SUFFIXES = (".pyc", ".tmp", ".pid", ".log", ".orig", ".rej")
RUNTIME_ARTIFACT_RE = re.compile(
    r"(?:^|/)(?:xhot-out|out|state|daily|logs)/|snapshot-[0-9]{4}-|\.pytest_cache/|"
    r"\.ruff_cache/|__pycache__/|\.(?:pyc|tmp|pid)$"
)


# --------------------------------------------------------------------------- #
# reporting
# --------------------------------------------------------------------------- #
class Results:
    """Collects check results and prints them as they are recorded."""

    def __init__(self, verbose: bool = False) -> None:
        self.rows: List[Dict[str, str]] = []
        self.verbose = verbose

    def add(self, check_id: str, title: str, status: str, detail: str, evidence: str = "") -> None:
        self.rows.append(
            {
                "id": check_id,
                "title": title,
                "status": status,
                "detail": detail,
                "evidence": evidence,
            }
        )
        print("[{}] {} {}".format(status, check_id, title))
        if detail:
            for line in detail.splitlines():
                print("        " + line)
        if evidence and (status != PASS or self.verbose):
            for line in evidence.splitlines()[:6]:
                print("        -> " + line)

    def count(self, status: str) -> int:
        return sum(1 for row in self.rows if row["status"] == status)

    def failures(self) -> List[Dict[str, str]]:
        return [row for row in self.rows if row["status"] == FAIL]


class Context:
    """Paths, the parsed pyproject and a subprocess helper shared by the checks."""

    def __init__(self, repo: Path, scratch: Path, dist: Path) -> None:
        self.repo = repo
        self.scratch = scratch
        self.dist = dist
        self.pyproject = load_pyproject(repo / "pyproject.toml")
        self.project = self.pyproject.get("project", {}) or {}
        self.wheel: Optional[Path] = None
        self.sdist: Optional[Path] = None
        self.metadata: Dict[str, Any] = {}
        self.wheel_names: List[str] = []
        self.sdist_names: List[str] = []
        self.twine_env: Optional[Dict[str, str]] = None

    @property
    def name(self) -> str:
        return str(self.project.get("name") or "")

    @property
    def version(self) -> str:
        return str(self.project.get("version") or "")

    def run(
        self,
        cmd: Sequence[str],
        *,
        cwd: Optional[Path] = None,
        env: Optional[Dict[str, str]] = None,
        timeout: int = 900,
    ) -> subprocess.CompletedProcess:
        merged = dict(os.environ)
        if env:
            merged.update(env)
        return subprocess.run(
            list(cmd),
            cwd=str(cwd) if cwd else None,
            env=merged,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout,
        )


# --------------------------------------------------------------------------- #
# tiny TOML fallback (py3.9 has no tomllib) — only the shapes pyproject uses here
# --------------------------------------------------------------------------- #
def load_pyproject(path: Path) -> Dict[str, Any]:
    try:
        import tomllib  # type: ignore[import-not-found]  # py>=3.11
    except ImportError:
        return parse_toml_text(path.read_text(encoding="utf-8"))
    with path.open("rb") as handle:
        return tomllib.load(handle)


def _value_complete(value: str) -> bool:
    depth = 0
    quote = ""
    escaped = False
    for char in value:
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = ""
            continue
        if char in "\"'":
            quote = char
        elif char in "[{":
            depth += 1
        elif char in "]}":
            depth -= 1
    return depth <= 0 and not quote


def _split_top_level(text: str) -> List[str]:
    parts: List[str] = []
    current: List[str] = []
    depth = 0
    quote = ""
    escaped = False
    for char in text:
        if quote:
            current.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = ""
            continue
        if char in "\"'":
            quote = char
            current.append(char)
        elif char in "[{":
            depth += 1
            current.append(char)
        elif char in "]}":
            depth -= 1
            current.append(char)
        elif char == "," and depth == 0:
            parts.append("".join(current).strip())
            current = []
        else:
            current.append(char)
    tail = "".join(current).strip()
    if tail:
        parts.append(tail)
    return parts


def _parse_toml_scalar(raw: str) -> Any:
    value = raw.strip()
    if value.startswith('"') and value.endswith('"') and len(value) >= 2:
        return value[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    if value.startswith("'") and value.endswith("'") and len(value) >= 2:
        return value[1:-1]
    if value.startswith("["):
        inner = value[1:].rstrip()
        inner = inner[:-1] if inner.endswith("]") else inner
        return [_parse_toml_scalar(part) for part in _split_top_level(inner)]
    if value.startswith("{") and value.endswith("}"):
        table: Dict[str, Any] = {}
        for part in _split_top_level(value[1:-1]):
            if "=" in part:
                key, _, item = part.partition("=")
                table[key.strip().strip("\"'")] = _parse_toml_scalar(item)
        return table
    if value in ("true", "false"):
        return value == "true"
    try:
        return int(value)
    except ValueError:
        pass
    try:
        return float(value)
    except ValueError:
        return value


def parse_toml_text(text: str) -> Dict[str, Any]:
    data: Dict[str, Any] = {}
    section: List[str] = []
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index].strip()
        index += 1
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = [part.strip().strip("\"'") for part in line[1:-1].split(".") if part.strip()]
            continue
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        while not _value_complete(value) and index < len(lines):
            value += " " + lines[index].strip()
            index += 1
        cursor = data
        for part in section:
            cursor = cursor.setdefault(part, {})
        cursor[key.strip().strip("\"'")] = _parse_toml_scalar(value)
    return data


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def default_scratch() -> Path:
    override = (os.environ.get("XHOT_PREFLIGHT_TMP") or "").strip()
    if override:
        return Path(override)
    if os.name == "nt" and DEFAULT_SCRATCH.drive and Path(DEFAULT_SCRATCH.drive + "/").exists():
        return DEFAULT_SCRATCH
    return Path(tempfile.gettempdir()) / "pypi-preflight"


def parse_specifiers(text: str) -> List[Tuple[str, Tuple[int, ...]]]:
    specs: List[Tuple[str, Tuple[int, ...]]] = []
    for chunk in (text or "").split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        match = re.match(r"^(===|==|!=|~=|>=|<=|>|<)?\s*(\d+(?:\.\d+)*)", chunk)
        if not match:
            continue
        op = match.group(1) or "=="
        version = tuple(int(part) for part in match.group(2).split("."))
        specs.append((op, version))
    return specs


def version_ok(candidate: str, specs: Sequence[Tuple[str, Tuple[int, ...]]]) -> bool:
    parts = tuple(int(part) for part in re.findall(r"\d+", candidate)[:4])
    if not parts:
        return False
    # Pad so (3, 9) and (3, 9, 0) compare as the same release line.
    width = max([len(parts)] + [len(version) for _, version in specs] or [len(parts)])
    padded = parts + (0,) * (width - len(parts))
    for op, version in specs:
        wanted = version + (0,) * (width - len(version))
        if op in (">=", ">") and not (padded > wanted if op == ">" else padded >= wanted):
            return False
        if op in ("<=", "<") and not (padded < wanted if op == "<" else padded <= wanted):
            return False
        if op == "==" and padded != wanted:
            return False
        if op == "!=" and padded == wanted:
            return False
        if op == "~=" and (padded < wanted or padded[: len(version)] != wanted):
            return False
    return True


def rel(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root)).replace("\\", "/")
    except ValueError:
        return str(path)


def shorten(text: str, limit: int = 400) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[:limit] + "..."


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


# --------------------------------------------------------------------------- #
# A. metadata legality (build + twine + METADATA + README + CI matrix + summary)
# --------------------------------------------------------------------------- #
def check_a1_build_and_twine(ctx: Context, report: Results) -> None:
    title = "build sdist+wheel, then twine check"
    build_evidence: List[str] = []
    if ctx.wheel is None or ctx.sdist is None:
        build_tool = _ensure_module(ctx, "build", "build")
        if build_tool is None:
            report.add(
                "A1", title, SKIP, "`build` is missing and could not be installed (no network?)"
            )
            return
        result = ctx.run(
            [sys.executable, "-m", "build", "--outdir", str(ctx.dist)],
            cwd=ctx.repo,
            env=build_tool,
        )
        if result.returncode != 0:
            # Offline machines can still build with the interpreter's own setuptools.
            retry = ctx.run(
                [sys.executable, "-m", "build", "--no-isolation", "--outdir", str(ctx.dist)],
                cwd=ctx.repo,
                env=build_tool,
            )
            if retry.returncode == 0:
                result = retry
                build_evidence.append("built with --no-isolation (build isolation unavailable)")
        if result.returncode != 0:
            report.add(
                "A1",
                title,
                FAIL,
                "`python -m build` failed",
                shorten(result.stdout, 1200),
            )
            return
        wheels = sorted(ctx.dist.glob("*.whl"))
        sdists = sorted(ctx.dist.glob("*.tar.gz"))
        if len(wheels) != 1 or len(sdists) != 1:
            report.add(
                "A1",
                title,
                FAIL,
                "expected exactly one wheel and one sdist, found {} wheel(s) / {} sdist(s)".format(
                    len(wheels), len(sdists)
                ),
            )
            return
        ctx.wheel, ctx.sdist = wheels[0], sdists[0]
        build_evidence.append("built {} and {}".format(wheels[0].name, sdists[0].name))

    twine_env = _ensure_twine(ctx)
    if twine_env is None:
        report.add("A1", "build artifacts, twine check", SKIP, "twine unavailable (no network?)")
        return
    result = ctx.run(
        [sys.executable, "-m", "twine", "check", str(ctx.wheel), str(ctx.sdist)],
        env=twine_env,
    )
    lines = [line for line in (result.stdout or "").splitlines() if line.strip()]
    passed = [line for line in lines if "PASSED" in line]
    if result.returncode == 0 and len(passed) == 2:
        report.add(
            "A1",
            "build artifacts, twine check",
            PASS,
            "both artifacts PASSED twine check",
            "\n".join(build_evidence + passed),
        )
    else:
        report.add(
            "A1",
            "build artifacts, twine check",
            FAIL,
            "twine check exited {}".format(result.returncode),
            shorten("\n".join(lines), 1200),
        )


def check_a2_metadata(ctx: Context, report: Results) -> None:
    title = "wheel METADATA fields (PEP 639)"
    if ctx.wheel is None:
        report.add("A2", title, SKIP, "no wheel to inspect")
        return
    raw = read_wheel_metadata(ctx.wheel)
    message = email.parser.Parser().parsestr(raw)
    ctx.metadata = {
        "Name": message.get("Name", ""),
        "Version": message.get("Version", ""),
        "Requires-Python": message.get("Requires-Python", ""),
        "License-Expression": message.get("License-Expression", ""),
        "License-File": ", ".join(message.get_all("License-File") or []),
        "Description-Content-Type": message.get("Description-Content-Type", ""),
        "Classifiers": message.get_all("Classifier") or [],
        "Requires-Dist": message.get_all("Requires-Dist") or [],
        "Legacy-License": message.get("License", ""),
        "Metadata-Version": message.get("Metadata-Version", ""),
    }
    shown = [
        "Name: {}".format(ctx.metadata["Name"]),
        "Version: {}".format(ctx.metadata["Version"]),
        "Requires-Python: {}".format(ctx.metadata["Requires-Python"]),
        "License-Expression: {}".format(ctx.metadata["License-Expression"] or "<missing>"),
        "License-File: {}".format(ctx.metadata["License-File"] or "<missing>"),
        "Description-Content-Type: {}".format(ctx.metadata["Description-Content-Type"]),
        "Metadata-Version: {}".format(ctx.metadata["Metadata-Version"]),
        "Classifiers ({}):".format(len(ctx.metadata["Classifiers"])),
    ] + ["  " + item for item in ctx.metadata["Classifiers"]]
    if ctx.metadata["Requires-Dist"]:
        shown.append("Requires-Dist:")
        shown.extend("  " + item for item in ctx.metadata["Requires-Dist"])

    problems: List[str] = []
    declared_license = ctx.project.get("license", "")
    if not ctx.metadata["License-Expression"]:
        problems.append(
            "License-Expression is missing (setuptools < 77 or license not an SPDX string)"
        )
    elif (
        isinstance(declared_license, str) and ctx.metadata["License-Expression"] != declared_license
    ):
        problems.append(
            "License-Expression {!r} != pyproject license {!r}".format(
                ctx.metadata["License-Expression"], declared_license
            )
        )
    if not ctx.metadata["License-File"]:
        problems.append("License-File is missing (license-files= is not reaching the METADATA)")
    license_classifiers = [
        item for item in ctx.metadata["Classifiers"] if item.lower().startswith("license ::")
    ]
    if license_classifiers:
        problems.append(
            "License classifier(s) coexist with License-Expression: {}".format(
                ", ".join(license_classifiers)
            )
        )
    if ctx.metadata["Legacy-License"]:
        problems.append("deprecated `License:` core-metadata field is still emitted")
    if str(ctx.project.get("readme", "")).lower().endswith((".md", ".markdown")):
        if ctx.metadata["Description-Content-Type"] != "text/markdown":
            problems.append(
                "Description-Content-Type is {!r}, expected text/markdown for a Markdown README".format(
                    ctx.metadata["Description-Content-Type"]
                )
            )
    if ctx.metadata["Name"] != ctx.name:
        problems.append(
            "METADATA Name {!r} != pyproject name {!r}".format(ctx.metadata["Name"], ctx.name)
        )
    if ctx.metadata["Version"] != ctx.version:
        problems.append(
            "METADATA Version {!r} != pyproject version {!r}".format(
                ctx.metadata["Version"], ctx.version
            )
        )
    declared_python = str(ctx.project.get("requires-python", "") or "")
    if declared_python and ctx.metadata["Requires-Python"] != declared_python:
        problems.append(
            "Requires-Python {!r} != pyproject requires-python {!r}".format(
                ctx.metadata["Requires-Python"], declared_python
            )
        )
    runtime_requirements = [
        item for item in ctx.metadata["Requires-Dist"] if "extra ==" not in item
    ]
    if runtime_requirements and not ctx.project.get("dependencies"):
        problems.append(
            "unexpected runtime Requires-Dist entries: {}".format(", ".join(runtime_requirements))
        )

    if problems:
        report.add("A2", title, FAIL, "\n".join(problems), "\n".join(shown))
    else:
        report.add(
            "A2", title, PASS, "PEP 639 metadata is complete and consistent", "\n".join(shown)
        )


def check_a3_readme_links(ctx: Context, report: Results) -> None:
    title = "README has no relative links/images (they 404 on PyPI)"
    readme = ctx.project.get("readme")
    if isinstance(readme, dict):
        readme = readme.get("file")
    if not readme:
        report.add("A3", title, SKIP, "pyproject declares no README file")
        return
    path = ctx.repo / str(readme)
    if not path.is_file():
        report.add("A3", title, FAIL, "declared README {} does not exist".format(readme))
        return
    text = read_text(path)
    offenders: List[str] = []
    for match in re.finditer(r"(!?)\[([^\]]*)\]\(([^)\s]+)(?:\s+[\"'][^\"']*[\"'])?\)", text):
        image, label, target = match.group(1), match.group(2), match.group(3)
        if re.match(r"^(?:https?:|mailto:|#|data:)", target, re.IGNORECASE):
            continue
        line = text[: match.start()].count("\n") + 1
        kind = "image" if image else "link"
        offenders.append("line {}: {} -> {} (label {!r})".format(line, kind, target, label))
    for match in re.finditer(
        r"<(?:img|a)\b[^>]*\b(?:src|href)=[\"']([^\"']+)[\"']", text, re.IGNORECASE
    ):
        target = match.group(1)
        if re.match(r"^(?:https?:|mailto:|#|data:)", target, re.IGNORECASE):
            continue
        line = text[: match.start()].count("\n") + 1
        offenders.append("line {}: html ref -> {}".format(line, target))
    if offenders:
        report.add(
            "A3",
            title,
            WARN,
            "PyPI accepts the upload, but these render as 404 links on the project page;\n"
            "make them absolute (https://github.com/<owner>/<repo>/blob/<branch>/...) before announcing:\n"
            + "\n".join(offenders),
        )
    else:
        report.add("A3", title, PASS, "every link/image target is absolute")


def check_a4_ci_matrix(ctx: Context, report: Results) -> None:
    title = "requires-python agrees with the CI-tested versions"
    declared = str(ctx.project.get("requires-python", "") or "")
    if not declared:
        report.add("A4", title, SKIP, "pyproject declares no requires-python")
        return
    workflows = sorted((ctx.repo / ".github" / "workflows").glob("*.y*ml"))
    tested: List[str] = []
    for workflow in workflows:
        for match in re.finditer(r"python-version:\s*[\"']?(\d+\.\d+)[\"']?", read_text(workflow)):
            if match.group(1) not in tested:
                tested.append(match.group(1))

    def sort_key(item: str) -> Tuple[int, ...]:
        return tuple(int(part) for part in item.split("."))

    tested.sort(key=sort_key)
    specs = parse_specifiers(declared)
    evidence = "declared: requires-python = {}\nCI matrix: {}".format(
        declared, ", ".join(tested) or "<none>"
    )
    if not tested:
        report.add(
            "A4", title, SKIP, "no python-version entries found under .github/workflows", evidence
        )
        return
    problems: List[str] = []
    untested = [version for version in tested if not version_ok(version, specs)]
    if untested:
        problems.append("CI tests versions outside requires-python: {}".format(", ".join(untested)))
    floor = re.findall(r"\d+\.\d+", declared)
    if floor:
        lowest = min(tested, key=sort_key)
        if sort_key(lowest) > sort_key(floor[0]):
            problems.append(
                "requires-python floor {} is lower than the oldest tested version {}".format(
                    floor[0], lowest
                )
            )
    classifiers = [str(item) for item in ctx.project.get("classifiers", []) or []]
    missing = [
        version
        for version in tested
        if "Programming Language :: Python :: {}".format(version) not in classifiers
    ]
    if missing:
        problems.append(
            "tested version(s) without a 'Programming Language :: Python :: X.Y' classifier: {}".format(
                ", ".join(missing)
            )
        )
    if problems:
        report.add("A4", title, FAIL, "\n".join(problems), evidence)
    else:
        report.add(
            "A4",
            title,
            PASS,
            "CI matrix {} is inside {}".format(", ".join(tested), declared),
            evidence,
        )


def check_a5_summary(ctx: Context, report: Results) -> None:
    title = "summary/name/version are index-safe"
    summary = str(ctx.project.get("description", "") or "")
    problems: List[str] = []
    notes: List[str] = []
    if not summary:
        problems.append("project.description is empty")
    elif len(summary) > 512:
        problems.append("summary is {} chars (PyPI truncates above ~512)".format(len(summary)))
    if "\n" in summary:
        problems.append("summary contains a newline")
    non_ascii = sorted({char for char in summary if ord(char) > 127})
    if non_ascii:
        notes.append(
            "summary has {} non-ASCII char(s) {}; some mirrors/consoles mangle CJK".format(
                len(non_ascii), "".join(non_ascii[:10])
            )
        )
    name = ctx.name
    if not PEP508_NAME_RE.match(name or ""):
        problems.append("name {!r} is not a valid PEP 508 project name".format(name))
    elif name != name.lower():
        notes.append(
            "name {!r} is not lowercase; PyPI normalises it, keep it lowercase".format(name)
        )
    version = ctx.version
    if not PEP440_VERSION_RE.match(version or ""):
        problems.append("version {!r} does not look like PEP 440".format(version))
    detail = "summary: {} chars; name {!r}; version {!r}".format(len(summary), name, version)
    if notes:
        detail += "\n" + "\n".join(notes)
    if problems:
        report.add("A5", title, FAIL, "\n".join(problems), detail)
    else:
        report.add("A5", title, PASS, detail)


def check_a6_badge_branch(ctx: Context, report: Results) -> None:
    title = "GitHub blob/raw links point at the checked-out branch"
    readme = ctx.project.get("readme")
    if isinstance(readme, dict):
        readme = readme.get("file")
    if not readme or not (ctx.repo / str(readme)).is_file():
        report.add("A6", title, SKIP, "no README to scan")
        return
    git = shutil.which("git")
    if not git:
        report.add("A6", title, SKIP, "git is not on PATH")
        return
    result = ctx.run([git, "rev-parse", "--abbrev-ref", "HEAD"], cwd=ctx.repo)
    branch = (result.stdout or "").strip() if result.returncode == 0 else ""
    if not branch or branch == "HEAD":
        report.add("A6", title, SKIP, "cannot determine the current branch")
        return
    text = read_text(ctx.repo / str(readme))
    targets = set(re.findall(r"https://github\.com/[^/\s)]+/(?:blob|raw)/([^/\s)]+)/", text))
    stale = sorted(target for target in targets if target != branch)
    detail = "current branch: {}".format(branch)
    if stale:
        report.add(
            "A6",
            title,
            WARN,
            "link(s) use branch(es) {} instead of {}: they 404 if the default branch is the only one".format(
                ", ".join(stale), branch
            ),
            detail,
        )
    else:
        report.add("A6", title, PASS, detail + "; every blob/raw URL matches")


# --------------------------------------------------------------------------- #
# B. archive payload legality
# --------------------------------------------------------------------------- #
def check_b6_wheel_payload(ctx: Context, report: Results) -> None:
    title = "wheel payload: no tests/docs/integrations/secrets/snapshots"
    if ctx.wheel is None:
        report.add("B6", title, SKIP, "no wheel to inspect")
        return
    with zipfile.ZipFile(ctx.wheel) as archive:
        names = [info.filename for info in archive.infolist() if not info.is_dir()]
    ctx.wheel_names = names
    offenders: List[str] = []
    for name in names:
        lowered = name.lower()
        parts = lowered.split("/")
        if lowered.startswith(FORBIDDEN_WHEEL_DIRS):
            offenders.append("{} (not part of the runtime package)".format(name))
        elif lowered.endswith(FORBIDDEN_SUFFIXES):
            offenders.append("{} (cache/secret artifact)".format(name))
        elif lowered.endswith(".json") and ".dist-info/" not in lowered:
            offenders.append("{} (JSON snapshot/data file)".format(name))
        elif any(
            part in (".env", ".venv", "venv", "__pycache__") or part.endswith(".egg-info")
            for part in parts
        ):
            offenders.append("{} (excluded directory/secret)".format(name))
    package_files = [name for name in names if name.startswith("xhot/")]
    detail = "{} file(s) in the wheel, {} under the xhot/ package".format(
        len(names), len(package_files)
    )
    if offenders:
        report.add("B6", title, FAIL, "\n".join(offenders), detail)
    else:
        report.add("B6", title, PASS, detail, "\n".join(names))


def check_b7_sdist_payload(ctx: Context, report: Results) -> None:
    title = "sdist carries tests/docs/LICENSE/README/CHANGELOG/pyproject"
    if ctx.sdist is None:
        report.add("B7", title, SKIP, "no sdist to inspect")
        return
    with tarfile.open(ctx.sdist) as archive:
        members = [member.name for member in archive.getmembers() if member.isfile()]
    ctx.sdist_names = members
    prefix = members[0].split("/", 1)[0] + "/" if members and "/" in members[0] else ""
    relative = [name[len(prefix) :] for name in members if name.startswith(prefix)]
    required = ["LICENSE", "README.md", "CHANGELOG.md", "pyproject.toml"]
    missing = [name for name in required if name not in relative]
    has_tests = any(name.startswith("tests/") and name.endswith(".py") for name in relative)
    has_docs = any(name.startswith("docs/") and name.endswith(".md") for name in relative)
    if not has_tests:
        missing.append("tests/ (test suite)")
    if not has_docs:
        missing.append("docs/ (documentation)")
    notes = ""
    detail = "{} file(s) in the sdist".format(len(relative))
    if missing:
        report.add("B7", title, FAIL, "missing from sdist: " + ", ".join(missing), detail)
    else:
        report.add("B7", title, PASS, detail + notes, "\n".join(relative))


def check_b8_runtime_artifacts(ctx: Context, report: Results) -> None:
    title = "no runtime-written files (xhot-out/, state/, *.tmp) inside either archive"
    if ctx.wheel is None or ctx.sdist is None:
        report.add("B8", title, SKIP, "archives unavailable")
        return
    offenders: List[str] = []
    for name in ctx.wheel_names + ctx.sdist_names:
        if RUNTIME_ARTIFACT_RE.search(name.replace("\\", "/")):
            offenders.append(name)
    if offenders:
        report.add(
            "B8",
            title,
            FAIL,
            "archives contain runtime output paths:\n" + "\n".join(sorted(set(offenders))),
        )
    else:
        report.add(
            "B8", title, PASS, "neither archive contains capture output, state or temp files"
        )


def check_b9_filenames(ctx: Context, report: Results) -> None:
    title = "artifact filenames match the pure-Python convention"
    if ctx.wheel is None or ctx.sdist is None:
        report.add("B9", title, SKIP, "archives unavailable")
        return
    expected_wheel = "{}-{}-py3-none-any.whl".format(ctx.name.replace("-", "_"), ctx.version)
    expected_sdist = "{}-{}.tar.gz".format(ctx.name.replace("-", "_"), ctx.version)
    problems: List[str] = []
    if ctx.wheel.name != expected_wheel:
        problems.append("wheel is {}, expected {}".format(ctx.wheel.name, expected_wheel))
    if ctx.sdist.name != expected_sdist:
        problems.append("sdist is {}, expected {}".format(ctx.sdist.name, expected_sdist))
    if re.search(r"-(?:cp|pp)\d+", ctx.wheel.name):
        problems.append(
            "wheel has an interpreter-specific tag (cpython tag on a pure-Python package)"
        )
    detail = "{}\n{}".format(ctx.wheel.name, ctx.sdist.name)
    if problems:
        report.add("B9", title, FAIL, "\n".join(problems), detail)
    else:
        report.add("B9", title, PASS, "py3-none-any wheel + versioned sdist", detail)


def check_b10_entry_point(ctx: Context, report: Results) -> None:
    title = "console entry point survives the wheel"
    if ctx.wheel is None:
        report.add("B10", title, SKIP, "no wheel to inspect")
        return
    scripts = (ctx.pyproject.get("project", {}) or {}).get("scripts", {}) or {}
    expected = {str(key): str(value) for key, value in scripts.items()}
    with zipfile.ZipFile(ctx.wheel) as archive:
        candidates = [
            name for name in archive.namelist() if name.endswith(".dist-info/entry_points.txt")
        ]
        if not candidates:
            report.add("B10", title, FAIL, "wheel has no entry_points.txt")
            return
        text = archive.read(candidates[0]).decode("utf-8", "replace")
    found: Dict[str, str] = {}
    for line in text.splitlines():
        if "=" in line and not line.strip().startswith("["):
            key, _, value = line.partition("=")
            found[key.strip()] = value.strip()
    missing = [
        "{} = {}".format(key, value) for key, value in expected.items() if found.get(key) != value
    ]
    detail = "entry_points.txt: " + (
        ", ".join("{} = {}".format(*item) for item in found.items()) or "<empty>"
    )
    if not expected:
        report.add("B10", title, SKIP, "pyproject declares no console scripts", detail)
    elif missing:
        report.add("B10", title, FAIL, "missing/mismatched: " + "; ".join(missing), detail)
    else:
        report.add("B10", title, PASS, detail)


def check_b11_stale_metadata(ctx: Context, report: Results) -> None:
    title = "sdist ships no stale build metadata"
    if not ctx.sdist_names:
        report.add("B11", title, SKIP, "no sdist to inspect")
        return
    # setuptools writes `<name>.egg-info` into the source tree during every build and
    # ships it inside the sdist by design (PEP 517 sdist layout), so its presence is not
    # a defect. What WOULD be a defect is that copy disagreeing with the freshly built
    # metadata -- compare the version it claims against the one in PKG-INFO.
    egg_dirs = set()
    for name in ctx.sdist_names:
        parts = name.split("/")
        for index, part in enumerate(parts):
            if part.endswith(".egg-info"):
                egg_dirs.add("/".join(parts[: index + 1]))
    if not egg_dirs:
        report.add("B11", title, PASS, "no egg-info copy inside the sdist")
        return

    expected = None
    pkg_info = next((n for n in ctx.sdist_names if n.endswith("/PKG-INFO")), None)
    if pkg_info is not None:
        try:
            for line in (ctx.sdist / pkg_info).read_text(encoding="utf-8").splitlines():
                if line.startswith("Version:"):
                    expected = line.split(":", 1)[1].strip()
                    break
        except OSError:
            expected = None

    mismatched = []
    for directory in sorted(egg_dirs):
        pkginfo = "{}/PKG-INFO".format(directory)
        if pkginfo not in ctx.sdist_names:
            continue
        try:
            claimed = None
            for line in (ctx.sdist / pkginfo).read_text(encoding="utf-8").splitlines():
                if line.startswith("Version:"):
                    claimed = line.split(":", 1)[1].strip()
                    break
        except OSError:
            continue
        if claimed and expected and claimed != expected:
            mismatched.append("{} claims {}".format(directory, claimed))

    if mismatched:
        report.add(
            "B11",
            title,
            WARN,
            "the sdist ships an egg-info copy whose version disagrees with PKG-INFO "
            "(run `git clean -xdf` and rebuild):\n" + "\n".join(mismatched),
        )
    else:
        report.add(
            "B11",
            title,
            PASS,
            "sdist egg-info copy matches PKG-INFO ({}) -- expected for a setuptools build".format(
                expected or "same version"
            ),
        )


# --------------------------------------------------------------------------- #
# C. packaging-time portability of the code
# --------------------------------------------------------------------------- #
def _python_sources(repo: Path) -> List[Path]:
    root = repo / "src" / "xhot"
    if not root.is_dir():
        return []
    return sorted(path for path in root.rglob("*.py") if "__pycache__" not in path.parts)


def check_c10_dunder_file(ctx: Context, report: Results) -> None:
    title = "__file__ use stays read-only (site-packages safe)"
    hits: List[str] = []
    unsafe: List[str] = []
    write_re = re.compile(
        r"write_text|write_bytes|open\s*\([^)]*[\"'][wa]|mkdir|unlink|rmtree|os\.replace|rename|shutil\.copy|touch\s*\(",
        re.IGNORECASE,
    )
    for path in _python_sources(ctx.repo):
        for number, line in enumerate(read_text(path).splitlines(), start=1):
            if "__file__" not in line:
                continue
            location = "{}:{}".format(rel(path, ctx.repo), number)
            hits.append("{}: {}".format(location, line.strip()))
            if write_re.search(line):
                unsafe.append(location)
    if not hits:
        report.add("C10", title, PASS, "no __file__ use in src/xhot")
        return
    detail = "{} __file__ reference(s); all read-only path discovery".format(len(hits))
    if unsafe:
        report.add(
            "C10",
            title,
            FAIL,
            "__file__ is used to write/derive package-relative data at: " + ", ".join(unsafe),
            "\n".join(hits),
        )
    else:
        report.add("C10", title, PASS, detail, "\n".join(hits))


def check_c11_sys_exit(ctx: Context, report: Results) -> None:
    title = "no sys.exit()/SystemExit inside library modules"
    allowed = {"cli.py", "__main__.py"}
    offenders: List[str] = []
    guards: List[str] = []
    for path in _python_sources(ctx.repo):
        lines = read_text(path).splitlines()
        for number, line in enumerate(lines, start=1):
            code = line.split("#", 1)[0]
            if "sys.exit" not in code and "SystemExit" not in code:
                continue
            location = "{}:{}: {}".format(rel(path, ctx.repo), number, line.strip())
            if path.name in allowed:
                guards.append(location)
            else:
                offenders.append(location)
    detail = "entry-point exits found in {} (allowed)".format(", ".join(sorted(allowed)))
    if offenders:
        report.add("C11", title, FAIL, "library code calls exit:\n" + "\n".join(offenders), detail)
    else:
        report.add(
            "C11",
            title,
            PASS,
            "exits are confined to the console entry points",
            "\n".join(guards) or detail,
        )


def check_c12_windows_only(ctx: Context, report: Results) -> None:
    title = "no Windows-only assumptions on the import path"
    patterns = {
        "CREATE_NO_WINDOW": r"CREATE_NO_WINDOW",
        "startupinfo": r"startupinfo",
        "winreg": r"\bwinreg\b",
        "msvcrt": r"\bmsvcrt\b",
        "windll": r"ctypes\.windll|windll\.",
        "os.name check": r"os\.name\s*(?:==|!=|in)",
        "platform.system()": r"platform\.system\s*\(",
        "cp936/gbk encoding": r"encoding\s*=\s*[\"'](?:gbk|gb2312|cp936|mbcs)[\"']",
        "hardcoded CRLF": r"[\"']\\\\r\\\\n[\"']",
    }
    hits: Dict[str, List[str]] = {}
    for path in _python_sources(ctx.repo):
        for number, line in enumerate(read_text(path).splitlines(), start=1):
            for label, pattern in patterns.items():
                if re.search(pattern, line):
                    hits.setdefault(label, []).append(
                        "{}:{}: {}".format(rel(path, ctx.repo), number, line.strip())
                    )
    if not hits:
        report.add(
            "C12", title, PASS, "no os.name/platform/winreg/msvcrt/GBK constructs in src/xhot"
        )
        return
    evidence = "\n".join(item for group in hits.values() for item in group)
    report.add(
        "C12",
        title,
        WARN,
        "project claims Operating System :: OS Independent; confirm these degrade on Linux/macOS:\n"
        + "\n".join("{} ({})".format(label, len(items)) for label, items in hits.items()),
        evidence,
    )


def check_c13_default_out_dir(ctx: Context, report: Results) -> None:
    title = "default output is ./xhot-out in the cwd, never the package or home"
    scratch_cwd = ctx.scratch / "cwd-check"
    scratch_cwd.mkdir(parents=True, exist_ok=True)
    env = {"PYTHONPATH": str(ctx.repo / "src")}
    code = (
        "import json;from xhot.config import Config, DEFAULT_OUT;"
        "c=Config.default();"
        "print(json.dumps({'DEFAULT_OUT':DEFAULT_OUT,'out':str(c.out_dir),"
        "'state':str(c.state_path),'paths':str(c.paths(__import__('datetime').datetime.now()))}))"
    )
    result = ctx.run([sys.executable, "-c", code], cwd=scratch_cwd, env=env, timeout=120)
    if result.returncode != 0:
        report.add("C13", title, FAIL, "importing xhot.config failed", shorten(result.stdout, 800))
        return
    try:
        payload = json.loads((result.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        report.add("C13", title, FAIL, "unexpected probe output", shorten(result.stdout, 800))
        return
    out_dir = Path(payload["out"])
    expected = (scratch_cwd / "xhot-out").resolve()
    home = Path.home().resolve()
    problems: List[str] = []
    if Path(payload["DEFAULT_OUT"]) != Path("xhot-out"):
        problems.append("DEFAULT_OUT is {!r}, expected 'xhot-out'".format(payload["DEFAULT_OUT"]))
    if Path(out_dir).resolve() != expected:
        problems.append("Config.default().out_dir is {}, expected {}".format(out_dir, expected))
    if str(out_dir).startswith(str(home)) and "xhot-out" not in Path(out_dir).name:
        problems.append("default output resolves under the home directory: {}".format(out_dir))
    package_dir = (ctx.repo / "src" / "xhot").resolve()
    if str(Path(out_dir).resolve()).startswith(str(package_dir)):
        problems.append("default output resolves inside the installed package: {}".format(out_dir))
    state = Path(payload["state"])
    if expected not in Path(state).resolve().parents:
        problems.append("state file is not inside <out>/state: {}".format(state))
    evidence = "DEFAULT_OUT={}\nout_dir={}\nstate_path={}".format(
        payload["DEFAULT_OUT"], out_dir, state
    )
    if problems:
        report.add("C13", title, FAIL, "\n".join(problems), evidence)
    else:
        report.add("C13", title, PASS, "defaults to <cwd>/xhot-out with state inside it", evidence)


# --------------------------------------------------------------------------- #
# subprocess tooling
# --------------------------------------------------------------------------- #
def _ensure_module(ctx: Context, module: str, package: str) -> Optional[Dict[str, str]]:
    """Return an env that can import *module*, installing it into the scratch dir."""
    try:
        import importlib.util

        if importlib.util.find_spec(module) is not None:
            return {}
    except (ImportError, ValueError):
        pass
    tools = ctx.scratch / "tools"
    if not _module_in_path(tools, module):
        print("        installing {} into {} (development tool)".format(package, tools))
        result = ctx.run(
            [sys.executable, "-m", "pip", "install", "--quiet", "--target", str(tools), package],
            timeout=600,
        )
        if result.returncode != 0 or not _module_in_path(tools, module):
            return None
    return {"PYTHONPATH": _join_path(str(tools))}


def _module_in_path(path: Path, module: str) -> bool:
    return (path / module).is_dir() or (path / (module + ".py")).is_file()


def _join_path(prefix: str) -> str:
    existing = os.environ.get("PYTHONPATH") or ""
    return prefix + (os.pathsep + existing if existing else "")


def _ensure_twine(ctx: Context) -> Optional[Dict[str, str]]:
    try:
        import importlib.util

        if importlib.util.find_spec("twine") is not None:
            return {}
    except (ImportError, ValueError):
        pass
    target = ctx.scratch / "twine-deps"
    if not _module_in_path(target, "twine"):
        print("        installing twine into {} (development tool)".format(target))
        result = ctx.run(
            [sys.executable, "-m", "pip", "install", "--quiet", "--target", str(target), "twine"],
            timeout=600,
        )
        if result.returncode != 0 and not _module_in_path(target, "twine"):
            return None
    return {"PYTHONPATH": _join_path(str(target))}


def read_wheel_metadata(wheel: Path) -> str:
    with zipfile.ZipFile(wheel) as archive:
        for name in archive.namelist():
            if name.endswith(".dist-info/METADATA"):
                return archive.read(name).decode("utf-8", "replace")
    raise SystemExit("wheel {} has no dist-info/METADATA".format(wheel))


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="PyPI preflight for xhot (metadata, payload, portability)."
    )
    parser.add_argument("--dist", help="check pre-built artifacts in this directory")
    parser.add_argument("--out-dir", help="scratch root (default {})".format(default_scratch()))
    parser.add_argument("--strict", action="store_true", help="treat WARN as failure")
    parser.add_argument("--json", help="also write the results as JSON to this file")
    parser.add_argument("--verbose", action="store_true", help="print evidence of passing checks")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    scratch = Path(args.out_dir).resolve() if args.out_dir else default_scratch().resolve()
    scratch.mkdir(parents=True, exist_ok=True)
    if not (REPO_ROOT / "pyproject.toml").is_file():
        print("FAIL cannot find pyproject.toml at {}".format(REPO_ROOT))
        return 1

    print("xhot PyPI preflight")
    print("  repo    : {}".format(REPO_ROOT))
    print("  scratch : {}".format(scratch))
    print("  python  : {} ({})".format(sys.version.split()[0], sys.executable))
    print("")

    if args.dist:
        dist = Path(args.dist).resolve()
        if not dist.is_dir():
            print("FAIL --dist {} is not a directory".format(dist))
            return 1
    else:
        dist = scratch / "dist"
        if dist.exists():
            shutil.rmtree(dist)
        dist.mkdir(parents=True, exist_ok=True)
    print("  dist    : {}".format(dist))
    print("")

    report = Results(verbose=args.verbose)
    ctx = Context(REPO_ROOT, scratch, dist)
    if args.dist:
        wheels = sorted(dist.glob("*.whl"))
        sdists = sorted(dist.glob("*.tar.gz"))
        ctx.wheel = wheels[0] if wheels else None
        ctx.sdist = sdists[0] if sdists else None
        if not wheels or not sdists:
            print("FAIL --dist must contain one *.whl and one *.tar.gz")
            return 1

    checks = (
        check_a1_build_and_twine,
        check_a2_metadata,
        check_a3_readme_links,
        check_a4_ci_matrix,
        check_a5_summary,
        check_a6_badge_branch,
        check_b6_wheel_payload,
        check_b7_sdist_payload,
        check_b8_runtime_artifacts,
        check_b9_filenames,
        check_b10_entry_point,
        check_b11_stale_metadata,
        check_c10_dunder_file,
        check_c11_sys_exit,
        check_c12_windows_only,
        check_c13_default_out_dir,
    )
    for check in checks:
        try:
            check(ctx, report)
        except Exception as exc:  # noqa: BLE001 - one broken check must not hide the others
            report.add(
                check.__name__,
                "check itself crashed",
                FAIL,
                "raised {}: {}".format(type(exc).__name__, exc),
            )

    failures = len(report.failures())
    warnings = report.count(WARN)
    print("")
    if warnings:
        print("ADVISORY (PyPI accepts the upload, fix before announcing)")
        for row in report.rows:
            if row["status"] == WARN:
                print("  {} {}".format(row["id"], row["title"]))
        print("")
    print("SUMMARY")
    print(
        "  PASS {:<3} WARN {:<3} FAIL {:<3} SKIP {:<3}".format(
            report.count(PASS), warnings, failures, report.count(SKIP)
        )
    )
    if failures:
        print("  failing: " + ", ".join(row["id"] for row in report.failures()))
    strict_failure = args.strict and warnings
    verdict = FAIL if (failures or strict_failure) else PASS
    print("RESULT: {} ({} check(s) run)".format(verdict, len(report.rows)))
    if strict_failure and not failures:
        print("  --strict: {} advisory warning(s) promoted to failures".format(warnings))
    print("artifacts: {}  |  {}".format(ctx.wheel or "<none>", ctx.sdist or "<none>"))

    if args.json:
        payload = {
            "verdict": verdict,
            "counts": {
                PASS: report.count(PASS),
                WARN: warnings,
                FAIL: failures,
                SKIP: report.count(SKIP),
            },
            "checks": report.rows,
            "artifacts": [str(ctx.wheel or ""), str(ctx.sdist or "")],
            "scratch": str(scratch),
        }
        Path(args.json).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print("json: {}".format(args.json))

    return 1 if (failures or strict_failure) else 0


if __name__ == "__main__":
    sys.exit(main())
