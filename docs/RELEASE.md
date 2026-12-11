# 发布流程

## 版本号与 CHANGELOG

- SemVer `MAJOR.MINOR.PATCH`。0.x 阶段 MINOR 允许破坏性变更，PATCH 只收 bug 与文档。
- 什么算破坏：改 CLI 参数、改 `xhot.json` 字段、改快照 JSON 的键名。下游会直接读 `snapshot-*.json` 二次加工，**键名是公开契约**。
- CHANGELOG 用 Keep a Changelog 六节：Added / Changed / Deprecated / Removed / Fixed / Security，永远保留 `## [Unreleased]`。
- 每条写「读者可见的变化 + 一句为什么」，不要贴 commit 摘要。

## 打 tag 与 GitHub Release

```bash
git status                 # 必须干净
git tag -a v0.1.0 -m "xhot 0.1.0"
git push origin v0.1.0
gh release create v0.1.0 --title "xhot 0.1.0" --notes-file CHANGELOG-v0.1.0.md
```

- tag 带 `v` 前缀，且与 `pyproject.toml` 的 `version` 完全一致；不一致就不发。
- Release notes 从 CHANGELOG 对应段落抽，不要用 `--generate-notes` 直接发：commit 标题里常带内部上下文。
- 出问题优先 `git tag -d v0.1.0 && git push origin :refs/tags/v0.1.0` 重发，不要用「v0.1.0-fix」这种 tag 掩盖。

## 发布到 PyPI

由 GitHub Actions 用 **Trusted Publishing（OIDC）** 推到 PyPI，仓库**不存任何凭据**；工作流 `.github/workflows/publish.yml`，两个 Environment：`testpypi`（演练）/ `pypi`（正式）。README 里的 `pip install xhot` 在首版上架前按设计 404，属预期。

### 一次性配置（在网页后台点，不是命令行）

只在浏览器里做，且**只需一次**；按钮文案可能随改版变化。

**1. TestPyPI（演练）** → `https://test.pypi.org/manage/account/publishing/`：在 **pending publisher**（待发布者）表里点 `Add a new pending publisher`（认这个位置即可）。

**2. PyPI（正式）** → `https://pypi.org/manage/account/publishing/`：同上。

两处填**同一组值**，只有 Environment 不同：

| 字段 | 取值 |
|---|---|
| PyPI Project Name / Project name | `xhot` |
| Owner | `XinwangTao` |
| Repository name | `xhot` |
| Workflow name | `publish.yml`（只写文件名，不带路径前缀） |
| Environment name | TestPyPI 填 `testpypi`；PyPI 填 `pypi` |

> **Trusted Publishing 不需要 API token**，所以**不要**在仓库里配 `PYPI_API_TOKEN` 之类的 secret：每次运行由 GitHub 签发短期 OIDC 令牌。

两个 GitHub Environment 建议先在 **Settings → Environments** 建好；要给正式发布加人工门，在 `pypi` 上配 reviewers。

### 日常发布流程

**1. 先演练到 TestPyPI**

```bash
gh workflow run publish.yml -f repository=testpypi
gh run list --workflow=publish.yml --limit 3     # 确认这次 run 的结论
```

跑完从 TestPyPI 装一遍（`--no-deps` 避开缺依赖）：

```bash
pip install --index-url https://test.pypi.org/simple/ --no-deps xhot==1.0.0
```

**2. 正式发布：打 tag 触发**

发布前先把 `pyproject.toml` 的 `version` 和 `CHANGELOG.md` 改好（顺序不能反，见「版本守卫」）：

```bash
git add pyproject.toml CHANGELOG.md
git commit -m "release: 1.1.0"
git tag -a v1.1.0 -m "xhot 1.1.0"
git push origin master --follow-tags
```

推 tag 即触发 `publish.yml` 发布到正式 PyPI（`environment: pypi`），不需要再手动 dispatch。**不要**用 `gh workflow run publish.yml -f repository=pypi` 做演练——那条路直接发正式版。

**3. 发完核对**

```bash
pip index versions xhot                                        # 需要 pip >= 21.2
curl -s -o /dev/null -w "%{http_code}\n" https://pypi.org/pypi/xhot/json    # 期望 200
```

索引同步要 1–2 分钟；以网页上出现该版本为准。

### 版本守卫

workflow 会断言 **tag 名去掉前导 `v` 后与 `pyproject.toml` 的 `version` 完全一致**，不一致直接 fail，不会发布。所以 `v1.1.0` 必须配 `version = "1.1.0"`；改完版本要先 commit，再打 tag，避免 tag 指向旧提交。手动 dispatch 没有 tag，守卫会跳过，只能靠人核对。

### 回滚：PyPI 不允许重传同名文件

**同一个版本号一旦上传就永久占用**：不能覆盖、不能删掉重发。发错了只有两条路：

1. **yank（撤下）**：打开 `https://pypi.org/manage/project/xhot/releases/`，找到该版本 → `Manage` → `Yank`。yank 之后 `pip install xhot` 默认不再选中它，但**已装过的环境不受影响**，显式 pin 仍可安装。
2. **修好发新版本**：改代码并升 PATCH/MINOR，重新走上面的流程。

TestPyPI 可删 release 重传同号，所以**正式只有一次机会：先演练**。

### 发布成功后的收尾（1.0.0 上架时必做）

上架后补一次 commit，别让「尚未发布」一直挂在 README 上：

- 删掉 `README.md` 安装段的「尚未发布到 PyPI」引用块，以及代码块里的「（发布完成后可用）」后缀。
- 把 README 顶部徽章从 `pypi-coming%20soon-lightgrey` 换成
  `https://img.shields.io/pypi/v/xhot`（shields 的版本徽章，包存在后自动出数）。
- 在 `CHANGELOG.md` 对应版本段落注明该版本已发布到 PyPI。

## CI 覆盖矩阵

| OS | Python |
|---|---|
| `ubuntu-latest` | 3.9 / 3.11 / 3.13 |
| `windows-latest` | 3.9 / 3.11 / 3.13 |

- **CI 不联网**：全部走 `tests/fixtures/`（真实响应落盘）。有网的测试必须显式 opt-in，否则 Windows runner 上会因没有代理而必失败（trends24 直连带不带 UA 都是 403）。
- Windows 必须设 `PYTHONIOENCODING=utf-8`：cp936 控制台打印日文/印地语榜会乱码或 `UnicodeEncodeError`。
- 3.13 用于提前发现标准库弃用告警，不要求它比 3.11 更慢通过。

## 发布前检查清单

- [ ] `python -m pytest -q` 全绿。
- [ ] 真跑一轮（默认 5 个 trends24 地区页 + 6 个 newsnow 中文榜；nitter 非阻塞），入口以 `src/xhot/cli.py` 为准，跑完看日报的「采集状态」表。
  ```bash
  python -m xhot run                     # trends24 需要可用代理，否则该源记 FAIL
  grep -c '| OK' xhot-out/latest.md      # 期望 ≥ 11（全部成功是 12，多出的一条是 watch）
  ```
  配置文件是可选的，且仓库里**没有**自带配置文件：`--config` 是子命令参数（`python -m xhot run --config xhot.json`），指定的文件必须已存在，否则退出码 `2`。
- [ ] README 每条命令原样复制可执行：从 GitHub 装（`pip install "git+https://github.com/XinwangTao/xhot.git"`）→ `xhot run` → 看 `xhot-out/latest.md`，不写「略」。
- [ ] 版本号、`LICENSE`、作者信息三处一致：`pyproject.toml` / `LICENSE` / `README.md`。
- [ ] 无本地绝对路径泄漏（**用单引号**，双引号会被 shell 吃掉一层反斜杠，grep 会静默匹配不到、假装干净）：
  ```bash
  grep -rnE 'D:\\Users|C:\\Users' --include=*.py --include=*.md \
    --exclude-dir=xhot-out --exclude-dir=build --exclude-dir=dist . --exclude=RELEASE.md
  # 本文件含示例模式，已用 --exclude 排除；xhot-out / build / dist 是运行时产物，不进仓
  ```
  零输出为通过。
- [ ] 无硬编码代理（`127.0.0.1:7890` 之类）、无 `.xkit_state.json`、无 cookie/token 进仓。
- [ ] 示例快照已脱敏：保留 JSON 结构，去掉个人路径与账号标识。

## 许可证与致谢

- **MIT**，全文见 `LICENSE`，作者信息与 `pyproject.toml` 一致。
- 数据来自公开服务，只读抓取、不承诺可用性：`trends24.in`、newsnow（`newsnow.busiyi.world`）、公开 Nitter 实例（当前只有 `nitter.mie.foundation` 稳定）。上游随时可能关站或加墙。
- 灵感来自 **muse-xkit**（<https://github.com/Jonnyhlkw/muse-xkit>，MIT，© 2026 Jonnyhlkw）：参考其「单文件 CLI + 公开通道聚合」的思路，xhot 是重写的分层包，**非 fork、未复制其代码**；若后续引用其任何片段，必须在此处补版权声明与 MIT 全文。
- 实测结论（28 个端点 12 通 2 不稳、fxtwitter `/2/trends` 返回 200 空数组）来自作者本地的 `research/hotspot-sources.md`——**该文件是作者本地研究资料，仓库内不提供**，仅作选源依据的历史记录，不是上游文档。
