// 打包并执行 e2e-intranet-workflow.ts：全程无公网，访问本机内网私有 IP 上的本地 HTTP 数据服务。
import { build } from 'esbuild';
import { pathToFileURL, fileURLToPath } from 'node:url';
import path from 'node:path';
import fs from 'node:fs';

const here = path.dirname(fileURLToPath(import.meta.url));
const outfile = path.join(here, '.intranet-workflow-bundle.cjs');
await build({
  entryPoints: [path.join(here, 'e2e-intranet-workflow.ts')],
  bundle: true, platform: 'node', format: 'cjs', outfile,
  external: ['node-cron', 'playwright', 'playwright-core'],
  alias: { electron: path.join(here, 'electron-stub.cjs') }, logLevel: 'silent',
});
process.on('exit', () => { try { fs.unlinkSync(outfile); } catch { /* ignore */ } });
await import(pathToFileURL(outfile).href);
