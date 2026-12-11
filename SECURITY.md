# 安全策略

## 支持的版本

| 版本 | 接收安全修复 |
|---|---|
| 1.0.x | ✅ |
| < 1.0 | ❌（未发布过） |

## 报漏洞

**不要开公开 Issue、PR 或 Discussion。**

用 GitHub 的私密漏洞报告（Private vulnerability reporting）：

1. 打开 <https://github.com/XinwangTao/xhot/security/advisories/new>
   （或仓库 Security 页 →「Report a vulnerability」）。
2. 写清四件事：受影响版本（`xhot --version` 的输出）、复现步骤或最小 PoC、
   实际影响（能不能读/写预期之外的文件、能不能被上游响应触发执行、会不会泄漏本机信息）、
   可选：建议的修法。
3. 日志先脱敏：去掉 token、cookie、代理凭据和本机绝对路径。

这是单人维护的开源项目，不承诺响应时限。确认后会在这条 advisory 里同步修复进度，
修好并发布新版本后再公开细节。

## 范围

在范围内：

- `src/xhot/` 的解析与写盘：HTML / JSON 解析边界、输出路径处理、原子写、状态文件读取。
- HTTP 层：URL 构造、重定向处理、代理环境变量读取、响应体大小上限、超时与重试策略。
- `xhot` 控制台入口与 `python -m xhot` 的参数解析。

不在范围内（按普通 Issue 处理）：

- 上游站点（trends24.in、newsnow、公开 Nitter 实例）自身的漏洞。
- 上游关站、加墙、Cloudflare 挑战导致的抓取失败 —— 这是已知可用性问题，不是漏洞。
- 依赖扫描噪声：运行时零第三方依赖，`dev` extra 里的测试/工具不进入安装包运行时。

## 已知设计取舍

- 不登录、不带 cookie、不使用任何 API key，所以仓库里没有可泄漏的凭据。
- 只读抓取公开页面，不回写、不提交表单。
- 输出默认落在 `./xhot-out`，涨速基线在 `<out>/state/` 下，不写用户 home 的共享文件。
