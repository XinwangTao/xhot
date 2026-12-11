# xhot 架构

零成本热点抓取：Trends24 / newsnow / 公开 Nitter 三个公开通道 → 一份 Markdown 日报 + 一份原始 JSON 快照。不登录、不带 cookie、不用付费 API。
行为基准是线上运行版 `hotspot/scripts/xhot_daily.py`（614 行，纯标准库）；「实测」数字均来自 `research/hotspot-sources.md`（内部研究资料，未随包发布）。

## 分层

| 层 | 职责 | 明确不负责 |
|---|---|---|
| `http` | 单次调用：浏览器 UA、代理探测与注入、超时、退避重试 | 解析、业务判断 |
| `sources/*` | 一源一模块：请求 + 解析成统一行结构 | 写盘、渲染 |
| `state` | 读上一份快照、算前 10 增删与 volume 增量、隔离涨速基线 | 网络 |
| `render` | 统一行结构 → Markdown（表格转义、万位、失败原因入表） | 判断真假 |
| `runner` | 按 config 编排各源、归集 `ok`、决定退出码 | 重试细节 |
| `cli` | 参数、配置装载、一次运行的入口 | 并发策略 |

```
config.json ─┬─> runner ──┬─> sources/trends24  (需代理) ─┐
proxy probe ─┘            ├─> sources/newsnow   (需 UA)  ─┼─> [{rank,name,volume}]
                          ├─> sources/nitter    (需代理) ─┘   [{rank,title,url}]
                          └─> sources/muse      (委托，可选)
state/<上一份>.json ─────────────┴─> render ─> latest.md + daily/<ts>.md + state/<ts>.json
```

## 失败隔离模型

- 一源一 `try`：超时 / 非零退出 / 解析空 → 记该源 FAIL 与原因，继续下一个源；整轮不因单源失败而中断。
- **`ok` 的定义是「解析到条目」，不是 exit 0**。判定是 `exit==0 and stdout 非空` 再由 `bool(rows)` 收窄；典型坏例是 fxtwitter `/2/trends` 返回 200 + `"trends": []`（实测两次均如此），必须记 FAIL 并写「exit 0 但没有解析到任何条目」，不能当「今天没有热点」。
- 重试：网络层 3 次（趋势、中文热榜）、2 次（关键词涨速），固定间隔 2.0s —— 代理 TLS 握手偶发 `UNEXPECTED_EOF`，重试即好。**解析失败不重试**：重试不会把空数组变出条目。
- 退出码：全源失败 → `1`；配置缺字段 / 子进程不存在 → `2`；未捕获异常 → `3`（仍往 `logs/daily.log` 补一行 `CRASHED`），因为无窗口运行时 stdout 是 None。
- 写盘原子：`temp + os.replace`，读者不会读到半份日报；清理只匹配脚本自己的文件名正则，绝不误删旁的文件。

## 扩展点：加一个新源

1. `sources/<name>.py` 给两个纯函数：`fetch(cfg) -> str`（只做 IO）与 `parse(text) -> list[dict]`。行结构固定 `rank` + `name` 或 `title`，可选 `volume`、`url`；**缺失的 volume 用 `None`，不要用 0**，否则会被算进增速。
2. 声明通道属性：`needs_proxy` / `needs_ua` / `timeout`。两条硬约束来自实测：trends24 直连带不带 UA 都 403，必须走代理；newsnow 不带浏览器 UA 全 403，且走代理反而更慢。
3. 注册到配置驱动的源表和 `render` 的「采集状态」表；中文显示名走 label 映射，不要写死在渲染逻辑里。
4. fixture：把一次真实响应落成 `tests/fixtures/<source>_<region>.<html|json>`（现有 7 个：`trends24_japan.html`、`newsnow_weibo.json`、`nitter_search.html`、`nitter_botwall.html`、`nitter_empty.html` 及两个 `_raw` 版本），再补一个断言「条数 + 首条 + 无 volume 的条目」的解析测试。
5. **坏响应也要有 fixture**：`nitter_botwall.html` 证明 200 不等于通——bot 墙页面状态码 200、正文能正常返回，只有解析后才发现 0 条。

## 明确不做

- 不登录、不写 cookie、不碰私域时间线；只读公开页面与公开接口。
- 不做 AI 判断：只搬运上游给了什么，失败就写失败，不补全、不推断热度。
- 不做历史数据库：只有 `latest.md` + 按时间命名的快照 + 180 天滚动保留，没有查询层/SQLite。要长期分析就自己读 `state/*.json`。
- 不做服务化：CLI 一次运行写一个目录，无守护进程、无多用户。
- 不保证上游：28 个端点实测 12 通、2 不稳，通道会月月变；「采集状态」表就是「今天为什么少了某块」的答案。

## 并发与基线

参考实现是串行 for 循环（实测 70–200 秒，取决于通道响应与关键词腿）。若 runner 改为并发，唯一必须保住的语义是「每源独立成败」。
比并发更容易踩的是**基线与身份**：涨速历史来自 `.xkit_state.json`，换路径或换用户目录会让整批话题被判 `NEW`（同一轮 22 份快照里 12:28 / 13:07 / 13:30 三份整批判 `NEW`），所以基线必须是私有且固定的（如 `state/xkit-state.json`），且分析只信 `rank` 与 `volume`。
