// Headless renderer regression checks for desktop-agent/web/index.html — no mic, desktop input or network.
// 运行：node scripts/check-webui-state-regression.mjs
import assert from 'node:assert/strict';
import { existsSync } from 'node:fs';
import { resolve, join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { chromium } from 'playwright';

const html = pathToFileURL(fileURLToPath(new URL('../desktop-agent/web/index.html', import.meta.url))).href;
const executablePath = [process.env.CHROME_PATH, chromium.executablePath(),
  join(process.env.LOCALAPPDATA || '', 'Google/Chrome/Application/chrome.exe'),
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'].find(p => p && existsSync(p));

const browser = await chromium.launch({ headless: true, executablePath });

async function openMockPage(initState = {}) {
  const page = await browser.newPage({ viewport: { width: 760, height: 550 }, reducedMotion: 'reduce' });
  page.setDefaultTimeout(8000);
  await page.route(/^https?:/, route => route.abort());
  await page.addInitScript((initPatch) => {
    const st = window.testState = Object.assign({
      ready: true, busy: false, phase: 'idle', status: '就绪', status_kind: 'info',
      model: { route: 'cloud', model: '测试模型', ok: true }, routes: {}, network_mode: 'internet',
      mode: 'single', voice_enabled: true, voice_route: 'sensevoice', voice_auto_stop: true, voice_silence_ms: 500,
      voice_cloud_model: '原模型', voice_cloud_base_url: 'https://example.invalid', voice_hotwords: ['词库甲'],
      voice_smart_correction: true, voice_corrections: [], ui_edge_snap: true, ui_edge_auto_hide: false,
      permanent_grant: { grantable: ['send'], enabled: false, categories: [] },
    }, initPatch);
    const calls = window.testCalls = [];
    const snapshot = () => structuredClone(st);
    const bridge = {
      ready: snapshot,
      get_state: () => {
        if (window.holdNextGetState) {
          window.holdNextGetState = false;
          const snap = snapshot();
          return new Promise(resolve => { window.__held = { snap, resolve }; });
        }
        return snapshot();
      },
      resize_height: () => ({ ok: true }),
      reader_control: () => ({ ok: true }),
      confirm: () => { window.confirmCalls = (window.confirmCalls || 0) + 1; Object.assign(st, { phase: 'executing', busy: true, plan: null, status: '执行中' }); return { ok: true }; },
      send_review: (text) => { window.sentReviewTexts = window.sentReviewTexts || []; window.sentReviewTexts.push(text); Object.assign(st, { phase: 'thinking', voice_review: false, busy: true }); return { ok: true }; },
      stop: () => { Object.assign(st, { phase: 'idle', voice_recording: false, voice_busy: false, busy: false }); return { ok: true }; },
      set_mini: () => ({ ok: true }),
      set_compact: (c) => { st.compact = c; return { ok: true }; },
      set_edge_snap: () => ({ ok: true }),
      set_edge_auto_hide: () => ({ ok: true }),
      set_mode: () => ({ ok: true }),
      list_voice_input_devices: () => ({ ok: true, devices: [] }),
      list_cloud_models: () => ({ ok: true, models: ['测试模型'] }),
      set_voice_preferences: () => ({ ok: true }),
    };
    window.pywebview = { api: new Proxy(bridge, { get(obj, key) {
      return async (...args) => {
        if (key !== 'get_state') calls.push([key, ...args]);
        const r = obj[key]?.(...args);
        return r !== undefined && r !== null ? r : { ok: true, state: snapshot() };
      };
    } }) };
  }, initState);
  await page.goto(html);
  await page.waitForFunction(() => window.__agentTest && window.__agentTest.ready());
  return page;
}

const tests = [];
const test = (name, fn) => tests.push([name, fn]);
const el = (page, id) => page.locator('#' + id);

test('语音核对有旧草稿：未动草稿仍禁发，用户手动修改后可经 send_review 发送', async () => {
  const page = await openMockPage();
  try {
    await el(page, 'cmdInput').fill('我的旧草稿');
    await page.evaluate(() => Object.assign(window.testState, {
      voice_review: true, phase: 'review', voice_transcript: '打开记事本', voice_generation: 42, busy: false,
    }));
    await page.waitForFunction(() => document.getElementById('voiceEditBtn').textContent === '使用识别文字');
    assert.equal(await el(page, 'sendBtn').isDisabled(), true);

    await el(page, 'cmdInput').click();
    await page.keyboard.press('End');
    await page.keyboard.type('（已人工修改）');
    await page.waitForTimeout(50);
    assert.equal(await el(page, 'sendBtn').isDisabled(), false);

    await el(page, 'sendBtn').click();
    await page.waitForTimeout(100);
    const sent = await page.evaluate(() => window.sentReviewTexts || []);
    assert.ok(sent.length === 1 && sent[0].includes('已人工修改'), `实际发送记录=${JSON.stringify(sent)}`);
  } finally { await page.close(); }
});

test('确认期间在途旧 get_state 快照不得把已确认状态刷回 confirm', async () => {
  const page = await openMockPage({
    busy: true, phase: 'confirm', status: '待确认', status_kind: 'waiting',
    plan: { say: '执行测试动作', actions: [], descriptions: [], gate: { categories: [] } },
  });
  try {
    await page.waitForFunction(() => window.__agentTest.phase() === 'confirm');
    await page.evaluate(() => { window.holdNextGetState = true; });
    await page.waitForFunction(() => !!window.__held, null, { timeout: 5000 });
    await page.evaluate(() => window.__agentTest.approve());
    await page.waitForFunction(() => (window.confirmCalls || 0) === 1);
    await page.evaluate(() => new Promise(res => { window.__held.resolve(window.__held.snap); setTimeout(res, 40); }));
    const ph = await page.evaluate(() => window.__agentTest.phase());
    assert.notEqual(ph, 'confirm');
  } finally { await page.close(); }
});

test('停止后同样不被在途旧快照覆盖', async () => {
  const page = await openMockPage({ busy: true, phase: 'thinking', status: '执行中' });
  try {
    await page.waitForFunction(() => window.__agentTest.phase() === 'thinking');
    await page.evaluate(() => { window.holdNextGetState = true; });
    await page.waitForFunction(() => !!window.__held, null, { timeout: 5000 });
    await page.evaluate(() => window.__agentTest.stop());
    await page.evaluate(() => new Promise(res => { window.__held.resolve(window.__held.snap); setTimeout(res, 40); }));
    assert.notEqual(await page.evaluate(() => window.__agentTest.phase()), 'thinking');
  } finally { await page.close(); }
});

test('设置面板因指令活动自动关闭后重开，不残留未保存的旧编辑值', async () => {
  const page = await openMockPage();
  try {
    await el(page, 'settingsBtn').click();
    const origVal = await el(page, 'voiceHotwords').inputValue();
    await el(page, 'voiceHotwords').fill('临时未保存的热词');
    assert.equal(await el(page, 'voiceHotwords').inputValue(), '临时未保存的热词');

    await page.evaluate(() => Object.assign(window.testState, { busy: true, phase: 'thinking', voice_recording: false }));
    await page.waitForFunction(() => document.getElementById('settingsBtn').disabled === true);
    await page.evaluate(() => Object.assign(window.testState, { busy: false, phase: 'idle' }));
    await page.waitForFunction(() => document.getElementById('settingsBtn').disabled === false);

    await el(page, 'settingsBtn').click();
    await page.waitForTimeout(80);
    assert.equal(await el(page, 'voiceHotwords').inputValue(), origVal);
  } finally { await page.close(); }
});

let pass = 0, fail = 0;
try {
  for (const [name, fn] of tests) {
    try { await fn(); console.log(`  ✓ ${name}`); pass++; }
    catch (e) { console.log(`  ✗ ${name} -> ${e.message}`); fail++; }
  }
} finally {
  await browser.close();
}
console.log(`\n结果: ${pass} 通过, ${fail} 失败`);
process.exit(fail ? 1 : 0);
