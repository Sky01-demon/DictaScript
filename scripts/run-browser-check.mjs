// 用 esbuild 打包 browser-manager-check.ts 后在普通 Node 中执行（无窗口、不启动真实浏览器）。
// 运行：node scripts/run-browser-check.mjs
import { build } from 'esbuild';
import { pathToFileURL } from 'node:url';
import path from 'node:path';
import fs from 'node:fs';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const outfile = path.join(here, '.browser-check-bundle.cjs');

await build({
  entryPoints: [path.join(here, 'browser-manager-check.ts')],
  bundle: true,
  platform: 'node',
  format: 'cjs',
  outfile,
  external: ['node-cron', 'playwright', 'playwright-core'],
  alias: { electron: path.join(here, 'electron-stub.cjs') },
  logLevel: 'silent',
});

process.on('exit', () => { try { fs.unlinkSync(outfile); } catch { /* ignore */ } });

await import(pathToFileURL(outfile).href);
