# xhot

[![ci](https://github.com/XinwangTao/xhot/actions/workflows/ci.yml/badge.svg)](https://github.com/XinwangTao/xhot/actions/workflows/ci.yml)
[![python](https://img.shields.io/badge/python-3.9%20%7C%203.11%20%7C%203.13-blue)](https://github.com/XinwangTao/xhot)
[![license](https://img.shields.io/badge/license-MIT-green)](https://github.com/XinwangTao/xhot/blob/master/LICENSE)
[![dependencies](https://img.shields.io/badge/dependencies-0-brightgreen)](https://github.com/XinwangTao/xhot)
[![pypi](https://img.shields.io/pypi/v/xhot.svg)](https://pypi.org/project/xhot/)
[![downloads](https://img.shields.io/pypi/dm/xhot.svg)](https://pypi.org/project/xhot/)

零依赖抓取 **X（Twitter）趋势榜**、**中文平台热榜** 与 **关键词涨速**，输出一份 Markdown 日报 + 原始 JSON 快照。
不用 X API key、不登录任何账号、不装第三方库，只用 Python 标准库（urllib / re / json / subprocess），Python ≥ 3.9。

> **English abstract.** `xhot` is a zero-dependency (stdlib-only) Python package that captures
> X trend boards via trends24, Chinese hot lists via newsnow, and keyword velocity via public
> Nitter instances. Every source is isolated: a failing channel is reported as `FAIL` with its
> reason instead of aborting the run. It writes an atomic JSON snapshot, a Markdown digest
> (`latest.md`, optional `daily/` archive) and keeps its velocity baseline inside the output
> directory — never in your home folder. CLI: `xhot run|trends|hot|watch|status|doctor`.

## 特点

- **零第三方依赖**：运行时依赖为空（`pyproject.toml` 里 `dependencies = []`），装完不拉任何包；自己实现 trends24 / newsnow / nitter 三个源，不 vendor `xkit.py`。
- **失败隔离**：每个源独立运行，一个挂掉只写 `FAIL + 原因`，其余照常出结果；`ok` 的判据是**解析到条目**，空榜一律 `FAIL`。
- **如实标注**：抓不到就写抓取失败，不补全、不编造数据。
- **状态自持**：涨速基线默认 `<out>/state/xhot-state.json`（`XHOT_STATE` 可覆盖），绝不写用户 home 下的共享文件。
- **原子写**：所有产物先写 `.tmp`（带 pid）再 `os.replace`，崩溃不会留下半截文件。
- **可编程**：`capture()` 返回普通 dict，`render_digest()` 直接把同一份数据渲染成 Markdown；`python -m xhot` 与 `xhot` 等价。
- **可选委托上游**：`--via muse` 时优先委托 muse 技能的 `xkit`（顺序：配置 `muse.cli` → `XHOT_MUSE_CLI` → PATH → 常见 checkout 里的 `scripts/xkit.py`）；找不到就回落内置实现，并在 stderr 与结果的 `via`/`muse_cli` 字段里如实写明。

## 安装

```bash
# 从 PyPI 安装（推荐）
pip install xhot

# 或从源码安装（始终可用，适合跟进最新改动）
pip install "git+https://github.com/XinwangTao/xhot.git"

# 或克隆后本地安装（开发用，会一并装 pytest / ruff / build）
git clone https://github.com/XinwangTao/xhot
cd xhot && pip install -e ".[dev]"
```

装完 `xhot --version` 与 `python -m xhot --version` 都会打印 `xhot <版本号>`（当前 `xhot 1.0.0`）；没有 console script 时用后者。

已发布：<https://pypi.org/project/xhot/> · TestPyPI 尚未配置（它是独立账号体系，演练发布暂时用源码分支）。

## 快速开始

```bash
xhot run                 # 抓一轮：写 snapshot-*.json + latest.md + daily/ 存档
xhot run --watch DeepSeek,"Nintendo Switch 2"            # 临时追加涨速关键词
xhot run --format md                                     # 抓完把日报直接打到 stdout
xhot run --format json                                   # 只输出结构化结果，不写任何文件
xhot trends --region japan --limit 5
xhot hot --platform weibo
xhot watch DeepSeek "Nintendo Switch 2"
xhot status              # 配置、路径、最近一次运行的每源状态
xhot doctor              # 环境 / 配置 / 写权限 / 三个通道连通性自检
python -m xhot run       # 与 xhot run 完全等价（没装 console script 时可用）
```

`run` 的额外参数：`--watch K1,K2` 可重复且会与配置里的 `watch.extra_keywords` **合并**（同时把 watch 打开）；
`--format md|json`：`md` 打印 Markdown 日报，`json` 打印结构化结果且**不写文件**（`--json` 等价于 `--format json`）。

国内网络直连 trends24 会被 Cloudflare 403、nitter 直连超时，跑之前设代理（或让 `auto` 探测本地 7890/7897）：

```bash
HTTPS_PROXY=http://127.0.0.1:7890 xhot run
xhot run --proxy http://127.0.0.1:7890
xhot run --proxy none            # 强制直连（newsnow 本来就直连）
```

`xhot run` 的退出码：`0` 至少一个源成功、`1` 全部失败、`2` 配置/用法错误——适合直接挂在 cron / 计划任务上。

### Python API

```python
from xhot import Config, capture, render_digest

cfg = Config.load()                    # 默认值，或 ./xhot.json、$XHOT_CONFIG
result = capture(cfg)                  # 抓取 + 写文件，返回 dict
print(result["summary"])               # {"ok": 12, "total": 12} = 5 地区 + 6 平台 + watch
print(render_digest(result))           # 同一份数据渲染 Markdown（不落盘）

# 只要数据、不写文件
board = capture(Config.from_dict({"out": "."}), regions=["worldwide"], platforms=[], write=False)
```

`capture()` 的返回结构（也是 snapshot JSON 的内容）：

| 键 | 内容 |
|---|---|
| `calls` | 每个源 `{ok, elapsed, attempts, error?, kind?}` |
| `trends` | 每个地区 `{label, rows[], block_at, url, error}` |
| `hot` | 每个平台 `{label, items[], updated_at, url, error}` |
| `watch` | `{keywords[], rows[], count, error}`，每行带 `posts/engagement/label/ratio/baseline` |
| `delta` | 与上一份快照对比：`fresh/dropped/grown/comparable/hours` |
| `summary`, `paths`, `proxy`, `via`, `notes` | 汇总、产物路径、实际代理、实际实现、说明 |

## 产物布局

```
xhot-out/
  snapshot-2026-12-11_1450.json     # 原始快照：解析结果 + 每源状态（无原文 HTML）
  latest.md                          # 最近一次的日报（每次覆盖）
  daily/2026-12-11_1450.md           # 存档，默认保留 180 天（--no-archive 可关）
  state/xhot-state.json              # 涨速基线（原子写；XHOT_STATE 可覆盖）
```

## 配置

查找顺序：`--config`（必须存在）→ `$XHOT_CONFIG` → `./xhot.json` → `./.xhot.json` → 内置默认值。
输出目录优先级：`--out` > `$XHOT_OUT` > 配置 `out`（兼容旧名 `outDir`）> `./xhot-out`。
其余环境变量：`XHOT_STATE`（涨速基线路径）、`XHOT_PROXY`（`auto` 模式下优先于 `HTTPS_PROXY`）、
`XHOT_MUSE_CLI`（muse CLI 路径，优先级低于 `muse.cli`、高于 PATH 与自动发现）。

`--via muse` 的实际效果可在 `xhot status` / `xhot doctor` 里核对：`status` 会打印「通道（via）」，
JSON 里有 `via_resolved` / `muse_cli` / `muse_cli_source`；回落时 stderr 会有一行
`[xhot] muse CLI not found, falling back to builtin`。

```json
{
  "via": "builtin",
  "proxy": "auto",
  "timeout": 20,
  "retries": 3,
  "max_workers": 4,
  "overall_timeout": 300,
  "regions": ["worldwide", "japan", "united-states", "india", "brazil"],
  "platforms": ["weibo", "zhihu", "bilibili-hot-search", "douyin", "toutiao", "baidu"],
  "trend_count": 20,
  "archive": true,
  "retention_days": 180,
  "out": "xhot-out",
  "nitter_instances": ["nitter.mie.foundation", "nitter.tiekoetter.is", "nitter.click"],
  "muse": {"cli": ""},
  "watch": {"enabled": true, "from_trends": 4, "extra_keywords": [], "count": 30}
}
```

| 字段 | 含义 |
|---|---|
| `via` | `builtin` 用内置实现；`muse` 优先委托 `xkit`/`muse-xkit`，找不到就回落 |
| `proxy` | `auto`（`XHOT_PROXY`/`HTTPS_PROXY` → 探测 127.0.0.1:7890/7897）、`none` 强制直连、或 `http://host:port` |
| `timeout` / `retries` | 单次请求超时秒数 / 网络错误重试次数（退避 1s、2s、4s…） |
| `max_workers` | 线程池并发数（趋势与热榜并行） |
| `overall_timeout` | 一轮抓取的总时限，超时未完成的源记为 `FAIL（timeout）` |
| `regions` | 要抓的 trends24 地区 slug（`worldwide`、`japan`、`united-kingdom`…） |
| `platforms` | newsnow 平台 id（`weibo`、`zhihu`、`bilibili-hot-search`、`douyin`、`toutiao`、`baidu`…） |
| `trend_count` | 每个地区保留多少条 |
| `archive` | 是否写 `daily/` 存档 |
| `retention_days` | 快照/存档保留天数；`0` 关闭清理 |
| `out` / `outDir` | 输出根目录（相对 cwd 或绝对路径；`outDir` 是旧配置的别名） |
| `nitter_instances` | Nitter 实例轮询顺序（已知只有 `nitter.mie.foundation` 稳定） |
| `muse.cli` | muse CLI 的显式路径（`xkit` 可执行文件或仓库里的 `scripts/xkit.py`）；空 = 自动查找 |
| `watch.from_trends` | 从趋势榜头部自动取几个词跟涨速 |
| `watch.extra_keywords` | 额外长期跟踪的词 |
| `watch.count` | 每个词在 Nitter 采样多少帖（也是 posts 的上限） |

## 数据来源

| 能力 | 通道 | 说明 |
|---|---|---|
| X 趋势榜（全球 + 分地区） | `https://trends24.in/<region>/` | 抓 `<ol class=trend-card__list>`：名称 + `data-count` 发帖量；直连 403，**必须代理** |
| 中文热榜 | `https://newsnow.busiyi.world/api/s?id=<平台>` | **必须带浏览器 UA**，否则 403；直连比走代理稳；`extra` 只有图标，**没有热度数值** |
| 关键词涨速 | 公开 Nitter 实例搜索 | 解析 `/<user>/status/<id>` 与互动数；轮询实例表，识别 bot 墙；已知只有 `nitter.mie.foundation` 稳定 |

## 行为细节

- **重试**：仅网络类错误（连接失败/超时/5xx/429）重试，指数退避 1s/2s/4s；解析类错误（页面结构变了、bot 墙）不重试——同样的字节重试不会变好。
- **代理隔离**：代理在每个 client 上解析一次并显式传给 urllib，环境变量不会在直连与代理之间混用；newsnow 固定直连。
- **涨速**：每个词的历史 posts 存进基线，与历史中位数比，输出 `new` / `RISING` / `steady` / `falling`；第一次运行只建立基线。Nitter 的 `--count` 是采样上限，帖子数到顶时涨速主要看 engagement。
- **`pythonw` 兼容**：stdout/stderr 为 `None` 时自动指向 `devnull`，日志与退出码照常工作。

## 局限

- 不登录、只读，抓的是**公开**趋势与热榜，抓不到私域内容。
- 三个通道都是第三方免费服务，会月月变；`采集状态` 表就是"今天为什么少了某块"的答案。
- trends24 的发帖量是上游估算值，不等于精确统计；上游趋势页约 50 分钟才刷新一次，间隔太短的两次抓取看不出变化。
- 中文热榜来自聚合接口（newsnow），榜位可能与官网略有差异，且没有热度数值。
- 公开 Nitter 实例大面积失效，只剩个别实例可用；全部挂掉时关键词涨速记为 `FAIL`，不影响趋势与热榜。

## 开发

```bash
python -m pytest tests -q          # 离线可跑，fixtures 是线上抓一次存下来的样本
ruff check src tests               # 可选
python -m build                    # 构建 sdist/wheel
```

CI 在 Ubuntu + Windows 上跑 Python 3.9 / 3.11 / 3.13 的 `pytest` + `python -m xhot --version` 冒烟（见 `.github/workflows/ci.yml`）。
`python -m pytest tests -q` 不需要联网：fixtures 是线上抓一次存下来的真实样本。

## Integrations

- muse 生态适配：见 `integrations/muse/README.md`。
- Claude Code 适配：见 `integrations/claude-code/README.md`。

`integrations/` 不参与打包（`pyproject.toml` 的 `packages.find` 只收 `src/xhot*`）。

## License

MIT，见 [LICENSE](https://github.com/XinwangTao/xhot/blob/master/LICENSE)。
