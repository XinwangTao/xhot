# xhot 架构

零成本热点抓取：Trends24 / newsnow / 公开 Nitter 三个公开通道 → 一份 Markdown 日报 + 一份原始 JSON 快照。不登录、不带 cookie、不用付费 API。
行为基准是 `src/xhot/` 的当前实现（v1.0.0）；本文只描述代码现在的样子，不写设计意图。

## 分层

| 层 | 职责 | 明确不负责 |
|---|---|---|
| `http` | 单次调用：浏览器 UA、代理解析与注入、超时、指数退避重试 | 解析、业务判断 |
| `sources/*` | 一源一模块：请求 + 解析成统一行结构 | 写盘、渲染 |
| `state` | 读上一份快照、算前 10 增删与 volume 增量、隔离涨速基线 | 网络 |
| `render` | 统一行结构 → Markdown（表格转义、万位、失败原因入表） | 判断真假 |
| `runner` | 线程池并发编排各源、归集 `ok`、写产物 | 解析细节 |
| `cli` | 参数、配置装载、一次运行的入口 | 并发策略（在 `runner`） |

```
xhot.json（可选）─┬─> runner ──┬─> sources/trends24  (client web, 走 cfg.proxy) ─┐
proxy probe ──────┘            ├─> sources/newsnow   (client direct, 固定直连)  ─┼─> 行结构
                               ├─> sources/nitter    (client web, 走 cfg.proxy) ─┘
                               └─> sources/muse      (委托，可选)
snapshot-<上一份>.json ─────────┴─> render ─> latest.md + daily/<ts>.md + snapshot-<ts>.json
```

没有配置文件也能跑（内置默认值在 `config.py`）；`xhot.json` / `$XHOT_CONFIG` 只是覆盖默认值。

## 失败隔离模型

- 一源一 `_guard`：任何异常都转成该源的 `{ok:false, error, kind}` 记录（`kind` 为 `network` / `http` / `parse` / `internal` / `timeout`），继续下一个源；整轮不因单源失败而中断。
- **`ok` 的定义是「解析到条目」，不是 exit 0**。`runner` 用 `bool(outcome.ok) and bool(rows)` 收窄，空榜记 FAIL 并写「解析到 0 条」，不能当「今天没有热点」。
- 重试：`http.retry_call` 用指数退避 `backoff * 2 ** (attempts - 1)`，默认 `backoff=1.0` → 间隔 1s、2s、4s。`cfg.retries`（默认 3）是**首次之外的次数**，即最多 4 次请求；`runner._make_clients` 让趋势/热榜/涨速**共用同一个 `cfg.retries`**，没有按源区分。只有 `kind=network` 以及 `kind=http` 的 408/429/5xx 可重试，解析失败不重试。
- 总时限：`cfg.overall_timeout`（默认 300s）。`_run_parallel` 的 `as_completed(timeout=...)` 到期后，未完成的源记为 `FAIL（overall timeout exceeded before this source answered）`。
- 退出码（`cli.py`）：`0` 至少一个源成功 / 检查通过；`1` 全部失败；`2` 配置或用法错误（`ConfigError`、`RunError`、`doctor` 的配置类失败）；`130` 用户 `Ctrl-C`。未捕获异常不在 `main()` 里兜底：按 Python 默认 traceback 退出，不写任何专用的崩溃日志。
- 写盘原子：`temp + os.replace`，读者不会读到半份日报；清理只匹配自己的文件名正则。

## 扩展点：加一个新源

1. `sources/<name>.py` 的真实接口是 `capture(client, ...) -> dict`（收一个 `HttpClient`，返回带 `attempts` / `elapsed` 的 dict）加 `parse(...)`（纯函数，便于离线单测）。照 `sources/trends24.py` 抄：`capture(client, region="worldwide", limit=None, timeout=None)` / `parse(page, limit=None)`。行结构固定 `rank` + `name` 或 `title`，可选 `volume`、`url`；**缺失的 volume 用 `None`，不要用 0**。
2. 选哪个 client 由 `runner._make_clients` 决定，**没有按源声明的代理 / UA 开关**：`clients["web"]` 走 `cfg.proxy`（trends24、nitter），`clients["direct"]` 固定 `proxy="none"`（newsnow）。浏览器 UA 统一由 `http.USER_AGENT` 发出，源模块只覆盖自己的 `Accept`。必须直连的新源就从 `clients["direct"]` 取 client。
3. 注册到 `runner` 的任务表（与 `_trends_task` / `_hot_task` 同级）和 `render` 的「采集状态」表；中文显示名走 `sources/__init__.py` 的 label 映射，不要写死在渲染逻辑里。
4. fixture：把一次真实响应落成 `tests/fixtures/<source>_<region>.<html|json>`。现有 9 个：`trends24_japan.html`、`newsnow_weibo.json`、`nitter_search.html`、`nitter_botwall.html`、`nitter_empty.html`、`muse_hot.txt`、`muse_trends.txt`、`muse_trends_region.txt`、`muse_watch.txt`（**没有** `_raw` 变体），再补一个断言「条数 + 首条 + 无 volume 的条目」的解析测试。
5. **坏响应也要有 fixture**：`nitter_botwall.html` 证明 200 不等于通——bot 墙页面状态码 200、正文能正常返回，只有解析后才发现 0 条。

## 明确不做

- 不登录、不写 cookie、不碰私域时间线；只读公开页面与公开接口。
- 不做 AI 判断：只搬运上游给了什么，失败就写失败，不补全、不推断热度。
- 不做历史数据库：只有 `latest.md` + `snapshot-*.json` + `daily/<ts>.md`，按 `retention_days`（默认 180）滚动清理，没有查询层/SQLite。要长期分析就读 `snapshot-*.json`。
- 不做服务化：CLI 一次运行写一个目录，无守护进程、无多用户。
- 不保证上游：通道会月月变；「采集状态」表就是「今天为什么少了某块」的答案。（「28 个端点 12 通 2 不稳」出自作者本地的 `research/hotspot-sources.md`，**该文件是作者本地研究资料，仓库内不提供**，只能当选源时的历史记录，不是上游文档。）

## 并发与基线

- `runner._run_parallel` 已用 `ThreadPoolExecutor`（`cfg.max_workers`，默认 4）并发跑全部趋势地区与热榜平台，`as_completed` 受 `overall_timeout` 截止，每个任务外层再套 `_guard`——**唯一必须保住的语义是「每源独立成败」**，这一点已由 `_guard` + 超时补 FAIL 保证。
- 涨速基线：`<out>/state/xhot-state.json`（`XHOT_STATE` 可覆盖），与快照放在同一个输出目录，绝不写用户 home。换输出目录等于换基线，整批词头一轮会重新建立基线，`NEW` / `RISING` / `steady` / `falling` 因此不可信；分析只信 `rank` 与 `volume`。

## 变更记录

**2026-12-11 依据 v1.0.0 实际实现校正**（原文描述的是设计意图，与 `src/xhot/` 冲突）：

1. 退出码：原文称「未捕获异常 → 退出码 3，并往日志写一行崩溃标记」——源码里没有这条分支，也没有那个日志文件；改为 `cli.py` 的真实分支 `0 / 1 / 2 / 130`（未捕获异常走 Python 默认 traceback）。
2. 重试：原文「固定间隔 2.0s，趋势/热榜 3 次、涨速 2 次」→ 实际 `http.retry_call` 指数退避 1s/2s/4s，所有源共用 `cfg.retries`。
3. 并发：原文「参考实现是串行 for 循环……若 runner 改为并发」→ `runner.py` 已用 `ThreadPoolExecutor` + `overall_timeout`。
4. 新源接口：原文 `fetch(cfg) -> str` / `parse(text)` → 实际 `capture(client, ...)` / `parse(...)`。
5. 通道属性：原文称每个源要声明「需要代理 / 需要 UA」两个标记 → 源码无此机制；代理由 `runner` 的 `web` / `direct` 两个 client 决定，UA 统一在 `http.py`。
6. fixtures：原文「现有 7 个……及两个 `_raw` 版本」→ 实际 9 个、无 `_raw`。
7. 顺带清掉库外/过期路径：`hotspot/scripts/xhot_daily.py`（614 行）、`state/*.json`、`.xkit_state.json`、`config.json` → 改为仓库内真实文件、`xhot.json`、`snapshot-*.json`、`state/xhot-state.json`。
