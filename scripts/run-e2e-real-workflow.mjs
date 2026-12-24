// 用 esbuild 打包 e2e-real-workflow.ts 后在 Node 中执行：真实 HTTP + 真实文件读写的完整流程。
import { build } from 'esbuild';
import { pathToFileURL, fileURLToPath } from 'node:url';
import path from 'node:path';
import fs from 'node:fs';

const here = path.dirname(fileURLToPath(import.meta.url));
const outfile = path.join(here, '.real-workflow-bundle.cjs');

await build({
  entryPoints: [path.join(here, 'e2e-real-workflow.ts')],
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
