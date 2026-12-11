"""Configuration loading, validation and the derived file layout.

xhot never reads or writes a shared file under the user's home directory: the
output root defaults to ``./xhot-out`` and the velocity baseline lives inside it
(``<out>/state/xhot-state.json``), overridable with ``XHOT_STATE``.
"""

from __future__ import annotations

import copy
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

DEFAULT_REGIONS = ["worldwide", "japan", "united-states", "india", "brazil"]
DEFAULT_PLATFORMS = ["weibo", "zhihu", "bilibili-hot-search", "douyin", "toutiao", "baidu"]
DEFAULT_NITTER_INSTANCES = [
    "nitter.mie.foundation",
    "nitter.tiekoetter.is",
    "nitter.click",
]
DEFAULT_OUT = "xhot-out"
CONFIG_FILENAMES = ("xhot.json", ".xhot.json")

REGION_SLUG_CHARS = set("abcdefghijklmnopqrstuvwxyz0123456789-")
VALID_VIA = ("builtin", "muse")

#: camelCase keys from the older ``hotspot/config.json`` are accepted as aliases.
KEY_ALIASES = {
    "outDir": "out",
    "hotPlatforms": "platforms",
    "trendCount": "trend_count",
    "maxWorkers": "max_workers",
    "overallTimeout": "overall_timeout",
    "nitterInstances": "nitter_instances",
    "retentionDays": "retention_days",
}

DEFAULTS: Dict[str, Any] = {
    "via": "builtin",
    "proxy": "auto",
    "timeout": 20.0,
    "retries": 3,
    "max_workers": 4,
    "overall_timeout": 300.0,
    "regions": list(DEFAULT_REGIONS),
    "platforms": list(DEFAULT_PLATFORMS),
    "trend_count": 20,
    "archive": True,
    "retention_days": 180,
    "out": DEFAULT_OUT,
    "nitter_instances": list(DEFAULT_NITTER_INSTANCES),
    "muse": {"cli": ""},
    "watch": {
        "enabled": True,
        "from_trends": 4,
        "extra_keywords": [],
        "count": 30,
    },
}

_WATCH_DEFAULTS = copy.deepcopy(DEFAULTS["watch"])


class ConfigError(ValueError):
    """Raised when a config file (or override) is structurally wrong."""


@dataclass
class Config:
    """Validated runtime configuration."""

    via: str = "builtin"
    proxy: str = "auto"
    timeout: float = 20.0
    retries: int = 3
    max_workers: int = 4
    overall_timeout: float = 300.0
    regions: List[str] = field(default_factory=lambda: list(DEFAULT_REGIONS))
    platforms: List[str] = field(default_factory=lambda: list(DEFAULT_PLATFORMS))
    trend_count: int = 20
    archive: bool = True
    retention_days: int = 180
    out: str = DEFAULT_OUT
    nitter_instances: List[str] = field(default_factory=lambda: list(DEFAULT_NITTER_INSTANCES))
    muse: Dict[str, str] = field(default_factory=lambda: {"cli": ""})
    watch: Dict[str, Any] = field(default_factory=lambda: copy.deepcopy(_WATCH_DEFAULTS))
    #: Path the config came from (None when running on defaults).
    source_path: Optional[str] = None
    #: Keys that are not part of the schema; reported by ``xhot doctor``.
    unknown_keys: List[str] = field(default_factory=list)

    # -- construction ------------------------------------------------------ #
    @classmethod
    def default(cls) -> "Config":
        return cls.from_dict({})

    @classmethod
    def from_dict(
        cls, data: Optional[Mapping[str, Any]], *, source_path: Optional[str] = None
    ) -> "Config":
        merged = copy.deepcopy(DEFAULTS)
        unknown: List[str] = []
        for raw_key, value in (data or {}).items():
            key = KEY_ALIASES.get(str(raw_key), str(raw_key))
            if key in merged:
                if key in ("watch", "muse") and isinstance(value, Mapping):
                    merged[key].update(value)
                else:
                    merged[key] = copy.deepcopy(value)
            else:
                unknown.append(str(key))
        config = cls(
            via=str(merged["via"]),
            proxy=str(merged["proxy"]),
            timeout=float(merged["timeout"]),
            retries=_as_int("retries", merged["retries"]),
            max_workers=_as_int("max_workers", merged["max_workers"]),
            overall_timeout=float(merged["overall_timeout"]),
            regions=_as_str_list("regions", merged["regions"]),
            platforms=_as_str_list("platforms", merged["platforms"]),
            trend_count=_as_int("trend_count", merged["trend_count"]),
            archive=_as_bool("archive", merged["archive"]),
            retention_days=_as_int("retention_days", merged["retention_days"]),
            out=str(merged["out"]),
            nitter_instances=_as_str_list("nitter_instances", merged["nitter_instances"]),
            muse=_as_muse(merged["muse"], unknown),
            watch=_as_watch(merged["watch"], unknown),
            source_path=source_path,
            unknown_keys=unknown,
        )
        config.validate()
        return config

    @classmethod
    def load(
        cls,
        path: Optional[str] = None,
        *,
        env: Optional[Mapping[str, str]] = None,
        cwd: Optional[str] = None,
    ) -> "Config":
        """Load the first existing config, or return defaults.

        Search order: explicit ``path`` (must exist) -> ``XHOT_CONFIG`` ->
        ``./xhot.json`` -> ``./.xhot.json`` -> built-in defaults.
        """
        environment = os.environ if env is None else env
        explicit = path or (environment.get("XHOT_CONFIG") or "").strip()
        config = None
        if explicit:
            candidate = Path(explicit).expanduser()
            if not candidate.is_file():
                raise ConfigError("config file not found: {}".format(candidate))
            config = cls.from_file(candidate)
        else:
            base = Path(cwd) if cwd else Path.cwd()
            for name in CONFIG_FILENAMES:
                candidate = base / name
                if candidate.is_file():
                    config = cls.from_file(candidate)
                    break
        if config is None:
            config = cls.default()
        # XHOT_OUT beats the config file but not an explicit --out (applied by the CLI).
        env_out = (environment.get("XHOT_OUT") or "").strip()
        if env_out:
            config = config.replace(out=env_out)
        return config

    @classmethod
    def from_file(cls, path: Path) -> "Config":
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise ConfigError("cannot read config {}: {}".format(path, exc)) from exc
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise ConfigError("config {} is not valid JSON: {}".format(path, exc)) from exc
        if not isinstance(data, dict):
            raise ConfigError("config {} must contain a JSON object".format(path))
        data = {key: value for key, value in data.items() if not str(key).startswith("_")}
        return cls.from_dict(data, source_path=str(path))

    # -- validation -------------------------------------------------------- #
    def validate(self) -> None:
        if self.via not in VALID_VIA:
            raise ConfigError("via must be one of {}, got {!r}".format(list(VALID_VIA), self.via))
        if not isinstance(self.proxy, str):
            raise ConfigError("proxy must be a string")
        if not 1.0 <= self.timeout <= 600.0:
            raise ConfigError("timeout must be between 1 and 600 seconds, got {}".format(self.timeout))
        if not 0 <= self.retries <= 10:
            raise ConfigError("retries must be between 0 and 10, got {}".format(self.retries))
        if not 1 <= self.max_workers <= 64:
            raise ConfigError("max_workers must be between 1 and 64, got {}".format(self.max_workers))
        if not 5.0 <= self.overall_timeout <= 3600.0:
            raise ConfigError(
                "overall_timeout must be between 5 and 3600 seconds, got {}".format(
                    self.overall_timeout
                )
            )
        if not self.regions:
            raise ConfigError("regions must not be empty (use [\"worldwide\"] for the global board)")
        for slug in self.regions:
            if not slug or not set(slug.lower()) <= REGION_SLUG_CHARS:
                raise ConfigError(
                    "region {!r} is not a trends24 slug (lowercase letters, digits, dashes)".format(slug)
                )
        if any(not item for item in self.platforms):
            raise ConfigError("platforms must not contain empty ids")
        if not 1 <= self.trend_count <= 100:
            raise ConfigError("trend_count must be between 1 and 100, got {}".format(self.trend_count))
        if not 0 <= self.retention_days <= 3650:
            raise ConfigError(
                "retention_days must be between 0 and 3650, got {}".format(self.retention_days)
            )
        if not str(self.out).strip():
            raise ConfigError("out must not be empty")
        if not self.nitter_instances:
            raise ConfigError("nitter_instances must not be empty")
        if not isinstance(self.muse.get("cli"), str):
            raise ConfigError("muse.cli must be a string path (or empty)")
        watch = self.watch
        if not 0 <= int(watch["from_trends"]) <= 20:
            raise ConfigError("watch.from_trends must be between 0 and 20")
        if not 1 <= int(watch["count"]) <= 100:
            raise ConfigError("watch.count must be between 1 and 100")
        if not all(isinstance(item, str) and item.strip() for item in watch["extra_keywords"]):
            raise ConfigError("watch.extra_keywords must be a list of non-empty strings")

    # -- paths ------------------------------------------------------------- #
    @property
    def out_dir(self) -> Path:
        """Absolute output root (``~`` expanded; relative to the cwd)."""
        return Path(self.out).expanduser().absolute()

    @property
    def state_path(self) -> Path:
        """Velocity baseline file; ``XHOT_STATE`` overrides the default."""
        override = (os.environ.get("XHOT_STATE") or "").strip()
        if override:
            return Path(override).expanduser().absolute()
        return self.out_dir / "state" / "xhot-state.json"

    def paths(self, stamp, *, out_dir: Optional[Path] = None) -> Dict[str, Path]:
        """Files one run produces, named from ``stamp`` (a local datetime)."""
        root = Path(out_dir) if out_dir else self.out_dir
        base = "{:%Y-%m-%d_%H%M}".format(stamp)
        return {
            "out": root,
            "snapshot": root / "snapshot-{}.json".format(base),
            "latest": root / "latest.md",
            "daily": root / "daily" / "{}.md".format(base),
            "state": self.state_path,
        }

    # -- serialisation ----------------------------------------------------- #
    def to_dict(self) -> Dict[str, Any]:
        return {
            "via": self.via,
            "proxy": self.proxy,
            "timeout": self.timeout,
            "retries": self.retries,
            "max_workers": self.max_workers,
            "overall_timeout": self.overall_timeout,
            "regions": list(self.regions),
            "platforms": list(self.platforms),
            "trend_count": self.trend_count,
            "archive": self.archive,
            "retention_days": self.retention_days,
            "out": self.out,
            "nitter_instances": list(self.nitter_instances),
            "muse": dict(self.muse),
            "watch": copy.deepcopy(self.watch),
        }

    def replace(self, **overrides: Any) -> "Config":
        """Return a copy with validated overrides (used by the CLI)."""
        data = self.to_dict()
        for key, value in overrides.items():
            if value is not None:
                data[key] = value
        return Config.from_dict(data, source_path=self.source_path)


# --------------------------------------------------------------------------- #
# coercion helpers
# --------------------------------------------------------------------------- #
def _as_int(name: str, value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        if isinstance(value, float) and value.is_integer():
            return int(value)
        raise ConfigError("{} must be an integer, got {!r}".format(name, value))
    return value


def _as_bool(name: str, value: Any) -> bool:
    if isinstance(value, bool):
        return value
    raise ConfigError("{} must be true/false, got {!r}".format(name, value))


def _as_str_list(name: str, value: Any) -> List[str]:
    if not isinstance(value, (list, tuple)):
        raise ConfigError("{} must be a list of strings, got {!r}".format(name, value))
    items = []
    for item in value:
        if not isinstance(item, str):
            raise ConfigError("{} must be a list of strings, got {!r}".format(name, item))
        cleaned = item.strip()
        if not cleaned:
            raise ConfigError("{} must not contain empty strings".format(name))
        items.append(cleaned)
    return items


def _as_muse(value: Any, unknown: List[str]) -> Dict[str, str]:
    muse = {"cli": ""}
    if value is None:
        return muse
    if not isinstance(value, Mapping):
        raise ConfigError("muse must be an object")
    for key, item in value.items():
        if key != "cli":
            unknown.append("muse." + str(key))
            continue
        if not isinstance(item, str):
            raise ConfigError("muse.cli must be a string path")
        muse["cli"] = item.strip()
    return muse


def _as_watch(value: Any, unknown: List[str]) -> Dict[str, Any]:
    watch = copy.deepcopy(_WATCH_DEFAULTS)
    if value is None:
        return watch
    if not isinstance(value, Mapping):
        raise ConfigError("watch must be an object")
    for key, item in value.items():
        if key not in watch:
            unknown.append("watch." + str(key))
            continue
        if key == "enabled":
            watch[key] = _as_bool("watch.enabled", item)
        elif key in ("from_trends", "count"):
            watch[key] = _as_int("watch." + key, item)
        elif key == "extra_keywords":
            watch[key] = _as_str_list("watch.extra_keywords", item)
    return watch
