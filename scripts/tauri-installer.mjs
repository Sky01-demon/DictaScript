#!/usr/bin/env node
/**
 * DictaScript Windows 安装包（NSIS）构建脚本。
 *
 * 前置：已执行过 `node scripts/tauri-build.mjs --release`（生成加固运行时与 release 壳）。
 * 用法：
 *   node scripts/tauri-installer.mjs                    # 复用现有 release 产物 → 打包正式（未签名）安装包
 *   node scripts/tauri-installer.mjs --full             # 先完整 release 构建（含 Nuitka）再打包
 *   node scripts/tauri-installer.mjs --skip-build       # 跳过壳构建，只让 Tauri CLI 打包（产物需已就绪）
 *
 * 自签名测试（仅本机验证，切勿对外分发）：
 *   node scripts/tauri-installer.mjs --self-signed                 # 生成/复用测试证书 → 签名并打包到 release-tauri/selfsigned/
 *   node scripts/tauri-installer.mjs --self-signed --trust-self-signed   # 同时把测试证书加入当前用户「受信任根」，本机签名状态显示 Valid
 *   node scripts/tauri-installer.mjs --untrust-self-signed         # 撤销测试根信任（可逆）
 *   node scripts/tauri-installer.mjs --remove-self-signed-cert     # 撤销信任并删除测试证书（Cert:\CurrentUser\My）
 *
 * 正式产物：release-tauri/DictaScript-Setup-<version>.exe（默认不签名）。
 * 自签名产物（忽略项，仅测试）：release-tauri/selfsigned/DictaScript-Setup-<version>-selfsigned.exe
 */
import { spawnSync } from 'node:child_process';
import crypto from 'node:crypto';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const repo = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const args = process.argv.slice(2);
const full = args.includes('--full');
const skipBuild = args.includes('--skip-build');
const selfSigned = args.includes('--self-signed');
const trustSelfSigned = args.includes('--trust-self-signed');
const untrustSelfSigned = args.includes('--untrust-self-signed');
const removeSelfSignedCert = args.includes('--remove-self-signed-cert');

const buildHome = process.env.RPA_BUILD_HOME || path.join(os.homedir(), '.rpa-build');
const toolchain = process.env.RPA_TOOLCHAIN || path.join(buildHome, 'toolchain');
const targetDir = process.env.RPA_TARGET_DIR || path.join(buildHome, 'target');
const assetsDir = process.env.RPA_ASSETS_DIR || path.join(buildHome, 'assets');
const cargoHome = path.join(toolchain, 'cargo');
const rustupHome = path.join(toolchain, 'rustup');
const mingwBin = path.join(toolchain, 'msys2', 'msys64', 'mingw64', 'bin');
const gcc = path.join(mingwBin, 'gcc.exe');
const gxx = path.join(mingwBin, 'g++.exe');
const psExe = path.join(process.env.SystemRoot || 'C:\\Windows', 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe');
const certScript = path.join(repo, 'scripts', 'selfsigned-cert.ps1');
const signScript = path.join(repo, 'scripts', 'sign-selfsigned.ps1');
const selfSignedDir = path.join(repo, 'release-tauri', 'selfsigned');
const signConfigPath = path.join(repo, 'src-tauri', '.selfsigned.sign.conf.json');
const CERT_SUBJECT = 'CN=DictaScript (Test)';
const shimSrc = path.join(repo, 'scripts', 'tools', 'signtool-shim.cs');
const shimPath = path.join(assetsDir, 'signtool-shim.exe');
let selfSignedTimestamp = 'http://timestamp.digicert.com';

function fail(msg) {
  console.error('\n[tauri-installer] ' + msg);
  process.exit(1);
}

function run(cmd, cmdArgs, opts = {}) {
  console.log(`\n[tauri-installer] $ ${cmd} ${cmdArgs.join(' ')}`);
  const res = spawnSync(cmd, cmdArgs, {
    cwd: opts.cwd || repo,
    env: opts.env || process.env,
    stdio: 'inherit',
    windowsHide: false,
  });
  if (res.status !== 0) fail(`命令失败（exit=${res.status}）：${cmd} ${cmdArgs.join(' ')}`);
}

/** 调 PowerShell 证书辅助脚本并把 JSON 结果读回来（避免控制台编码问题） */
function psAction(action, extra = []) {
  const resultFile = path.join(os.tmpdir(), `rpa-cert-${process.pid}-${Date.now()}-${action}.json`);
  const psArgs = ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', certScript, '-Action', action, '-Subject', CERT_SUBJECT, '-ResultFile', resultFile, ...extra];
  const res = spawnSync(psExe, psArgs, { encoding: 'utf-8', windowsHide: true, env: process.env });
  if (res.status !== 0) {
    let detail = '';
    try { detail = fs.readFileSync(resultFile, 'utf-8'); } catch { /* ignore */ }
    fail(`证书操作失败（${action}，exit=${res.status}）：${(res.stderr || res.stdout || detail || '').trim().slice(0, 800)}`);
  }
  let data = null;
  try { data = JSON.parse(fs.readFileSync(resultFile, 'utf-8')); } catch { /* ignore */ }
  try { fs.unlinkSync(resultFile); } catch { /* ignore */ }
  if (!data) fail(`证书操作没有返回结果（${action}）`);
  if (data.error) fail(`证书操作失败（${action}）：${data.error}`);
  return data;
}

function verifyFile(target) {
  try {
    return psAction('verify', ['-Target', target]);
  } catch (e) {
    return { target, status: 'VerifyError', error: String(e && e.message || e) };
  }
}

function fmtSig(v) {
  return {
    file: path.basename(v.target || ''),
    status: v.status,
    signer: v.signerSubject || '',
    timestamp: v.timestampSubject || '无',
    message: v.statusMessage || '',
  };
}

// ---------- 撤销/删除测试证书（无需构建） ----------
if (untrustSelfSigned || removeSelfSignedCert) {
  const action = removeSelfSignedCert ? 'remove' : 'untrust';
  const res = psAction(action, []);
  console.log(`\n[tauri-installer] 已执行 ${action}：`, JSON.stringify(res));
  if (action === 'untrust') {
    console.log('[tauri-installer] 测试证书根信任已撤销；证书仍保留在本机 Cert:\\CurrentUser\\My（可再次 --trust-self-signed）。');
  } else {
    console.log('[tauri-installer] 测试证书已从当前用户证书库移除（含根信任）。');
  }
  process.exit(0);
}

// ---------- 0. 图标（ASCII 路径，绕开 MinGW windres 中文路径问题） ----------
const iconDir = path.join(assetsDir, 'icons');
fs.mkdirSync(iconDir, { recursive: true });
for (const name of ['32x32.png', '128x128.png', '128x128@2x.png', 'icon.ico']) {
  const src = path.join(repo, 'src-tauri', 'icons', name);
  if (!fs.existsSync(src)) fail(`缺少图标：${src}`);
  fs.copyFileSync(src, path.join(iconDir, name));
}

// ---------- 1. 前置产物检查 ----------
const releaseExe = path.join(repo, 'release-tauri', 'DictaScript.exe');
const cliWrapper = path.join(repo, 'release-tauri', 'dicta.exe');
const wvLoader = path.join(repo, 'release-tauri', 'WebView2Loader.dll');
const runtimeExe = path.join(repo, 'src-python', 'dist', 'runtime', 'runtime.exe');
const voiceExe = path.join(repo, 'release-voice', 'DictaScript-Voice', 'DictaScript 语音助手.exe');
const portableVoice = path.join(repo, 'release-tauri', 'voice-assistant', path.basename(voiceExe));
const installerConfig = path.join(repo, 'src-tauri', 'tauri.installer.conf.json');

if (!skipBuild) {
  const buildArgs = [path.join(repo, 'scripts', 'tauri-build.mjs'), '--release'];
  if (!full) buildArgs.push('--skip-py');
  run(process.execPath, buildArgs, { env: process.env });
}
for (const [label, p] of [['release 壳', releaseExe], ['CLI 启动器', cliWrapper], ['WebView2Loader.dll', wvLoader], ['加固运行时', runtimeExe], ['语音助手', voiceExe], ['便携语音助手', portableVoice]]) {
  if (!fs.existsSync(p)) fail(`缺少前置产物 ${label}：${p}\n请先运行 node scripts/tauri-build.mjs --release（或去掉 --skip-build）`);
}
if (!fs.readFileSync(voiceExe).equals(fs.readFileSync(portableVoice))) fail('便携版与待安装的语音助手不一致，请重新构建。');
if (!fs.existsSync(installerConfig)) fail(`缺少安装包配置：${installerConfig}`);
if (selfSigned) {
  for (const [label, p] of [['证书辅助脚本', certScript], ['自签名脚本', signScript]]) {
    if (!fs.existsSync(p)) fail(`缺少${label}：${p}`);
  }
  if (!fs.existsSync(psExe)) fail(`找不到 PowerShell：${psExe}`);
}

const tauriCli = path.join(repo, 'node_modules', '@tauri-apps', 'cli', 'tauri.js');
if (!fs.existsSync(tauriCli)) fail('未安装 @tauri-apps/cli：请先运行 npm install');

// ---------- 1.5 自签名证书准备 ----------
let certInfo = null;
if (selfSigned) {
  fs.mkdirSync(selfSignedDir, { recursive: true });
  const cerPath = path.join(selfSignedDir, 'DictaScript-Test.cer');
  certInfo = psAction('ensure', ['-OutCer', cerPath]);
  console.log('\n[tauri-installer] 自签名测试证书：');
  console.log(`  主题：${certInfo.subject}`);
  console.log(`  指纹：${certInfo.thumbprint}`);
  console.log(`  有效期至：${certInfo.notAfter}`);
  console.log(`  私钥：${certInfo.hasPrivateKey ? '不可导出（KeyExportPolicy NonExportable）' : '缺失'}`);
  console.log(`  公开证书：${certInfo.cerPath}`);
  if (trustSelfSigned) {
    const trustRes = psAction('trust', ['-OutCer', cerPath]);
    console.log(`  已加入当前用户受信任根：${trustRes.trustedRoot ? '是' : '否'}（仅本机，测试用）`);
  } else {
    console.log('  未加入受信任根：本机签名校验状态会显示未知发布者；要本地显示 Valid 可加 --trust-self-signed（可 --untrust-self-signed 撤销）');
  }
  const timestampUrl = process.env.RPA_SELF_SIGNED_TIMESTAMP !== undefined
    ? process.env.RPA_SELF_SIGNED_TIMESTAMP
    : 'http://timestamp.digicert.com';
  selfSignedTimestamp = timestampUrl;
  const signCfg = {
    bundle: {
      windows: {
        signCommand: {
          cmd: psExe,
          args: ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', signScript, '%1', '-Subject', CERT_SUBJECT, '-TimestampUrl', timestampUrl],
        },
      },
    },
  };
  fs.writeFileSync(signConfigPath, JSON.stringify(signCfg, null, 2), 'utf-8');
  console.log(`[tauri-installer] 已生成签名配置：${signConfigPath}（timestamp=${timestampUrl || '无'}）`);

  // Tauri bundler 在 NSIS 阶段仍会直接调用 signtool（verify / 签名安装器或卸载器）；
  // 本机没装 Windows SDK，所以用 .NET Framework 的 csc.exe 现场编译一个轻量 signtool 代理。
  const csc = path.join(process.env.SystemRoot || 'C:\\Windows', 'Microsoft.NET', 'Framework64', 'v4.0.30319', 'csc.exe');
  if (!fs.existsSync(csc)) fail(`找不到 csc.exe（${csc}）；无法编译自签名用的 signtool 代理`);
  if (!fs.existsSync(shimSrc)) fail(`缺少 signtool 代理源码：${shimSrc}`);
  run(csc, ['/nologo', '/target:exe', `/out:${shimPath}`, shimSrc], { env: process.env });
  if (!fs.existsSync(shimPath)) fail(`signtool 代理编译失败：${shimPath}`);
  console.log(`[tauri-installer] 已编译 signtool 代理：${shimPath}`);
}

// ---------- 2. Tauri CLI 打包 NSIS ----------
const env = {
  ...process.env,
  CARGO_HOME: cargoHome,
  RUSTUP_HOME: rustupHome,
  CARGO_TARGET_DIR: targetDir,
  PATH: [path.join(cargoHome, 'bin'), mingwBin, process.env.PATH || ''].join(';'),
  CC: gcc,
  CXX: gxx,
  PYTHONUTF8: '1',
  PYTHONIOENCODING: 'utf-8',
};
delete env.TAURI_CONFIG; // 让 --config 生效（避免与旧的 TAURI_CONFIG 叠加）
if (selfSigned) {
  // 让 Tauri bundler 的 verify / NSIS 阶段签名都走我们的自签名代理（不依赖 Windows SDK）
  env.TAURI_WINDOWS_SIGNTOOL_PATH = shimPath;
  env.RPA_SIGNTOOL_SHIM_SCRIPT = signScript;
  env.RPA_SIGNTOOL_SHIM_SUBJECT = CERT_SUBJECT;
  env.RPA_SIGNTOOL_SHIM_TIMESTAMP = selfSignedTimestamp;
}

// Render installer icon paths from the actual assets directory instead of
// retaining a machine-specific absolute path in the tracked config.
const generatedInstallerConfig = path.join(repo, 'src-tauri', '.rpa-installer.generated.conf.json');
const renderedConfig = fs.readFileSync(installerConfig, 'utf8').replaceAll(
  '__RPA_ASSETS_DIR__', assetsDir.replace(/\\/g, '/'),
);
fs.writeFileSync(generatedInstallerConfig, renderedConfig, 'utf-8');
const cliArgs = [tauriCli, 'build', '--bundles', 'nsis', '--config', generatedInstallerConfig];
if (selfSigned) cliArgs.push('--config', signConfigPath);
try {
  run(process.execPath, cliArgs, { cwd: path.join(repo, 'src-tauri'), env });
} finally {
  try { fs.unlinkSync(generatedInstallerConfig); } catch { /* ignore */ }
}
if (selfSigned) {
  try { fs.unlinkSync(signConfigPath); } catch { /* 清理临时签名配置（已 gitignore，失败无所谓） */ }
}

// ---------- 3. 收集安装包 ----------
const conf = JSON.parse(fs.readFileSync(path.join(repo, 'src-tauri', 'tauri.conf.json'), 'utf-8'));
const version = String(conf.version || '0.0.0');
const product = String(conf.productName || 'DictaScript');
const candidates = [
  path.join(targetDir, 'release', 'bundle', 'nsis'),
  path.join(repo, 'src-tauri', 'target', 'release', 'bundle', 'nsis'),
];
let built = null;
for (const dir of candidates) {
  if (!fs.existsSync(dir)) continue;
  const exes = fs.readdirSync(dir).filter((n) => n.toLowerCase().endsWith('.exe')).map((n) => path.join(dir, n));
  if (exes.length) {
    exes.sort((a, b) => fs.statSync(b).mtimeMs - fs.statSync(a).mtimeMs);
    built = exes[0];
    break;
  }
}
if (!built) fail(`打包完成但没找到 NSIS 安装包（检查 ${candidates.join(' 或 ')}）`);

if (selfSigned) {
  // 自签名测试产物单独放 release-tauri/selfsigned/，不覆盖正式（未签名）安装包
  const outName = `DictaScript-Setup-${version}-selfsigned.exe`;
  const outPath = path.join(selfSignedDir, outName);
  fs.copyFileSync(built, outPath);
  const signedAppSrc = path.join(targetDir, 'release', 'dictascript.exe');
  const signedAppDst = path.join(selfSignedDir, 'DictaScript-selfsigned.exe');
  if (fs.existsSync(signedAppSrc)) {
    fs.copyFileSync(signedAppSrc, signedAppDst);
    // 观察：Tauri NSIS 打包结束后会把 target/release/dictascript.exe 还原成未签名版本
    //（安装包里的应用 exe 是已签名的）；便携测试 exe 这里单独再签一次，避免拿到的副本没有签名。
    const appSign = spawnSync(psExe, ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', signScript, signedAppDst, '-Subject', CERT_SUBJECT, '-TimestampUrl', selfSignedTimestamp], { encoding: 'utf-8', windowsHide: true, env: process.env });
    if (appSign.status !== 0) fail(`便携测试 exe 补签失败：${(appSign.stderr || appSign.stdout || '').trim().slice(0, 500)}`);
  }
  const mb = (fs.statSync(outPath).size / 1024 / 1024).toFixed(1);
  const sha = crypto.createHash('sha256').update(fs.readFileSync(outPath)).digest('hex');
  const verifyInstaller = verifyFile(outPath);
  const verifyApp = fs.existsSync(signedAppDst) ? verifyFile(signedAppDst) : null;
  console.log(`\n[tauri-installer] 🧪 自签名测试安装包：${outPath}（${mb} MB）`);
  console.log(`[tauri-installer] SHA256：${sha}`);
  console.log('[tauri-installer] 签名校验（安装包）：' + JSON.stringify(fmtSig(verifyInstaller)));
  if (verifyApp) console.log('[tauri-installer] 签名校验（应用 exe）：' + JSON.stringify(fmtSig(verifyApp)));
  console.log(`[tauri-installer] 公开证书：${path.join(selfSignedDir, 'DictaScript-Test.cer')}`);
  console.log('[tauri-installer] ⚠️ 自签名仅用于本机验证签名/安装链路：其它电脑不信任测试根，仍会拦截；切勿对外分发。');
  console.log(`[tauri-installer] 撤销测试根信任：node scripts/tauri-installer.mjs --untrust-self-signed；彻底删除测试证书：node scripts/tauri-installer.mjs --remove-self-signed-cert`);
  if (!verifyInstaller.signerSubject) fail('自签名构建后安装包没有签名——请检查 signCommand 配置/脚本输出');
  process.exit(0);
}

const outName = `DictaScript-Setup-${version}.exe`;
const outPath = path.join(repo, 'release-tauri', outName);
fs.copyFileSync(built, outPath);
const mb = (fs.statSync(outPath).size / 1024 / 1024).toFixed(1);
const sha = crypto.createHash('sha256').update(fs.readFileSync(outPath)).digest('hex');
console.log(`\n[tauri-installer] ✅ 安装包：${outPath}（${mb} MB）`);
console.log(`[tauri-installer] SHA256：${sha}`);
console.log(`[tauri-installer] 产品：${product} v${version}；静默安装：Setup.exe /S；静默卸载：uninstall.exe /S`);
console.log('[tauri-installer] 如需自签名测试签名流程：加 --self-signed（产物在 release-tauri/selfsigned/，不影响本安装包）');
