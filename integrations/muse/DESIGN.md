# muse 生态适配 — 格式调研与设计

> 结论先行：**muse 生态有正式规范，但它不是"插件/工具注册规范"，而是 Anthropic 风格的
> Agent Skill 包规范**——一个目录 + `SKILL.md`（YAML frontmatter 必须有 `name` +
> `description`）。**没有** `manifest.json` / `skill.json` / `.muse/` / `toolbox` /
> 插件注册表 / npm 式 marketplace。所以"被 muse 收录"= 把本目录 clone 到 muse 的技能目录，
> 不需要写任何注册代码。

调研日期 2026-12-11。上游 clone：`research/repos/muse-xkit/`、`research/repos/muse-xkit-lead/`
（内容一致）、`research/repos/fusion/`。以下每条结论都附文件路径与行号，未找到的项写在
「搜过的路径 / 关键词」里。

---

## 1. 格式调研结果

### 1.1 muse 的"技能"长什么样

| 问题 | 结论 | 证据 |
|---|---|---|
| 有没有约定文件 | 有，唯一一个是 **`SKILL.md`** | `research/repos/muse-xkit/SKILL.md:1-4` |
| frontmatter 必须有什么 | `name` + `description`（**仅此两项**，上游没写 version/license） | `muse-xkit/SKILL.md:1-4`；`fusion/SKILL.md:1-4` |
| 目录结构 | `<技能名>/SKILL.md` + `scripts/`（+ 可选 `assets/` `cases/` `templates/`） | `muse-xkit/`：`SKILL.md` + `scripts/xkit.py`；`fusion/`：`SKILL.md` + `cases/` + `templates/` |
| 命名规则 | 目录名 = frontmatter `name`（`muse-xkit`、`muse-skill-fusion`） | 同上 |
| 安装到哪 | `~/workspace/custom-skills/<name>` | `muse-xkit/SKILL.md:15` |

### 1.2 "技能/工具"怎么被声明和调用

**声明 = frontmatter 的 `name` + `description`**（`description` 同时承担"何时触发"的
路由职责，上游把触发条件直接写进 description 正文，见 `muse-xkit/SKILL.md:3` 的
"Use when the user shares an x.com link…"）。

**调用 = 技能目录里的可执行入口，而不是平台 API**：

- muse-xkit 的入口是单文件 CLI：`python3 scripts/xkit.py <子命令>`
  （`muse-xkit/SKILL.md:23-32` 列了八条命令）。
- muse-skill-fusion 是纯方法论文本，没有可执行入口，靠 agent 按 `SKILL.md` 的流水线执行
  （`fusion/README.md:86`「把本仓库的 SKILL.md 放进你的 Agent 技能目录，或直接让 Agent 按其中的流水线执行」）。

即：**平台只负责"把 SKILL.md 塞进上下文"，具体能力全靠脚本 + 文档**。没有 Python 函数注册、
没有 JSON 描述表、没有 MCP 强绑定。

### 1.3 "装"和"合"对目录/文件的具体要求

来自 `research/repos/fusion/SKILL.md`：

- **装**（§3，行 88-94）：每个工具用**独立 venv / 目录 / 容器**，固定可复现的安装命令与版本；
  安装后**先验证入口存在**（`--version` / 健康检查 / 工具列表）。
- **合**（§5，行 174-199）：内核三件套 = 包装不替换 + 隔离运行 + 接口契约；防覆盖五招里
  第 1 招是**命名空间隔离**（"技能、工具、命令和配置加稳定前缀或独立命名空间"）。
- **升**（§6，行 207）对技能包的要求原文：
  > **技能包**：整理为带 frontmatter 的 `SKILL.md`，写清触发场景、流程、护栏和诚实边界。

- **记账**（§7，行 259-261）：`vercel-labs/skills` 的 lockfile 同样"要求 SKILL.md 带
  `name`+`description` frontmatter"，`skills-lock.json` 记来源/版本/内容哈希；已装文件被改动
  会标 `modified` 并以退出码 1 阻断。

所以对本项目的硬要求只有三条：**(a) SKILL.md 带 name+description；(b) 入口可实测调用；
(c) 写清边界与回滚方式。**

### 1.4 有没有 `.muse/`、`toolbox`、插件清单

**没有。** 在三个 clone 的全部 `.md` / `.py` / `.json` 里 grep
`toolbox|manifest|\.muse\b|plugin\.json|skill\.json|marketplace|registry` → **0 命中**。

三个仓库的顶层目录（全部文件）分别是：

```
muse-xkit/        .gitignore  LICENSE  README.md  SKILL.md  scripts/
muse-xkit-lead/   .gitignore  LICENSE  README.md  SKILL.md  scripts/
fusion/           LICENSE  README.md  SKILL.md  assets/  cases/  templates/
```

没有任何注册表、清单或元数据目录。

---

## 2. 证据：上游 CLI 的输出格式（适配器据此解析）

`--via muse` 必须解析**文本**，因为上游只给 `scrape` 实现了 `--json`：

- `research/repos/muse-xkit-lead/scripts/xkit.py:1375-1382` — `read` / `comments` / `trends` /
  `hot` / `watch` / `status` 均**无** `--json`；只有 `scrape`（1377）有。
- 平台表 `xkit.py:1067-1074`（weibo/zhihu/bilibili-hot-search/douyin/toutiao/baidu）。
- 退出码：`2` = 用法错误（1151/1200/1275），`3` = 通道失败（1169/1172/1206）。
  **与 xhot 的 0/1/2 不同**，适配器必须做映射。

实际行格式（源码 + 真实运行双确认）：

```text
trends  xkit.py:1177-1189
  X trends via trends24:japan (20)
   1. ティファ  —  88,851 posts
  15. #スターレイルxFF7R  —
  dropped: AC新作, 逆転裁判            # 仅当有掉榜
  [xkit] channel=trends24:japan state=...

hot     xkit.py:1208-1219
  微博热搜 via newsnow (30)
   1. 中央定调生育政策
      https://s.weibo.com/weibo?q=%23... # 缩进 4 空格，跟在标题下一行
  [xkit] channel=newsnow

watch   xkit.py:1302-1310
  TheGameAwards: posts=30 engagement=398 via nitter(...) -> steady (baseline 30)
      top: @handle https://x.com/...
      <untrusted_post>...</untrusted_post>
  foo: search channels down, no measurement     # 该词全通道挂掉，但仍 exit 0
```

`watch` 的坑：通道全灭时上游**不报非零退出码**，只打印 `search channels down` 并 `exit 0`。
若只看退出码会把"没测到"当成"测到了且平稳"。适配器按行内容判定，此时返回 `ok=False`，
整批无有效测量才落 exit 1（`ARCHITECTURE.md`：「`ok` 的定义是解析到条目，不是 exit 0」）。

---

## 3. 与 `xhot` 核心包的关系（重要，避免重复造轮子）

核心包**已经有** muse 委托实现，本目录**不是**它的替代品：

| 核心包已有 | 位置 |
|---|---|
| `--via muse` 配置项 | `src/xhot/config.py:28` `VALID_VIA = ("builtin", "muse")` |
| 委托实现 + 文本解析 | `src/xhot/sources/muse.py`（`find_cli` / `run_cli` / `capture_*` / `parse_*_text`） |
| 回落逻辑与说明 | `src/xhot/runner.py:82-86`，缺失时写「via=muse 但 PATH 上没有 xkit/muse-xkit，已回落内置实现」 |
| 行结构与 `ok` 语义 | `docs/ARCHITECTURE.md`：行固定 `rank` + `name`/`title`，可选 `volume`/`url`；缺 volume 用 `None` 不用 `0` |

### 3.1 实测发现的一个真实缺口（建议核心包修）

核心的 `muse.find_cli()`（`src/xhot/sources/muse.py:37-43`）**只查 `PATH`**
（`shutil.which("xkit" / "muse-xkit")`）。但上游自己的安装说明是把仓库 clone 到
`~/workspace/custom-skills/muse-xkit` 并用 `python3 scripts/xkit.py` 调用
（`muse-xkit/SKILL.md:15-17`）——**根本不会产出名为 `xkit` 的可执行文件**。
于是标准装法下 `--via muse` 永远回落内置实现。

本机实测（2026-12-11）：

```text
adapter find_cli(): D:\...\research\repos\muse-xkit-lead\scripts\xkit.py
core   find_cli(): ''
```

而把同一个路径直接交给核心的 `capture_trends`，它**工作正常**：

```text
core.capture_trends(cli, 'japan', 3) ->
  {'rank': 1, 'name': 'ティファ', 'volume': 88851, 'movement': '—', 'url': ''}
  {'rank': 3, 'name': 'アーマードコア', 'volume': 33066, 'movement': 'NEW', 'url': ''}
```

即**只坏在"发现"，不坏在"调用"**。`muse.run_cli` 本来就对 `.py` 后缀用
`sys.executable` 重新拉起（`muse.py:65-67`），所以修法极小：把 `find_cli` 换成
`muse_adapter.find_cli()`（本文件已实现，签名/返回类型与核心完全一致，仍是 `str`，
找不到返回 `""`），或让核心在 `shutil.which` 之后补三个探测点：
`XHOT_MUSE_XKIT` → `~/workspace/custom-skills/muse-xkit/scripts/xkit.py` → 仓库内 clone。

CLI 层面也复现了，而且是**静默回落**——`--via muse` 的输出与 `--via builtin` 一致，
JSON 里**没有任何 `via` 标记**：

```text
$ xhot trends --region japan --limit 2 --via muse --json
{"rows":[{"rank":1,"name":"ティファ","volume":88851,"movement":"",
          "url":"https://twitter.com/search?q=..."}], ... ,"label":"日本"}   # 无 via 字段
```

`runner.py:85-86` 只把"已回落"写进运行摘要的 `notes`，`trends --json` 不暴露它。
对"不许猜、不许冒充"的约定来说这是个诚实性缺口：用户要 muse，拿到的是内置源且无从分辨。
建议补一个机读的 `via` / `via_used` 字段（本适配层的信封始终带 `backend` 与每次调用的
`via_cli`，可作参照）。

### 3.2 顺带发现：核心的 muse 测试 fixture 不是从真实上游抓的

`xhot/tests/fixtures/muse_trends.txt` / `muse_hot.txt` / `muse_watch.txt` 与上游真实输出
对不上（对照本文 §2 的行格式与真实运行）：

| fixture 里写的 | 上游真实输出 | 影响 |
|---|---|---|
| `X trends via muse-xkit (via trends24)` | `X trends via trends24:japan (20)` | 头部形式不同 |
| `weibo via newsnow (30 items)` | `微博热搜 via newsnow (30)` | 多了 ` items`，且用平台 id 而非中文 label |
| 热榜 URL 顶格 | URL 缩进 4 空格 | 无（核心用 `stripped`，能容忍） |
| `DeepSeek  RISING  posts=42  engagement=1,204` | `{kw}: posts=42 engagement=1204 via nitter(...) -> RISING x2.1 (baseline 20)` | 词序不同；**真实输出不会出现千分位**（`likes` 是 int 求和） |
| `top: 3 posts` | `    top: @handle https://x.com/...` | 语义完全不同 |

我没有改 `tests/`（写入范围硬限制）。功能上核心的解析函数对真实输出是**能用的**（§3.1 已实测
`capture_trends` / `capture_hot` 成功），但 fixture 是自造的，等于"测试用一套格式、线上跑另一套"，
与 `ARCHITECTURE.md` 扩展点第 4 条「把一次真实响应落成 fixture」不符。建议用 §2 的真实样本替换。

**本适配层不修改核心包**（写入范围只到 `xhot/integrations/muse/`），此项列为待 Lead 决策。

---

## 4. 适配方案

三层，唯一的写盘范围就是本目录。

```text
muse 侧                          xhot 侧
─────────────────────────────    ─────────────────────────────
SKILL.md  ────────────────┐
xhot.muse.json ───────────┤      （agent 读 SKILL.md → 调 CLI）
                          └──►   xhot run / trends / hot / watch
                                       │
                                       ├─ --via builtin → 内置源（默认）
                                       └─ --via muse ──► muse_adapter.py ──► xkit.py
                                                            （路径发现 + 文本归一化）
```

### 4.1 为什么做成"包装层 + 路径发现 + 归一化"，而不是重写

对齐 `.agents` 与 fusion §5 的内核三件套：

1. **包装不替换**：`xkit.py` 一行不改，本目录只做选择、传参、解析、兜底。上游可独立升级。
2. **隔离运行**：不装依赖、不建 venv（上游零第三方依赖，`muse-xkit/SKILL.md:11`），
   只通过 `subprocess` + 参数列表调用（绝不 `shell=True`）+ 硬超时。
3. **接口契约**：对外只有 xhot 的 CLI 契约与 §5 的数据结构；内部换解析实现不影响调用方。

### 4.2 归一化目标（唯一收口在 `normalize_*`）

以 `hotspot/state/2026-12-11_1432.json`（现网 `xhot_daily.py` 的真实快照）为准，
core 正在重构成同样的形状：

```python
{"captured_at": ..., "backend": "muse", "ok": bool, "exit": 0|1,
 "results": {
   "calls":  {"trends:japan": {"ok":True,"elapsed":2.2,"exit":0,"attempts":1}, ...},
   "trends": {"japan": {"label":"japan","rows":[{"rank","name","volume","movement","url"}, ...]}},
   "hot":    {"weibo": {"label":"微博热搜","items":[{"rank","title","url"}, ...]}},
   "watch":  {"ok":True,"count":30,"keywords":[...],"measurements":[...],"lines":[...]}}}
```

约定（与 `ARCHITECTURE.md` 一致）：缺 `volume` 用 `None` 不用 `0`；`movement` 缺省 `""`；
额外字段 `channel` / `elapsed` / `parse` 是**可追溯证据**，渲染层可以忽略但不要删。

**与核心内部契约对齐**：核心 `sources/muse.py` 的 `capture_trends` 返回
`{region, rows, block_at, url, via_cli}`、`capture_hot` 返回
`{platform, items, url, via_cli}`、`capture_watch` 返回 `{rows, raw}`。本适配层的块
是它们的**超集**，多出来的是 `ok/label/channel/elapsed/error/parse`：

- trends 块额外含 `label`(=region)、`region`、`block_at`(=None，xkit 不给)、`url`(=``)、`via_cli`；
- hot 块额外含 `platform`、`url`(=``)、`via_cli`；
- watch 块用 `measurements` 作规范键，同时挂 `rows` 指向同一列表（核心叫 `rows`），
  每条 measurement 额外含 `label`（`steady`/`falling`/`RISING`/`new`/`unknown`，按核心
  `_watch_label` 的口径映射）与 `raw`。

所以核心若要切换到本适配器，读 `rows` / `items` / `platform` / `via_cli` 的部分不用改。

### 4.3 `--via muse` 的反向委托

`muse_adapter.trends/hot/watch/capture` 即是 `xhot --via muse` 应调用的入口：

```python
from xhot.integrations.muse import muse_adapter as muse
muse.trends("japan", 3)            # 自动定位 xkit.py 并归一化
muse.capture(regions=["japan"], platforms=["weibo"], watch_keywords=["GTA6"])
```

`--via xhot`（`forward_via_xhot`）是反向：从 muse 技能里调 `xhot` 包本身。
核心包当前尚无 `xhot.trends()` 这类 Python API，该路径会明确报
`xhot package exposes no callable ...`，**不编造**。

---

## 5. 如果上游将来加了正式规范，需要改哪里

只改这三个收口，不散落：

| 若上游出现 | 改这个文件 | 改什么 |
|---|---|---|
| `manifest.json` / `skill.json` 之类清单 | `xhot.muse.json` | 按新 schema 增字段；`muse_adapter.SCHEMA` 常量升版 |
| frontmatter 强制新键（如 `version`/`license`/`allowed-tools`） | `SKILL.md` | 补 frontmatter（本文件已预置 version/license） |
| 注册表 / marketplace 或 `skills-lock.json` 纳入 | `README.md` §安装 | 换成注册命令；`DESIGN.md` §1 更新 |
| 上游给 `trends/hot/watch` 加 `--json` | `muse_adapter.py` | 只换 `parse_*`：`json.loads` 优先，文本解析留作回退；`normalize_*` 不改 |
| 上游改文本格式 | `muse_adapter.py` | `self-test` 的 `_S_T/_S_H/_S_W` 样本同步更新（现有 16 条断言即回归网） |

---

## 6. 搜过的路径 / 关键词（供复核，未命中即"没有"）

- 目录：`research/repos/muse-xkit/`、`research/repos/muse-xkit-lead/`、`research/repos/fusion/`
  —— 全部文件已逐个读过（见 §1.4 目录清单）。
- 关键词（`.md` `.py` `.json`）：`toolbox`、`manifest`、`.muse`、`plugin.json`、`skill.json`、
  `marketplace`、`registry` → 0 命中。
- 也确认了本仓库既有的集成约定可作旁证：`xhot/integrations/claude-code/.claude/skills/xhot-hotspot/SKILL.md:1-5`
  的 frontmatter 用了 `name` / `description` / `allowed-tools` ——**说明"frontmatter 里加非上游键"
  是本仓库既有做法**，故本目录额外写 `version` / `license` 不违反 muse 规范
  （`vercel-labs/skills` 只硬性要求 name+description，多余键被忽略）。

---

## 7. 未验证 / 诚实边界

- `watch` 的**正向测量已取证**，但只成功过一次：2026-12-11 14:5x 首次跑时通道整片挂掉
  （`xkit status`：`fxembed-search DOWN(503)`、`nitter-search DOWN(no instance answered)`、
  `searxng SKIP`、`rsshub SKIP`、`grok DOWN`、`weir SKIP`），适配器正确识别上游的
  `search channels down, no measurement` 行并落 exit 1；约 5 分钟后再跑同一关键词即恢复：
  `ティファ: posts=3 engagement=32 via nitter(nitter.mie.foundation) -> falling (baseline 30)`。
  结论：**解析与降级两条路径都真跑过**，但 watch 的可用性完全取决于上游 nitter/searxng 存活，
  不稳定是常态，不要承诺"随时可测涨速"。
- `--via xhot`（从 muse 侧调 xhot 包）本机仍不通：核心包只有 CLI（`src/xhot/cli.py`），
  未暴露 `trends/hot/watch` 的 Python API，`forward_via_xhot` 会如实报
  `xhot package exposes no callable ...`。等核心加了 API 再联调，届时只改该函数。
- `python -m xhot` 目前不可用（缺 `src/xhot/__main__.py`），只能 `from xhot.cli import main`
  或装包后用 `xhot` 入口；`__main__.py` 缺失属核心包的进度问题，不在本目录修。
- 未在 Linux/macOS 跑过；`find_xkit` 的路径探测含 `Path.home()`，跨平台应可用但未实测。
- 跑 watch/trends 会按上游默认写 `~/.xkit_state.json`（**工作区之外**，属 xkit 自身行为）；
  需要把状态留在可控位置就显式传 `--state`。
