# 主平台拖拽验收入口（Windows）

在项目根目录运行，使用已安装项目依赖的 Node 22+。在**独立 PowerShell 会话**先初始化全新的仓库外隔离目录（runtime 的 ready 钩子会启动调度器）：

```powershell
$d = Join-Path $env:TEMP ('native-drag-' + [guid]::NewGuid())
foreach ($k in 'APPDATA','LOCALAPPDATA','USERPROFILE','TEMP','TMP','DESKTOP_AGENT_DATA') {
  Set-Item "Env:$k" (New-Item -ItemType Directory -Force -Path "$d\$k").FullName
}
$env:DESKTOP_AGENT_CONFIG = "$d\desktop-agent.json"
$env:PYTHONDONTWRITEBYTECODE = '1'
node scripts/run-native-workflow.mjs scripts/native-drag-preview.json --dry-run
node scripts/check-native-drag.mjs src-python/dist/runtime/runtime.exe
```

第一条命令运行真实 `WorkflowEngine → desktop.mouseDrag → installTauriBridge().desktopDrag`，在 `core.invoke` 边界记录 `desktop.drag`，不启动 Python 或 runtime。成功仅代表预演，`dryRun:true`、`receipt.simulated:true`，不是鼠标动作。第二条命令另测拒绝路径，若指定受信 runtime，仅向其发送无效路径 `points:[[0]]`，断言未按下、未移动。两者都不经过 Rust 壳或 WebView。

仅 `--dry-run` 和 `--runtime` 限制为无变量、无表达式的线性 `start → desktop.mouseDrag（至少一个）→ 可选 flow.end`。不可混用两者或带 `--python/--var`。省略模式仍是旧的**真实** Python JSONL 入口，支持其他动作，只应用于可信工作流。示例的 `dryRunOnly:true` 仅由本 CLI 拦截，勿用编辑器直接执行示例。

## 隔离画布实跑（可选，须先取得桌面控制授权）

1. 按监督约定取得 UI 独占锁，确认用户无输入，准备无遮挡的隔离画布。复制示例到 `$d\workflow.json`，移除 `dryRunOnly`，替换全部物理像素 `x/y/x2/y2` 和 `points` 为画布内实测值（折线最后一点等于终点；直线删除 `points`）。保留 `failOnError:true`。不要直接用示例坐标。
2. 对该副本先运行 `node scripts/run-native-workflow.mjs "$d\workflow.json" --dry-run`，逐点复核 `requests`，确认画布、权限和安全边界不变。然后**仅在隔离桌面已就绪时**执行 `node scripts/run-native-workflow.mjs "$d\workflow.json" --runtime "<受信的装出目录>\runtime\runtime.exe"`。该命令通过 py-runtime v2 向实际运行时发送真实输入，不会自行校验目标窗口。
3. 保存 stdout JSON、stderr、退出码、runtime 哈希、画布收到的 down/move/up 轨迹与物理键状态，不能只凭 `ok:true` 判定。无回执或 `released:false` 时立即停止并检查、手动松键；不要自动重试。最后恢复光标、前台，清理自启进程并释放 UI 锁。
