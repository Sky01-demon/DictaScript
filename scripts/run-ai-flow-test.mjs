#!/usr/bin/env node
/**
 * 运行 AI 流程规整/预检的纯逻辑回归测试（scripts/ai-flow.test.ts）。
 * 用 esbuild 临时打包后在 Node 里执行；不启动应用、不访问网络。
 */
import { buildSync } from 'esbuild';
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const repo = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const out = path.join(os.tmpdir(), `free-rpa-ai-flow-test-${process.pid}.cjs`);
let code = 1;
try {
  buildSync({
    entryPoints: [path.join(repo, 'scripts', 'ai-flow.test.ts')],
    bundle: true,
    platform: 'node',
    format: 'cjs',
    outfile: out,
    logLevel: 'warning',
    absWorkingDir: repo,
  });
  const r = spawnSync(process.execPath, [out], { stdio: 'inherit' });
  code = r.status ?? 1;
} finally {
  try { fs.unlinkSync(out); } catch { /* ignore */ }
}
process.exit(code);
