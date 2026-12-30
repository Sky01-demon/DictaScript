// 打包并执行 flow-engine 离线回归检查（无 GUI、无浏览器、无外部服务）。
// 运行：node scripts/run-flow-engine-check.mjs
import { build } from 'esbuild';
import { pathToFileURL } from 'node:url';
import path from 'node:path';
import fs from 'node:fs';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const outfile = path.join(here, '.flow-engine-regression-bundle.cjs');

await build({
  entryPoints: [path.join(here, 'flow-engine-regression-check.ts')],
  bundle: true,
  platform: 'node',
  format: 'cjs',
  outfile,
  external: ['node-cron', 'playwright', 'playwright-core'],
  alias: {
    electron: path.join(here, 'electron-stub.cjs'),
    antd: path.join(here, 'antd-check-stub.cjs'),
  },
  logLevel: 'silent',
});

process.on('exit', () => { try { fs.unlinkSync(outfile); } catch { /* ignore */ } });

await import(pathToFileURL(outfile).href);
