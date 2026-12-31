// 用 esbuild 打包后 node 跑；验证 image.findText 走 hosted OCR + 坐标换算的逻辑。
// 运行：node scripts/run-findtext-check.mjs
import { build } from 'esbuild';
import { pathToFileURL } from 'node:url';
import path from 'node:path';
import fs from 'node:fs';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const outfile = path.join(here, '.findtext-check-bundle.cjs');

await build({
  entryPoints: [path.join(here, 'findtext-check.ts')],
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
