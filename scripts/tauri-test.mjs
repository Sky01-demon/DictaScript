#!/usr/bin/env node
/**
 * 运行 DictaScript 的 Python 后端测试（真实窗口：charmap / Tk / 本机 mock AI）。
 *
 * 用法：node scripts/tauri-test.mjs
 * 可选：node scripts/tauri-test.mjs --ui  （顺便构建 Tauri 工作台前端并做类型检查）
 *
 * 注意：会操作真实桌面（移动鼠标、输入按键、读写剪贴板）。macOS 上只跑不碰桌面的测试：
 *   python -m unittest discover -s src-python/tests -p test_macos_headless.py
 */
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { venvPython } from './lib/python-venv.mjs';

const repo = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const withUi = process.argv.includes('--ui');
const vpy = venvPython(repo);

function run(cmd, args, opts = {}) {
  console.log(`\n[tauri-test] $ ${cmd} ${args.join(' ')}`);
  const r = spawnSync(cmd, args, { cwd: opts.cwd || repo, env: opts.env || process.env, stdio: 'inherit' });
  if (r.status !== 0) {
    console.error(`[tauri-test] 失败（exit=${r.status}）`);
    process.exit(r.status || 1);
  }
}

if (!fs.existsSync(vpy)) {
  console.error(`找不到 Python 虚拟环境：${vpy}\n请先准备 src-python/.venv 并安装 src-python/pyproject.toml 中的依赖。`);
  process.exit(1);
}

const env = { ...process.env, PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8' };
run(vpy, ['-m', 'unittest', 'discover', '-s', 'tests', '-v'], { cwd: path.join(repo, 'src-python'), env });

if (withUi) {
  run(process.execPath, [path.join(repo, 'node_modules', 'typescript', 'bin', 'tsc'), '--noEmit'], { env });
  run(process.execPath, [path.join(repo, 'node_modules', 'vite', 'bin', 'vite.js'), 'build'], { env });
}
console.log('\n[tauri-test] 全部通过 ✅');
