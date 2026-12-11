# Changelog

All notable changes to this project are documented here.
Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versioning: [SemVer](https://semver.org/).

## [1.0.0] - 2026-12-11

### Added

- `xhot` package with a stdlib-only HTTP layer: browser User-Agent, proxy resolution
  (`auto` probes 127.0.0.1:7890/7897), classified errors, retries with exponential backoff
  (network/5xx/429 only — parse errors are never retried).
- Built-in channels:
  - `trends24` — X trend boards per region, `data-count` post counts, rank movement derived
    from the previous hourly block, bot/Cloudflare failures surfaced as `FAIL`.
  - `newsnow` — Chinese platform hot lists with titles and links (no heat numbers upstream).
  - `nitter` — keyword search across a configurable instance table with bot-wall detection.
- `--via muse` delegation to the muse skill's `xkit` CLI, located via config `muse.cli`,
  `XHOT_MUSE_CLI`, `PATH`, or `scripts/xkit.py` in the usual checkouts (the muse skill is not
  installed as an executable). The resolved channel is reported in the result/snapshot
  (`via`, `via_source`, `muse_cli`), in `xhot status` / `xhot doctor`, and a fallback prints
  `[xhot] muse CLI not found, falling back to builtin` to stderr.
- The muse child process is given a `--state` under `<out>/state/` (temp dir on read-only runs)
  so delegation never writes the user's home baseline.
- Runner: per-source failure isolation, parallel capture (`ThreadPoolExecutor`), overall
  timeout guard, `ok` == entries parsed, atomic snapshot/digest writes, baseline state,
  snapshot-to-snapshot delta, retention pruning.
- Markdown digest: global top 10, changes since the previous run, per-region boards, Chinese
  hot lists, keyword velocity, per-source status table.
- CLI subcommands: `run`, `trends`, `hot`, `watch`, `status`, `doctor` (all with `--json`).
- `run --watch K1,K2` (repeatable, merged with config `watch.extra_keywords`) and
  `run --format md|json` (`json` prints the structured result to stdout and writes no files).
- `python -m xhot` entry point; `XHOT_OUT` selects the output root (`--out` still wins) and the
  legacy camelCase config keys (`outDir`, `hotPlatforms`, `trendCount`, …) are accepted.
- Public API: `capture()`, `render_digest()`, `Config`, `__version__`.
- Offline test suite (parsers against captured fixtures, rendering, state, config, HTTP retry
  policy, orchestration, CLI) and a GitHub Actions matrix (Ubuntu/Windows × py3.9/3.11/3.13).

### Notes

- Output defaults to `./xhot-out`; the velocity baseline stays under `<out>/state/` and is
  overridable with `XHOT_STATE` — nothing is written to the user's home directory.
- `newsnow` is fetched directly even when a proxy is configured (it is more stable that way on
  the networks this package was built on).
