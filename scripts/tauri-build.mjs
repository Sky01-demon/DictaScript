#!/usr/bin/env node
/**
 * Free-RPA Next（Tauri 2 + tauri-plugin-py-runtime）构建脚本。
 *
 * 为什么需要这个脚本（而不是直接 `cargo build`）：
 *  - 本机工作区路径含中文，MinGW 的 windres / dlltool 处理中文路径会失败：
 *    脚本把 Rust/MinGW 工具链、Cargo target 与图标都放到纯 ASCII 路径，并用 TAURI_CONFIG 覆盖图标路径；
 *  - Tauri 的 [lib] 只能 crate-type = ["rlib"]（GNU ld 链接 cdylib 会报 export ordinal too large）；
 *  - release 模式要先 `tauri-runtime build` 用 Nuitka 生成加固的 Python 运行时（src-python/dist/runtime）。
 *
 * 用法：
 *   node scripts/tauri-build.mjs            # debug 构建（Python 以 venv 脚本运行，改后端立即生效）
 *   node scripts/tauri-build.mjs --release  # release 构建（先 Nuitka 加固，再编译壳）
 *   node scripts/tauri-build.mjs --skip-py  # 跳过 Nuitka 打包（调试壳时用）
 *   node scripts/tauri-build.mjs --no-ui    # 跳过前端构建
 *
 * 可通过环境变量覆盖路径：RPA_TOOLCHAIN / RPA_TARGET_DIR / RPA_ASSETS_DIR / RPA_TAURI_PYTHON
 */
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const repo = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const args = process.argv.slice(2);
const release = args.includes('--release');
const skipPy = args.includes('--skip-py');
const noUi = args.includes('--no-ui');

const toolchain = process.env.RPA_TOOLCHAIN || path.join(os.homedir(), 'rpa-toolchain');
const targetDir = process.env.RPA_TARGET_DIR || path.join(os.homedir(), 'rpa-target');
const assetsDir = process.env.RPA_ASSETS_DIR || path.join(os.homedir(), 'rpa-assets');
const cargoHome = path.join(toolchain, 'cargo');
const rustupHome = path.join(toolchain, 'rustup');
const mingwBin = path.join(toolchain, 'msys2', 'msys64', 'mingw64', 'bin');
const cargo = path.join(cargoHome, 'bin', 'cargo.exe');
const gcc = path.join(mingwBin, 'gcc.exe');
const gxx = path.join(mingwBin, 'g++.exe');

function fail(msg) {
  console.error('\n[tauri-build] ' + msg);
  process.exit(1);
}

function run(cmd, cmdArgs, opts = {}) {
  console.log(`\n[tauri-build] $ ${cmd} ${cmdArgs.join(' ')}`);
  const res = spawnSync(cmd, cmdArgs, {
    cwd: opts.cwd || repo,
    env: opts.env || process.env,
    stdio: 'inherit',
    windowsHide: false,
  });
  if (res.status !== 0) {
    fail(`命令失败（exit=${res.status}）：${cmd} ${cmdArgs.join(' ')}`);
  }
}

// ---------- 0. 前置检查 ----------
for (const [label, p] of [['cargo', cargo], ['gcc', gcc], ['g++', gxx]]) {
  if (!fs.existsSync(p)) {
    fail(
      `找不到 ${label}：${p}\n` +
        `请先准备工具链（Rust GNU + MSYS2 MinGW），或设置环境变量 RPA_TOOLCHAIN 指向包含 cargo/ 与 msys2/ 的目录。\n` +
        `参考 docs/Tauri迁移方案与进展.md 的「工具链准备」。`,
    );
  }
}
const pyVenv = path.join(repo, 'src-python', '.venv', 'Scripts', 'python.exe');
if (!fs.existsSync(pyVenv)) {
  fail(
    `找不到 Python 虚拟环境：${pyVenv}\n` +
      `请先创建：python -m venv src-python\\.venv 并安装 src-python\\pyproject.toml 的依赖（tauri-runtime / uiautomation / pynput / pillow / nuitka）。`,
  );
}

// ---------- 1. 图标复制到 ASCII 路径（绕过 windres 的中文路径问题） ----------
const iconDir = path.join(assetsDir, 'icons');
fs.mkdirSync(iconDir, { recursive: true });
const iconFiles = ['32x32.png', '128x128.png', '128x128@2x.png', 'icon.ico'];
for (const name of iconFiles) {
  const src = path.join(repo, 'src-tauri', 'icons', name);
  if (!fs.existsSync(src)) fail(`缺少图标：${src}`);
  fs.copyFileSync(src, path.join(iconDir, name));
}
const tauriConfig = JSON.stringify({
  bundle: {
    icon: iconFiles.map((n) => path.join(iconDir, n).replace(/\\/g, '\\\\')),
  },
});

const env = {
  ...process.env,
  CARGO_HOME: cargoHome,
  RUSTUP_HOME: rustupHome,
  CARGO_TARGET_DIR: targetDir,
  PATH: [path.join(cargoHome, 'bin'), mingwBin, process.env.PATH || ''].join(';'),
  CC: gcc,
  CXX: gxx,
  TAURI_CONFIG: tauriConfig,
  PYTHONUTF8: '1',
  PYTHONIOENCODING: 'utf-8',
};
// 本会话可能带 ELECTRON_RUN_AS_NODE，对 Tauri 无影响，但避免继承到子进程造成混淆
delete env.ELECTRON_RUN_AS_NODE;

// ---------- 2. 前端 ----------
if (!noUi) {
  // 主编辑器（React + Vite）构建到 dist/，Tauri 壳（frontendDist=../dist）直接嵌入
  run(process.execPath, [path.join(repo, 'node_modules', 'vite', 'bin', 'vite.js'), 'build'], { env });
}

// ---------- 3. Python 运行时（release 才需要 Nuitka 加固产物） ----------
if (release && !skipPy) {
  const tr = path.join(repo, 'src-python', '.venv', 'Scripts', 'tauri-runtime.exe');
  if (!fs.existsSync(tr)) fail(`找不到 tauri-runtime：${tr}（请确认已安装 python-sdk）`);
  run(tr, ['build'], { cwd: path.join(repo, 'src-python'), env });
  const runtimeExe = path.join(repo, 'src-python', 'dist', 'runtime', 'runtime.exe');
  if (!fs.existsSync(runtimeExe)) fail(`Nuitka 打包完成但未找到 ${runtimeExe}`);
  const mb = (fs.statSync(runtimeExe).size / 1024 / 1024).toFixed(1);
  console.log(`\n[tauri-build] ✅ Python 加固运行时已生成：${runtimeExe}（${mb} MB）`);
} else if (release && skipPy) {
  const runtimeDir = path.join(repo, 'src-python', 'dist', 'runtime');
  if (!fs.existsSync(path.join(runtimeDir, 'runtime.exe'))) {
    console.log('\n[tauri-build] ⚠️ --skip-py：复用已有 runtime（若不存在，release 运行时会找不到后端）');
  }
}

// ---------- 4. Rust / Tauri 壳 ----------
const cargoArgs = ['build'];
if (release) cargoArgs.push('--release');
run(cargo, cargoArgs, { cwd: path.join(repo, 'src-tauri'), env });

// ---------- 5. 收集产物 ----------
const profile = release ? 'release' : 'debug';
const builtExe = path.join(targetDir, profile, 'free-rpa-next.exe');
if (!fs.existsSync(builtExe)) fail(`构建结束但找不到产物：${builtExe}`);
const outDir = path.join(repo, 'release-tauri');
fs.mkdirSync(outDir, { recursive: true });
const outExe = path.join(outDir, release ? 'Free-RPA-Next.exe' : 'Free-RPA-Next-debug.exe');
fs.copyFileSync(builtExe, outExe);
console.log(`\n[tauri-build] ✅ 壳产物：${outExe}（${(fs.statSync(outExe).size / 1024 / 1024).toFixed(1)} MB）`);

// Rust GNU 工具链下 webview2-com 以动态库方式加载 WebView2Loader.dll（MSVC 才是静态链接）；
// cargo 会把该 DLL 放到 target/<profile>/，收集产物时必须一起带走，否则 release exe 启动会报
// 「由于找不到 WebView2Loader.dll，无法继续执行代码」。
const wvLoader = path.join(targetDir, profile, 'WebView2Loader.dll');
if (fs.existsSync(wvLoader)) {
  try {
    fs.copyFileSync(wvLoader, path.join(outDir, 'WebView2Loader.dll'));
    console.log(`[tauri-build] 📦 已复制 WebView2Loader.dll（Rust GNU 工具链需要随 exe 分发）`);
  } catch (err) {
    if (err && err.code === 'EBUSY') {
      fail('WebView2Loader.dll 正被正在运行的 Free-RPA Next 占用：请先关闭已启动的 release/debug 应用，再重新执行构建脚本（或加 --skip-py 只重收产物）');
    }
    throw err;
  }
} else {
  console.log(`[tauri-build] ⚠️ 未找到 ${wvLoader}（如启动报 WebView2Loader.dll 缺失请检查）`);
}

if (release) {
  // 未走 Tauri 安装包时，插件从 exe 同级 resources 或 resource_dir 找 runtime；
  // 这里把 Nuitka 产物放到 release-tauri/runtime，便于直接运行 release exe 做验证。
  const runtimeSrc = path.join(repo, 'src-python', 'dist', 'runtime');
  const runtimeDst = path.join(outDir, 'runtime');
  if (fs.existsSync(runtimeSrc)) {
    try {
      fs.rmSync(runtimeDst, { recursive: true, force: true });
      fs.cpSync(runtimeSrc, runtimeDst, { recursive: true });
      console.log(`[tauri-build] 📦 已复制加固运行时到 ${runtimeDst}`);
    } catch (err) {
      if (err && (err.code === 'EBUSY' || err.code === 'EPERM')) {
        fail('runtime 目录被正在运行的 Free-RPA Next 占用：请先关闭已启动的 release 应用，再重新执行构建脚本');
      }
      throw err;
    }
  } else {
    console.log(`[tauri-build] ⚠️ 未找到 ${runtimeSrc}，release exe 需要把 runtime 放到它旁边才能启动 Python 后端`);
  }
  // 独立 Nuitka 语音助手（release-voice 构建产物）。放进便携 release 的
  // voice-assistant/ 供 AI 助手面板入口和安装包 resources 共用。
  const voiceSrc = path.join(repo, 'release-voice', 'Free-RPA-Voice-Assistant');
  const voiceDst = path.join(outDir, 'voice-assistant');
  if (fs.existsSync(path.join(voiceSrc, 'Free-RPA-Voice-Assistant.exe'))) {
    try {
      fs.rmSync(voiceDst, { recursive: true, force: true });
      fs.cpSync(voiceSrc, voiceDst, { recursive: true });
      fs.writeFileSync(
        path.join(outDir, '启动语音助手.cmd'),
        '@echo off\r\nstart "" "%~dp0voice-assistant\\Free-RPA-Voice-Assistant.exe" --ui %*\r\n',
        'utf-8',
      );
      console.log(`[tauri-build] 📦 已复制语音助手到 ${voiceDst}`);
    } catch (err) {
      if (err && (err.code === 'EBUSY' || err.code === 'EPERM')) {
        fail('voice-assistant 目录被正在运行的语音助手占用：请先关闭它再重新执行构建脚本');
      }
      throw err;
    }
  } else {
    console.log(`[tauri-build] ⚠️ 未找到 ${voiceSrc}，便携 release 将不含语音助手（先跑 desktop-agent/build_voice_exe.ps1）`);
  }
}
console.log(`[tauri-build] 完成。debug 模式直接双击 exe 即可（依赖 src-python/.venv）；release 模式使用 Nuitka 加固运行时。`);
