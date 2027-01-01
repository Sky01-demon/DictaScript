/**
 * tauri-test.mjs 的单元测试：在临时目录里放一个假的虚拟环境，不运行真正的后端测试。
 *
 * 运行：node --test scripts/tests/tauri-test.test.mjs
 */
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { venvPython } from '../lib/python-venv.mjs';

const scripts = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

/** 只含 tauri-test.mjs 的假仓库。 */
function fakeRepo(t) {
  const repo = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), 'ds-tauri-test-')));
  t.after(() => fs.rmSync(repo, { recursive: true, force: true }));
  for (const file of ['tauri-test.mjs', 'lib/python-venv.mjs']) {
    fs.mkdirSync(path.dirname(path.join(repo, 'scripts', file)), { recursive: true });
    fs.copyFileSync(path.join(scripts, file), path.join(repo, 'scripts', file));
  }
  return repo;
}

const runTests = (repo) => spawnSync(process.execPath, [path.join(repo, 'scripts', 'tauri-test.mjs')], { encoding: 'utf8' });

test('各平台的虚拟环境解释器路径', () => {
  const venv = path.join('/r', 'src-python', '.venv');
  assert.equal(venvPython('/r', 'win32'), path.join(venv, 'Scripts', 'python.exe'));
  assert.equal(venvPython('/r', 'darwin'), path.join(venv, 'bin', 'python'));
  assert.equal(venvPython('/r', 'linux'), path.join(venv, 'bin', 'python'));
});

test('没有虚拟环境时报出当前平台的路径并失败', (t) => {
  const repo = fakeRepo(t);
  const res = runTests(repo);
  assert.equal(res.status, 1);
  assert.ok(res.stderr.includes(venvPython(repo)), res.stderr);
});

test('用虚拟环境里的解释器运行后端测试，并传回失败状态', { skip: process.platform === 'win32' && '假解释器是 shell 脚本' }, (t) => {
  const repo = fakeRepo(t);
  const python = venvPython(repo);
  fs.mkdirSync(path.dirname(python), { recursive: true });
  const install = (exit) => fs.writeFileSync(python, `#!/bin/sh\necho "$PWD: $*"\nexit ${exit}\n`, { mode: 0o755 });
  install(0);
  const ok = runTests(repo);
  assert.equal(ok.status, 0, ok.stderr);
  assert.ok(ok.stdout.includes(`${path.join(repo, 'src-python')}: -m unittest discover -s tests -v`), ok.stdout);
  install(3);
  assert.equal(runTests(repo).status, 3);
});
