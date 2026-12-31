# 参与贡献 DictaScript

感谢你愿意改进 DictaScript！本仓库包含 DictaScript 自动化流程平台和 DictaScript 语音助手。提交 Issue 或 Pull Request 前，请先阅读本指南。

## 开始之前

- 请先搜索已有 Issue，避免重复报告。
- 较大的功能或行为变更建议先开 Issue 讨论范围，再提交实现。
- 一个 PR 尽量只解决一个问题；不要顺带格式化无关文件或提交构建产物。
- 请保持讨论尊重、聚焦技术问题，并遵守适用法律和第三方系统条款。

## 开发环境

推荐环境：

- Windows 10/11 x64
- Node.js 20 与 npm
- Python 3.11+（CI 使用 3.12）
- 完整的 Tauri/安装包构建还需要 Rust/Cargo、MinGW64、Nuitka 及项目脚本要求的工具链

安装 JavaScript 依赖：

```powershell
npm ci
```

Python 后端和语音助手的依赖分别见 [`src-python/pyproject.toml`](src-python/pyproject.toml) 与 [`desktop-agent/requirements.txt`](desktop-agent/requirements.txt)。开发与构建命令见根目录 [`README.md`](README.md) 和 [`desktop-agent/README.md`](desktop-agent/README.md)。

## 本地检查

提交 PR 前，至少运行以下与本次改动相关的检查：

```powershell
npx tsc --noEmit
node scripts/run-flowtree-check.mjs
python -m compileall -q src-python desktop-agent scripts
python src-python/tests/test_scheduler_runtime_mode.py
```

CI 当前运行类型检查、FlowTree 检查和 Python 语法编译。涉及界面、语音助手、安装包或桌面自动化的改动，请在 PR 中说明你实际执行的测试及环境。

如修改 `browser-extension/src/smart-locator.ts`，请运行 `npm run smart-locator:build` 和 `npm run gen:picker`，并一并提交生成的 `browser-extension/smart-locator.js` 与 `src-python/rpa_backend/picker_scripts.py`。

## Pull Request 流程

1. 从 `main` 创建分支，完成聚焦的修改。
2. 为修复的 Bug 添加回归测试，为新增行为补充测试或说明手动验证步骤。
3. 更新受影响的文档、示例和许可声明。
4. 填写 [Pull Request 模板](.github/pull_request_template.md)，写清变更、验证结果和已知限制。
5. 等待 CI 与维护者审查；根据反馈更新同一个 PR。

## 隐私与数据

请勿在 Issue、PR、提交记录、测试夹具或截图中包含以下内容：

- 真实的 API Key、Token、密码、Cookie、浏览器配置或签名私钥
- 真实账号、聊天记录、客户数据、订单信息或带个人信息的桌面/网页截图
- 本机用户名、用户目录、主机名、私网地址或与本项目无关的本机绝对路径
- 未脱敏的 `audit.jsonl`、运行日志、录音、截图或用户数据目录

测试请使用明显的占位值和隔离环境；不要用真实桌面、真实微信/购物账号或云凭据做回归测试。

安全漏洞请不要在公开 Issue 中披露细节。请优先使用 GitHub 仓库 Security 页面的私密漏洞报告入口；如果该入口不可用，请先创建一个不含复现细节的 Issue，请维护者建立私密联系渠道。

## 模型、第三方组件与许可

- 模型权重不提交到源码仓库；语音模型仅随 Release 安装包提供。自行构建时请通过 `--model-dir`/`RPA_VOICE_MODEL_DIR` 指向本地模型目录。
- 不要提交 `release*`、`build-assets/`、`.venv`、生成安装包、插件私钥或真实配置文件。
- 新增或升级第三方依赖、复制外部代码/素材、或调整模型/许可材料时，请同步更新 [`NOTICE`](NOTICE)、[`THIRD-PARTY-NOTICES.md`](THIRD-PARTY-NOTICES.md) 和 [`licenses/`](licenses/README.md) 中的相关内容，并在 PR 中说明。
- 模型和第三方组件仍按其各自许可分发；请确认你有权提交相关改动。

## 贡献许可

向本仓库提交 Pull Request 即表示你同意将你的贡献按 [Apache License 2.0](LICENSE) 授权，并确认你有权按该许可提交这些内容。本项目不要求单独的 CLA。
