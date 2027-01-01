/**
 * macOS release 打包的单元测试。不需要 macOS / Rust / Nuitka：外部命令只记录、不执行。
 *
 * 运行：node --test scripts/tests/macos-bundle.test.mjs
 */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { assembleMacApp, assertRuntimeStarts, nuitkaPlatformArgs, renderInfoPlist } from '../lib/macos-bundle.mjs';

const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const posixOnly = { skip: process.platform === 'win32' && 'POSIX 权限与符号链接' };

/** 最小的假仓库 + 假构建产物。 */
function fixture(t) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'ds-bundle-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const write = (rel, text = rel) => {
    const file = path.join(root, rel);
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, text);
    return file;
  };
  write('repo/src-tauri/tauri.conf.json', JSON.stringify({
    productName: 'Demo', version: '1.2.3', identifier: 'com.example.demo',
  }));
  write('repo/public/icon.png');
  for (const f of ['LICENSE', 'NOTICE', 'THIRD-PARTY-NOTICES.md', 'licenses/third-party/x.txt']) write(`repo/${f}`);
  const builtExe = write('target/release/dictascript', 'shell');
  write('runtime/runtime', 'backend');
  fs.chmodSync(path.join(root, 'runtime', 'runtime'), 0o755);
  write('runtime/vendor/pynput/COPYING.LGPL');
  return {
    repo: path.join(root, 'repo'),
    builtExe,
    runtimeDir: path.join(root, 'runtime'),
    outDir: path.join(root, 'out'),
  };
}

test('Windows 仍得到改动前 pyproject.toml 里的全部专用参数', () => {
  assert.deepEqual(nuitkaPlatformArgs('win32', 'ignored'), [
    '--mingw64',
    '--experimental=force-accept-windows-gcc',
    '--include-package=comtypes',
    '--include-data-dir=.venv/Lib/site-packages/playwright/driver=playwright/driver',
  ]);
});

test('macOS 不带 Windows 参数，并随附 Playwright driver 的许可文本', () => {
  const args = nuitkaPlatformArgs('darwin', path.join('/sp'));
  assert.ok(!args.some((a) => /mingw|windows|include-package=comtypes/.test(a)));
  assert.ok(args.includes('--include-package=objc'));
  assert.ok(args.includes('--include-package=ctypes'), '随附的 pynput 需要 ctypes.util');
  assert.ok(args.includes('--nofollow-import-to=uiautomation'));
  const notice = path.join('/sp', 'playwright', 'driver', 'package', 'NOTICE');
  assert.ok(args.includes(`--include-data-files=${notice}=playwright/driver/package/NOTICE`));
});

test('其他平台明确报错', () => {
  assert.throws(() => nuitkaPlatformArgs('linux', '/sp'), /linux/);
});

test('pyproject.toml 只保留跨平台参数', () => {
  const text = fs.readFileSync(path.join(repoRoot, 'src-python', 'pyproject.toml'), 'utf8');
  const args = text.slice(text.indexOf('nuitka-args = ['));
  assert.doesNotMatch(args, /mingw|windows-gcc|comtypes|\.venv/);
  assert.match(args, /--nofollow-import-to=pynput/);
});

test('编译后的运行时必须能发出 hello 帧', () => {
  let seen;
  const spawn = (result) => (exe, args, opts) => { seen = opts; return result; };
  const check = (result) => assertRuntimeStarts('/x/runtime', { env: { A: '1' }, spawn: spawn(result) });
  check({ status: 0, stdout: '\0\0{"type":"hello","protocol":2}' });
  assert.equal(seen.env.A, '1');
  assert.equal(seen.env.DICTASCRIPT_RUNTIME_MODE, 'robot');
  assert.equal(seen.input, '');
  assert.throws(() => check({ status: 1, stdout: '', stderr: "No module named 'ctypes.util'" }), /ctypes\.util/);
  assert.throws(() => check({ status: 0, stdout: '' }), /无法启动/);
  assert.throws(() => check({ status: null, error: new Error('ETIMEDOUT') }), /ETIMEDOUT/);
});

test('Info.plist 取自 tauri 配置、转义 XML，缺字段时报错', () => {
  const plist = renderInfoPlist({ productName: 'A & <B>', version: '1.2.3', identifier: 'com.example.ab' });
  assert.match(plist, /<key>CFBundleName<\/key>\n {2}<string>A &amp; &lt;B&gt;<\/string>/);
  assert.match(plist, /<key>CFBundleShortVersionString<\/key>\n {2}<string>1\.2\.3<\/string>/);
  assert.match(plist, /NSAppleEventsUsageDescription/);
  assert.throws(() => renderInfoPlist({ productName: 'A', identifier: 'x' }), /CFBundleShortVersionString/);
});

test('组装出自包含的 .app，并先签名后校验', (t) => {
  const fx = fixture(t);
  const calls = [];
  const app = assembleMacApp({ ...fx, run: (cmd, args) => calls.push([path.basename(cmd), ...args]) });

  assert.equal(app, path.join(fx.outDir, 'Demo.app'));
  const read = (...p) => fs.readFileSync(path.join(app, 'Contents', ...p), 'utf8');
  assert.equal(read('MacOS', 'Demo'), 'shell');
  assert.equal(read('Resources', 'runtime', 'runtime'), 'backend');
  assert.ok(read('Resources', 'runtime', 'vendor', 'pynput', 'COPYING.LGPL'));
  for (const f of ['LICENSE', 'NOTICE', 'THIRD-PARTY-NOTICES.md']) assert.ok(read('Resources', f));
  assert.ok(read('Resources', 'licenses', 'third-party', 'x.txt'));

  const order = calls.map(([cmd, first]) => (cmd === 'codesign' ? `codesign ${first}` : cmd));
  assert.deepEqual(order.slice(-4), ['iconutil', 'xattr', 'codesign --force', 'codesign --verify']);
  assert.ok(calls.some((c) => c[0] === 'sips' && c.includes('1024')), '缺少 512@2x 图标');
  assert.ok(!fs.existsSync(path.join(fx.outDir, '.macos-staging')));
});

test('保留可执行权限与相对符号链接', posixOnly, (t) => {
  const fx = fixture(t);
  fs.symlinkSync('runtime', path.join(fx.runtimeDir, 'alias'));
  const app = assembleMacApp({ ...fx, run: () => {} });
  const contents = path.join(app, 'Contents');
  assert.ok(fs.statSync(path.join(contents, 'MacOS', 'Demo')).mode & 0o100);
  assert.ok(fs.statSync(path.join(contents, 'Resources', 'runtime', 'runtime')).mode & 0o100);
  assert.equal(fs.readlinkSync(path.join(contents, 'Resources', 'runtime', 'alias')), 'runtime');
});

test('签名校验失败时保留上一次的 .app', (t) => {
  const fx = fixture(t);
  const old = path.join(fx.outDir, 'Demo.app');
  fs.mkdirSync(old, { recursive: true });
  fs.writeFileSync(path.join(old, 'marker'), 'previous build');
  const run = (cmd, args) => { if (args[0] === '--verify') throw new Error('bad signature'); };
  assert.throws(() => assembleMacApp({ ...fx, run }), /bad signature/);
  assert.equal(fs.readFileSync(path.join(old, 'marker'), 'utf8'), 'previous build');
});

test('缺少运行时或许可文件时拒绝组装', (t) => {
  const fx = fixture(t);
  fs.rmSync(path.join(fx.repo, 'NOTICE'));
  assert.throws(() => assembleMacApp({ ...fx, run: () => {} }), /NOTICE/);
  fs.rmSync(path.join(fx.runtimeDir, 'runtime'));
  assert.throws(() => assembleMacApp({ ...fx, run: () => {} }), /运行时/);
});
