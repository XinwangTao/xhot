# xhot × muse 适配层

把 `xhot` 包成 muse 能收录和调用的技能，反过来也能让 xhot 委托 muse-xkit 取数据（`--via muse`）。

一句话：**muse 侧只认「目录 + `SKILL.md`」，不认插件清单** —— 所以本目录就是把
「可实测的入口 + 写清边界的文档 + 机读描述」三件东西凑齐，不需要写任何注册代码。

- 格式调研与证据、设计取舍 → [`DESIGN.md`](DESIGN.md)
- 给 agent 读的技能说明 → [`SKILL.md`](SKILL.md)
- 机读描述（命令/参数/输出契约/退出码/环境变量）→ [`xhot.muse.json`](xhot.muse.json)
- 适配器本体 → [`muse_adapter.py`](muse_adapter.py)

---

## 30 秒验证（不联网）

```bash
python muse_adapter.py self-test     # 3 个解析器 / 16 条断言，0 依赖
# -> SELF-TEST OK  (3/3 parsers, 16 assertions, find_cli=<找到的 xkit.py 或 <absent>>)

python muse_adapter.py --version
# -> muse_adapter.py 0.1.0 (schema xhot.muse/1)
```

联网自检（定位上游 + 通道健康矩阵，约 25 秒）：

```bash
python muse_adapter.py doctor
# OK   xkit_path        D:\...\research\repos\muse-xkit-lead\scripts\xkit.py
# OK   xkit_status
# DOWN xhot_package     No module named 'xhot'     <- 只是说 xhot 包没装，不影响 muse 方向
```

只用标准库；Python 3.9+ 即可（本机 3.11.7 实测）。

---

## 装进 muse

muse 的技能就是"一个目录 + `SKILL.md`"（证据见 `DESIGN.md` §1）。三选一：

**A. 作为独立技能目录（推荐）**

```bash
git clone <xhot-repo> "$HOME/workspace/custom-skills/muse-xhot"
# 若只想装这一层：把本目录整体复制过去即可
#   cp -r xhot/integrations/muse "$HOME/workspace/custom-skills/muse-xhot"
python "$HOME/workspace/custom-skills/muse-xhot/muse_adapter.py" self-test
```

**B. 跟着 xhot 仓库走**（默认就在 `xhot/integrations/muse/`，无需额外动作）

**C. 只装 xhot 本体**：`pip install .` 后直接用 `xhot` CLI；本适配层只在
「想走 muse 通道」或「muse 要收录」时才需要。

装完自检三条：目录名 == `SKILL.md` 的 `name`（`muse-xhot`）；`self-test` 退出码 0；
`doctor` 能报出 `xkit_path`。

---

## 怎么用

### 给 muse / agent（声明与路由都写在 `SKILL.md`）

```bash
python muse_adapter.py trends --region japan --limit 10 --json
python muse_adapter.py hot weibo --limit 10 --json
python muse_adapter.py watch GTA6 --count 30 --json
python muse_adapter.py capture --regions japan --platforms weibo --json
```

### 给 xhot（`--via muse` 的委托实现）

```python
from muse_adapter import trends, hot, watch, capture

r = trends("japan", 3)
r["rows"]
# [{'rank': 1, 'name': 'ティファ', 'volume': 88851, 'movement': '—', 'url': ''},
#  {'rank': 2, 'name': 'リメイク', 'volume': 106890, 'movement': '—', 'url': ''},
#  {'rank': 3, 'name': 'アーマードコア', 'volume': 33066, 'movement': '—', 'url': ''}]

env = capture(regions=["japan"], platforms=["weibo"], limit=2)
env["results"]["calls"]
# {"trends:japan": {"ok": true, "elapsed": 2.21, "exit": 0, "attempts": 1},
#  "hot:weibo":    {"ok": true, "elapsed": 5.33, "exit": 0, "attempts": 1}}
```

`muse_adapter.find_cli()` 是核心包 `xhot.sources.muse.find_cli()` 的**可直接替换版**
（同签名、同返回类型），额外补了文件系统探测 —— 见下节。

---

## 实测记录（2026-12-11，本机，Python 3.11.7）

| 命令 | 结果 | 退出码 |
|---|---|---|
| `self-test` | `SELF-TEST OK (3/3 parsers, 16 assertions, …)` | 0 |
| `trends --region japan --limit 3` | `trends japan via trends24:japan (3) 6.89s` + 3 行（ティファ 88,851 posts …） | 0 |
| `hot weibo --limit 3 --json` | `label=微博热搜 ok=true channel=newsnow elapsed=1.58` + 3 条带真链 | 0 |
| `capture --regions japan --platforms weibo --limit 2` | `schema=xhot.muse/1 backend=muse ok=True exit=0`，两块都 ok | 0 |
| `watch ティファ --count 3 --json` | `posts=3 engagement=32 via nitter(nitter.mie.foundation) -> falling (baseline 30)` + top 帖 | 0 |
| `watch ティファ --count 5 --json`（首次，5 分钟前） | `ok=false, channels_down=['ティファ']`（上游搜索链整片挂掉） | 1 |
| `status` | `fxembed-search DOWN(503)` `nitter-search DOWN` `searxng SKIP` `rsshub SKIP` `grok DOWN` `weir SKIP` | 0 |

`watch` 那两行放一起看才准确：**降级路径与正向路径都真跑过**。第一次上游搜索链整片挂掉
（fxembed-search 503、nitter 无实例应答、searxng/rsshub 未配置），适配器识别出上游的
`search channels down, no measurement` 行并落 `exit 1`；几分钟后再跑同一关键词就恢复了，
拿到真实 `posts` / `engagement` / 基线判级。所以 watch 的可用性完全取决于上游 nitter/searxng
是否活着——**不稳定是常态，不要承诺"随时可测涨速"**。

核心包实测（同一台机，`PYTHONPATH=src`）：

| 命令 | 结果 | 退出码 |
|---|---|---|
| `from xhot.cli import main; main(['trends','--region','japan','--limit','3','--json'])` | 3 行，带 `url: https://twitter.com/search?q=...`、`block_at`、`blocks: 24`、`label: 日本` | 0 |
| 同上但加 `--via muse` | **输出与内置源完全一致**，JSON 里没有 `via` 字段（静默回落） | 0 |


---

## 与 xhot 核心包的关系（重要）

核心包**已经有** muse 委托（`src/xhot/sources/muse.py`，`--via muse` 由 `config.VALID_VIA` 控制）。
本目录是它的**外层包装 + 更严的解析 + 路径发现**，不是替代品。

实测发现一个真实缺口：核心的 `find_cli()` **只查 `PATH`**，而上游的标准装法是
clone 到 `~/workspace/custom-skills/muse-xkit` 后用 `python3 scripts/xkit.py` 调用，
**不产生 `xkit` 可执行文件**，于是 `--via muse` 永远回落内置实现。

```text
adapter find_cli(): D:\...\research\repos\muse-xkit-lead\scripts\xkit.py
core   find_cli(): ''
```

而把同一路径交给核心的 `capture_trends`，它工作正常（返回上面那 3 行）——**只坏在"发现"，
不坏在"调用"**。修法：让核心的 `find_cli` 在 `shutil.which` 之后补
`XHOT_MUSE_XKIT` → `~/workspace/custom-skills/muse-xkit/scripts/xkit.py` → 仓库内 clone，
或直接改用 `muse_adapter.find_cli()`。

**本适配层没有修改核心包**（写入范围仅本目录），此修复待 Lead 决策。

另外两个顺带发现（同样只记录、不改核心）：

- `--via muse` 是**静默回落**：`trends --json` 的输出里没有任何 `via` 字段，
  用户要 muse 却拿到内置源且无从分辨（`runner.py:85-86` 只写进运行摘要的 notes）。
  建议补机读的 `via` / `via_used`。本适配层的信封始终带 `backend` 与每次调用的 `via_cli`。
- `python -m xhot` 目前不可用（缺 `src/xhot/__main__.py`），只能 `from xhot.cli import main`
  或装包后用 `xhot` 入口。属核心包进度问题，不在本目录修。

---

## 文件清单

| 文件 | 作用 |
|---|---|
| `SKILL.md` | muse/agent 读的技能说明（frontmatter: name/description/version/license/allowed-tools） |
| `xhot.muse.json` | 机读描述：verbs、参数、输出契约、enums、退出码、env、委托链 |
| `muse_adapter.py` | CLI + Python API + 3 个文本解析器 + 归一化 + 自检 |
| `DESIGN.md` | 格式调研结论与证据、适配方案、将来改哪里、未验证项 |
| `README.md` | 本文 |

## 回滚

纯包装层：**删掉本目录即完全移除**，`xhot` 与上游 `xkit.py` 一行未改，两者都能独立运行、独立升级。
没有守护进程、没有系统配置改动、不写本目录以外的文件（`--out` 才会写，由调用方指定）。
