// node scripts/check-platform-voice.mjs <absolute evidence directory> [dist]
// Runs the production editor offline. No Tauri process, microphone, user profile or real desktop input.
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { existsSync } from 'node:fs';
import { mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { isAbsolute, join, resolve } from 'node:path';
import { tmpdir } from 'node:os';

const out = process.argv[2];
assert.ok(out && isAbsolute(out), 'Specify an absolute evidence directory outside the repo');
const dist = resolve(process.argv[3] || 'dist');
const origin = 'http://127.0.0.1:17826'; // Intercepted by page.route; there is no server.
const executablePath = [process.env.CHROME_PATH,
  join(process.env.LOCALAPPDATA || '', 'Google/Chrome/Application/chrome.exe'),
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'].find(p => p && existsSync(p));
assert.ok(executablePath, 'Set CHROME_PATH to the installed Chromium browser executable');
const scratch = await mkdtemp(join(tmpdir(), 'rpa-platform-voice-'));
let browser;
try {
  // Set these before importing Playwright: its ephemeral profile and downloads use os.tmpdir().
  Object.assign(process.env, {
    APPDATA: join(scratch, 'AppData/Roaming'), LOCALAPPDATA: join(scratch, 'AppData/Local'), USERPROFILE: scratch,
    TEMP: join(scratch, 'AppData/Local/Temp'), TMP: join(scratch, 'AppData/Local/Temp'), HOME: scratch, PYTHONDONTWRITEBYTECODE: '1',
    DESKTOP_AGENT_CONFIG: join(scratch, 'desktop-agent.json'), DESKTOP_AGENT_DATA: join(scratch, 'data'),
  });
  for (const dir of [out, process.env.APPDATA, process.env.LOCALAPPDATA, process.env.TEMP, process.env.DESKTOP_AGENT_DATA]) {
    await mkdir(dir, { recursive: true });
  }
  const { chromium } = await import('playwright');
  browser = await chromium.launch({ executablePath, headless: true, args: ['--disable-background-networking'] });
  const report = { started: new Date().toISOString(), browser: browser.version(), assets: {}, checks: [] };
  const exeDir = 'C:\\测试 安装目录';
  const exe = `${exeDir}\\voice-assistant\\DictaScript 语音助手.exe`;
  for (const width of [1100, 1280, 1366, 1480, 1481, 1536]) {
    const page = await browser.newPage({ viewport: { width, height: 800 }, deviceScaleFactor: 1,
      locale: 'zh-CN', serviceWorkers: 'block', reducedMotion: 'reduce' });
    page.setDefaultTimeout(7000);
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    await page.route('**/*', async route => {
      const url = new URL(route.request().url());
      const file = url.pathname.slice(1) || 'index.html';
      if (url.origin !== origin || !/^(?:index\.html|(?:favicon|icon)\.(?:ico|png|svg)|assets\/[\w.-]+\.(?:js|css))$/.test(file)) {
        errors.push(`Blocked unexpected request: ${url.origin}/${file}`);
        return route.abort();
      }
      const body = await readFile(join(dist, file));
      const hash = createHash('sha256').update(body).digest('hex');
      assert.equal(report.assets[file] ?? hash, hash, `${file} changed during verification`);
      report.assets[file] = hash;
      const type = { html: 'text/html; charset=utf-8', js: 'text/javascript', css: 'text/css',
        png: 'image/png', svg: 'image/svg+xml', ico: 'image/x-icon' }[file.split('.').pop()];
      await route.fulfill({ body, contentType: type });
    });
    await page.addInitScript(({ exeDir }) => {
      const calls = window.checkCalls = [];
      window.__TAURI__ = { core: { invoke: async (command, args, options) => {
        const cmd = options?.headers?.['x-py-cmd'] || command;
        if (cmd === 'runner_mode') return false;
        if (cmd === 'scheduler.pollEvents' || cmd === 'browser.pollEvents') return { events: [], nextSince: 0 };
        calls.push({ cmd, args });
        if (cmd === 'app_paths') return { exeDir };
        if (cmd === 'fs.exists') return { exists: !window.missingVoice, isFile: !window.missingVoice };
        if (cmd === 'process.start') return { success: true, pid: 1234 };
        throw new Error(`Unexpected invoke: ${cmd}`);
      } } };
    }, { exeDir });
    const toolbar = page.locator('.app-toolbar');
    const voice = toolbar.getByRole('button', { name: '语音助手', exact: true });
    const shot = (name, height) => page.screenshot({ path: join(out, `${width}-${name}.png`),
      animations: 'disabled', clip: { x: 0, y: 0, width, height } });
    const checkLayout = async label => {
      const metrics = await toolbar.evaluate(el => {
        const buttons = [...el.querySelectorAll('button')].map(b => {
          const r = b.getBoundingClientRect();
          const hit = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
          return { name: b.getAttribute('aria-label'), left: r.left, right: r.right,
            width: r.width, height: r.height, clickable: !b.disabled && b.contains(hit) };
        });
        return { clientWidth: el.clientWidth, scrollWidth: el.scrollWidth, buttons };
      });
      const { buttons } = metrics;
      assert.equal(metrics.clientWidth, width);
      assert.equal(metrics.scrollWidth, width, `${width} ${label}: toolbar overflow`);
      for (const [i, b] of buttons.entries()) {
        assert.ok(b.clickable && b.width >= 20 && b.height >= 20 && b.left >= 0 && b.right <= width &&
          (!i || buttons[i - 1].right <= b.left), `${width} ${label}: ${JSON.stringify(b)}`);
      }
      for (const name of ['语音助手', 'AI 助手', '最小化', '最大化', '关闭']) {
        assert.ok(buttons.some(b => b.name === name), `Missing ${name}`);
        await toolbar.getByRole('button', { name, exact: true }).click({ trial: true });
      }
      return metrics;
    };
    try {
      await page.goto(`${origin}/`);
      await voice.waitFor();
      await page.evaluate(() => document.fonts.ready);
      assert.ok(await voice.locator('svg[data-icon="audio"]').isVisible());
      assert.equal(await voice.locator('.tb-label-optional').isVisible(), width > 1480);
      await shot('toolbar', 66);
      const idle = await checkLayout('idle');
      await toolbar.locator('.flow-name').click();
      const rename = toolbar.getByRole('textbox');
      await rename.fill('长流程名测试'.repeat(12));
      const editing = await checkLayout('editing');
      await rename.press('Enter');
      const longName = await checkLayout('long name');
      await voice.dblclick();
      const info = page.locator('.ant-message-info');
      await info.getByText('已请求打开语音助手', { exact: false }).waitFor();
      await shot('requested', 152);
      const success = await page.evaluate(() => window.checkCalls);
      assert.deepEqual(success.map(c => c.cmd), ['app_paths', 'fs.exists', 'process.start']);
      assert.equal(success[1].args.path, exe);
      assert.deepEqual(success[2].args, { filePath: exe, args: '--ui', workDir: exeDir, waitForExit: false, windowStyle: 'normal' });
      // Reload to reset both the short double-click guard and the prior notification.
      await page.reload();
      await voice.waitFor();
      await page.evaluate(() => { window.missingVoice = true; });
      await voice.click();
      const failure = page.locator('.ant-message-error');
      await failure.getByText('未找到随包的语音助手', { exact: false }).waitFor();
      const errorText = await failure.innerText();
      assert.match(errorText, /重新安装/);
      assert.equal(await page.locator('.ant-message-success,.ant-message-info').count(), 0);
      const missing = await page.evaluate(() => window.checkCalls);
      assert.deepEqual(missing.map(c => c.cmd), ['app_paths', 'fs.exists']);
      assert.equal(missing[1].args.path, exe);
      await shot('missing', 172);
      assert.deepEqual(errors, []);
      report.checks.push({ width, idle, editing, longName, success, missing, errorText });
      console.log(`OK ${width}px: ${idle.buttons.length} buttons; rightmost=${idle.buttons.at(-1).right}; --ui once; missing package visible`);
    } catch (error) {
      console.error(`FAIL ${width}px`, errors, await page.evaluate(() => window.checkCalls));
      await shot('failure', 230);
      throw error;
    } finally {
      await page.close();
    }
  }
  await writeFile(join(out, 'toolbar-report.json'), JSON.stringify({ ...report, finished: new Date().toISOString() }, null, 2));
} finally {
  await browser?.close();
  await rm(scratch, { recursive: true, force: true, maxRetries: 3 });
}
