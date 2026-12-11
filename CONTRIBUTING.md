# 参与开发

xhot 运行时只用 Python 标准库（Python ≥ 3.9，零第三方依赖）。动代码前先读两份约定：
`docs/ARCHITECTURE.md`（分层与职责边界）、`docs/RELEASE.md`（版本号、CHANGELOG、CI 矩阵）。

## 本地环境

```bash
git clone https://github.com/XinwangTao/xhot
cd xhot
python -m pip install -e ".[dev]"   # dev 额外装 pytest / ruff / build
python -m pytest -q                 # 离线 fixture，不联网
ruff check src tests                # 必须 0 error
```

## 测试约定

- **CI 不联网**：解析测试全部跑 `tests/fixtures/` 下的真实响应落盘。加新源或改解析逻辑时，
  把一份真实响应存进 `tests/fixtures/`，别在测试里打网络。
- 需要联网的测试必须**显式 opt-in**（环境变量门控）。默认跑网络的测试在 Windows runner 上必红
  （trends24 直连带不带 UA 都是 403）。
- 断言解析出的结构，不要断言上游文案的措辞：上游改名或改版时应该只需要换 fixture。

## 改动约定

- `src/xhot/` 只用标准库。要引入第三方依赖，先在 PR 里说明理由并改 `pyproject.toml` 的
  `dependencies` ——「零依赖」是产品承诺，不是巧合。
- **快照 JSON 的键名、CLI 参数、`config.json` 字段是公开契约**：下游直接读 `state/*.json` 二次加工。
  改它们属于破坏性变更，按 `docs/RELEASE.md` 的版本规则走，并在 CHANGELOG 写清迁移方式。
- 不提交：本机绝对路径、硬编码代理（如 `127.0.0.1:7890`）、`.xkit_state.json`、任何 cookie / token /
  账号标识。示例快照只保留结构，去掉个人路径与账号信息。
- `tests/`、`docs/` 只进 sdist（见 `MANIFEST.in`），不进 wheel。提交前用 `python -m build` 确认一次。

## 提 PR

1. 一个 PR 一件事。有行为变化就在 `CHANGELOG.md` 的 `## [Unreleased]` 下记一条
   （Keep a Changelog 六节：Added / Changed / Deprecated / Removed / Fixed / Security），
   写「读者可见的变化 + 一句为什么」，不要贴 commit 摘要。
2. `python -m pytest -q` 全绿，`ruff check src tests` 0 error。
3. CI 是 Ubuntu 24.04 / Windows × py3.9 / 3.11 / 3.13 六个组合。py3.9 那格必须保持可用：
   `target-version = "py39"`，别用 3.10+ 才有的语法（`X | Y` 联合、`match` 等）。
4. 提交信息用 `type: 一句话`，`type` 取 `feat` / `fix` / `docs` / `test` / `refactor` / `chore`。

## 报问题

- 抓取失败（上游 403 / 改版 / Cloudflare 挑战）：开普通 Issue，附 `xhot doctor --json` 输出和
  `latest.md` 末尾的「采集状态」表。
- 安全漏洞：**不要开公开 Issue**，按 [SECURITY.md](SECURITY.md) 走私密报告。
