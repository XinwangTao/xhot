# Changelog

All notable changes to this project are documented here.
Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versioning: [SemVer](https://semver.org/).

## [Unreleased]

### Changed

- 安装方式改为 **PyPI 优先、GitHub 兜底**：README 安装段同时给出 `pip install xhot`（发布完成后
  可用）与 `pip install "git+https://github.com/XinwangTao/xhot.git"`（始终可用，适合跟进最新改动），
  并如实标注发布状态。**1.0.0 已于 2026-12-11 发布到 PyPI**。
- 新增可信发布工作流：`.github/workflows/publish.yml` 用 Trusted Publishing（OIDC）从 tag 自动发布
  到 TestPyPI / PyPI，不需要在仓库里存 API token；一次性后台配置与发布/回滚步骤见
  `docs/RELEASE.md` 的「发布到 PyPI」一节。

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

### Hardening — added

- CI 新增 `packaging` job：构建 sdist + wheel，断言 wheel 里没有 `tests/`、`docs/`、
  `integrations/`，sdist 里**有** `tests/`（含 `tests/fixtures/`）、`docs/` 与 `CHANGELOG.md`，
  最后把 wheel 装回去跑 `xhot --version` 与 `xhot doctor`。打包回归从此有 CI 覆盖，
  不再只靠发布前的人肉检查。
- `MANIFEST.in`：sdist 带上 `tests/` 与 `docs/`，从 sdist 装的用户能直接跑 `pytest`；
  wheel 仍然只含 `xhot` 包。
- `CONTRIBUTING.md`、`SECURITY.md`、`.github/ISSUE_TEMPLATE/{bug_report,feature_request}.yml`。

### Hardening — changed

- **CI 矩阵改成显式 `include`**：Ubuntu 全部固定在 `ubuntu-24.04`，Windows 用 `windows-latest`，
  py3.9 / 3.11 / 3.13 共六个组合。原先的 `ubuntu-latest` 已解析到 ubuntu-26.04，该镜像的
  setup-python 清单里没有 3.9，`pytest · ubuntu-latest · py3.9` 这格必红。
- `pyproject.toml` 改用 PEP 639 元数据：`license = "MIT"` + `license-files = ["LICENSE"]`，
  删掉 `License :: OSI Approved :: MIT License` classifier（与 SPDX 表达式不可并存），
  build 依赖提到 `setuptools>=77`。
- ruff 配置在 `ignore` 里关掉 `UP006` / `UP032` / `UP035` / `UP045`：这些规则建议 py3.10+
  才成立的新语法，和 `target-version = "py39"` 自相矛盾。`dev` extra 固定 `ruff==0.17.7`
  并加入 `build`，`ruff check src tests` 从此可以复现。
- `lint` job 去掉 `continue-on-error`：ruff 现在是必过检查，不再「可选」。
- Windows runner 设 `PYTHONIOENCODING=utf-8`（cp936 控制台会把 CJK 榜名打乱），
  这是 `docs/RELEASE.md` 早已要求、但 CI 一直没做的一条。

### Hardening — fixed

- `src/xhot/http.py`：`content_type` 赋值后从未使用（ruff F841），删除该赋值，无行为变化。
- `src/xhot/` 与 `tests/` 的机械修复：import 排序（I001）、未使用 import（`region_label`、
  测试里的 `pytest` / `Path`）、引号内多余的类型注解引号（UP037）。无功能逻辑改动。

### Publishing

- `1.0.0` is live on PyPI: <https://pypi.org/project/xhot/> (`pip install xhot`).
- `publish.yml` skips sigstore attestations: rekor returned HTTP 500 twice while
  signing, which blocked the upload before any byte reached the index. Attestations
  are optional, so the flag is documented inline; flip it back when rekor is healthy.
- README badges report the real PyPI version instead of `coming soon`.
