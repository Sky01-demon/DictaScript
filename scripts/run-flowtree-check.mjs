// 用 esbuild 打包 flowtree-check.ts 后在 Node 中执行（清单模式结构模型 + 引擎新语义的针对性检查）
// 运行：node scripts/run-flowtree-check.mjs
import { build } from 'esbuild';
import { pathToFileURL } from 'node:url';
import path from 'node:path';
import fs from 'node:fs';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const outfile = path.join(here, '.flowtree-check-bundle.cjs');

await build({
  entryPoints: [path.join(here, 'flowtree-check.ts')],
  bundle: true,
  platform: 'node',
  format: 'cjs',
  outfile,
  external: ['node-cron', 'playwright', 'playwright-core'],
  logLevel: 'silent',
});

process.on('exit', () => { try { fs.unlinkSync(outfile); } catch { /* 删不掉就算了 */ } });

await import(pathToFileURL(outfile).href);
