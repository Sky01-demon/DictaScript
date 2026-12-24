#!/usr/bin/env node
/**
 * 生成 src-python/rpa_backend/picker_scripts.py：
 *  - 智能定位器直接复用 browser-extension/smart-locator.js（与 Electron 拾取器同源）；
 *  - 拾取器脚本（悬停高亮 + 点击返回候选 + Esc 取消）与 Electron browser-manager 的 PICKER_SCRIPT 同语义。
 *
 * 为什么要内嵌成 Python 字符串：Tauri release 用 Nuitka 打包，Python 后端运行时读不到仓库里的 JS 文件；
 * 内嵌成字符串常量也会被 Nuitka 加固一起加密。
 *
 * 更新智能定位器后重新执行：node scripts/gen-picker-scripts.mjs
 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const repo = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const smartPath = path.join(repo, 'browser-extension', 'smart-locator.js');
const outPath = path.join(repo, 'src-python', 'rpa_backend', 'picker_scripts.py');

const SMART_LOCATOR_JS = fs.readFileSync(smartPath, 'utf-8');

// 与 electron/browser-manager.ts 的 PICKER_SCRIPT 同语义：捕获级监听、蓝色高亮框、点选返回 window.__rpaSmartLocators(el)
const PICKER_FUNCTION_JS = `
function() {
  return new Promise(function(resolve) {
    var finished = false;
    var overlay = null;
    var label = null;

    function swallow(e) { e.preventDefault(); e.stopPropagation(); }

    function cleanup() {
      window.removeEventListener('mouseover', onMouseOver, true);
      window.removeEventListener('mousedown', swallow, true);
      window.removeEventListener('click', onClick, true);
      window.removeEventListener('keydown', onKeydown, true);
      if (overlay) overlay.remove();
      if (label) label.remove();
      overlay = null; label = null;
      window.__rpaPickerActive = false;
    }

    function finish(result) {
      if (finished) return;
      finished = true;
      cleanup();
      resolve(result);
    }

    function ensureOverlay() {
      if (overlay) return;
      overlay = document.createElement('div');
      overlay.setAttribute('data-rpa-picker', 'overlay');
      overlay.style.cssText = 'position:fixed;pointer-events:none;z-index:2147483646;border:2px solid #1677ff;background:rgba(22,119,255,0.12);border-radius:2px;display:none;';
      document.body.appendChild(overlay);
      label = document.createElement('div');
      label.setAttribute('data-rpa-picker', 'label');
      label.style.cssText = 'position:fixed;pointer-events:none;z-index:2147483647;background:#1677ff;color:#fff;font:11px/1.4 monospace;padding:2px 6px;border-radius:3px;white-space:nowrap;display:none;';
      document.body.appendChild(label);
    }

    function onMouseOver(e) {
      var el = e.target;
      if (!el || el.nodeType !== 1 || el.hasAttribute('data-rpa-picker')) return;
      ensureOverlay();
      var r = el.getBoundingClientRect();
      overlay.style.display = 'block';
      overlay.style.left = r.left + 'px';
      overlay.style.top = r.top + 'px';
      overlay.style.width = r.width + 'px';
      overlay.style.height = r.height + 'px';
      var tag = el.tagName ? el.tagName.toLowerCase() : '';
      var txt = (el.textContent || '').trim().replace(/\\s+/g, ' ').substring(0, 30);
      label.textContent = tag + (el.id ? '#' + el.id : '') + (txt ? ' "' + txt + '"' : '');
      label.style.display = 'block';
      label.style.left = r.left + 'px';
      label.style.top = Math.max(0, r.top - 18) + 'px';
      swallow(e);
    }

    function onClick(e) {
      swallow(e);
      var el = e.target;
      if (!el || el.nodeType !== 1) { finish(null); return; }
      finish(window.__rpaSmartLocators ? window.__rpaSmartLocators(el) : null);
    }

    function onKeydown(e) {
      if (e.key === 'Escape') { swallow(e); finish(null); }
    }

    window.addEventListener('mouseover', onMouseOver, true);
    window.addEventListener('mousedown', swallow, true);
    window.addEventListener('click', onClick, true);
    window.addEventListener('keydown', onKeydown, true);
    window.__rpaPickerActive = true;
    setTimeout(function() { finish(null); }, 120000);
  });
}
`;

const py = `"""浏览器元素拾取脚本（自动生成，勿手改；改完 smart-locator 后执行 node scripts/gen-picker-scripts.mjs）。

- SMART_LOCATOR_JS: 与 Electron/浏览器插件共用的智能定位器（IIFE，挂载 window.__rpaSmartLocators）
- PICKER_FUNCTION_JS: 悬停高亮 + 点击返回候选 + Esc 取消的拾取器
- PICK_SCRIPT: 注入页面执行的完整脚本
"""

SMART_LOCATOR_JS = ${JSON.stringify(SMART_LOCATOR_JS)}

PICKER_FUNCTION_JS = ${JSON.stringify(PICKER_FUNCTION_JS)}

PICK_SCRIPT = "(function() {\\n" + SMART_LOCATOR_JS + "\\nreturn (" + PICKER_FUNCTION_JS + ")();\\n})()"
`;

fs.writeFileSync(outPath, py, 'utf-8');
console.log(`[gen-picker-scripts] wrote ${outPath} (${py.length} bytes)`);
