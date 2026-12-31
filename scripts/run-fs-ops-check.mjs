// Electron 文件复制/移动数据保护回归运行器（esbuild 打包后在 Node 中执行，不启动 Electron）。
// 运行：<node> scripts/run-fs-ops-check.mjs
import { build } from 'esbuild';
import { pathToFileURL, fileURLToPath } from 'node:url';
import path from 'node:path';
import fs from 'node:fs';
import os from 'node:os';

const here = path.dirname(fileURLToPath(import.meta.url));
const outfile = path.join(os.tmpdir(), `dicta-fs-ops-check-${process.pid}-${Date.now()}.cjs`);

await build({
  entryPoints: [path.join(here, 'fs-ops-regression.ts')],
  bundle: true,
  platform: 'node',
  format: 'cjs',
  outfile,
  logLevel: 'silent',
});

process.on('exit', () => { try { fs.unlinkSync(outfile); } catch { /* ignore */ } });

try {
  const mod = await import(pathToFileURL(outfile).href);
  const result = await mod.runFsOpsRegression();
  console.log(`\n结果: ${result.passed} 通过, ${result.failed} 失败`);
  if (result.failed > 0) process.exitCode = 1;
} finally {
  try { fs.unlinkSync(outfile); } catch { /* ignore */ }
}
