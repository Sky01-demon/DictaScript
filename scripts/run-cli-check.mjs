// 用 esbuild 打包 cli-check.ts 后在 Node 中执行（CLI 无界面运行逻辑检查）
// 运行：node scripts/run-cli-check.mjs
import { build } from 'esbuild';
import { pathToFileURL, fileURLToPath } from 'node:url';
import path from 'node:path';
import fs from 'node:fs';

const here = path.dirname(fileURLToPath(import.meta.url));
const outfile = path.join(here, '.cli-check-bundle.cjs');

await build({
  entryPoints: [path.join(here, 'cli-check.ts')],
  bundle: true,
  platform: 'node',
  format: 'cjs',
  outfile,
  external: ['node-cron', 'playwright', 'playwright-core'],
  logLevel: 'silent',
});

process.on('exit', () => { try { fs.unlinkSync(outfile); } catch { /* 删不掉就算了 */ } });

await import(pathToFileURL(outfile).href);
