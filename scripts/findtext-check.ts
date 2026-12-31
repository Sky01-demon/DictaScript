/**
 * image.findText 检查：确认它优先走后端 OCR（带 items 坐标），
 * 并把像素坐标按截图缩放比换算成屏幕逻辑坐标。
 * 运行：node scripts/run-findtext-check.mjs
 */
import { executeActivity, ExecutionContext } from '../src/engines/executors/activity-router';
import '../src/engines/executors/image-executor';

let passed = 0;
let failed = 0;
function check(name: string, cond: boolean, detail = '') {
  if (cond) { passed++; console.log(`  ✓ ${name}`); }
  else { failed++; console.error(`  ✗ ${name} ${detail}`); }
}

const BASE: ExecutionContext = {
  nodeId: 'n1',
  activityType: 'image.findText',
  config: {},
  variables: {},
  setVariable: () => {},
  getVariable: () => undefined,
  log: () => {},
  abortSignal: new AbortController().signal,
} as any;

function installBackend(opts: { items: any[]; width: number; height: number; logicalWidth: number; logicalHeight: number }) {
  (globalThis as any).window = {
    electronAPI: {
      screenshot: async () => ({
        success: true, dataUrl: 'data:image/png;base64,AAAA',
        width: opts.width, height: opts.height,
        logicalWidth: opts.logicalWidth, logicalHeight: opts.logicalHeight,
      }),
    },
    rpaNext: {
      image: {
        ocr: async () => ({ ok: true, text: opts.items.map(i => i.text).join('\n'), confidence: 0, engine: 'macos-vision', items: opts.items }),
      },
    },
  };
}

async function main() {
const ITEMS = [
  { text: '微信', x: 400, y: 200, width: 60, height: 20 },
  { text: '发送', x: 800, y: 600, width: 40, height: 20 },
];

// 1) 2x Retina：像素 3840x2160，逻辑 1920x1080 → 坐标应减半
installBackend({ items: ITEMS, width: 3840, height: 2160, logicalWidth: 1920, logicalHeight: 1080 });
let out = await executeActivity({ ...BASE, activityType: 'image.findText', config: { text: '微信' } } as any);
check('2x 屏：找到「微信」', out?.found === true, JSON.stringify(out));
check('2x 屏：坐标是逻辑坐标 (200,100)', out?.x === 200 && out?.y === 100, JSON.stringify(out));

out = await executeActivity({ ...BASE, activityType: 'image.findText', config: { text: '发送' } } as any);
check('2x 屏：找到「发送」(400,300)', out?.x === 400 && out?.y === 300, JSON.stringify(out));

// 2) 1x 屏：像素与逻辑一致 → 坐标不变
installBackend({ items: ITEMS, width: 1920, height: 1080, logicalWidth: 1920, logicalHeight: 1080 });
out = await executeActivity({ ...BASE, activityType: 'image.findText', config: { text: '发送' } } as any);
check('1x 屏：坐标不缩放 (800,600)', out?.x === 800 && out?.y === 600, JSON.stringify(out));

// 3) 找不到目标 → found:false
installBackend({ items: ITEMS, width: 3840, height: 2160, logicalWidth: 1920, logicalHeight: 1080 });
out = await executeActivity({ ...BASE, activityType: 'image.findText', config: { text: '不存在的文字' } } as any);
check('未找到时 found=false', out?.found === false, JSON.stringify(out));

// 4) 部分包含也能命中（中文分词：OCR 只认出其中几个字）
installBackend({ items: [{ text: '小狗 AI', x: 300, y: 1200, width: 80, height: 20 }], width: 3840, height: 2160, logicalWidth: 1920, logicalHeight: 1080 });
out = await executeActivity({ ...BASE, activityType: 'image.findText', config: { text: '小狗' } } as any);
check('部分匹配命中「小狗 AI」(150,600)', out?.found === true && out?.x === 150 && out?.y === 600, JSON.stringify(out));

// 5) 后端 OCR 不可用 → 走 tesseract 分支（未安装则 found:false，但不抛错）
(globalThis as any).window = { electronAPI: { screenshot: async () => ({ success: true, dataUrl: 'data:image/png;base64,AAAA' }) } };
out = await executeActivity({ ...BASE, activityType: 'image.findText', config: { text: '微信' } } as any);
check('无后端 OCR 时安全返回 found=false', out?.found === false, JSON.stringify(out));

// 6) 后端 OCR 成功但不返回 items（Windows ddddocr）或 items 为空 → 必须执行 Tesseract 回退
const originalFunction = globalThis.Function;
let tessCalls: { image: any; language: string }[] = [];
(globalThis as any).Function = function (...args: string[]) {
  if (args.length === 2 && args[0] === 'specifier' && args[1] === 'return import(specifier)') {
    return async (specifier: string) => {
      if (specifier !== 'tesseract.js') throw new Error('unexpected import: ' + specifier);
      return {
        recognize: async (image: any, language: string) => {
          tessCalls.push({ image, language });
          return { data: { words: [{ text: '微信', bbox: { x0: 100, y0: 200, x1: 180, y1: 240 } }] } };
        },
      };
    };
  }
  return new (originalFunction as any)(...args);
};
try {
  const fallbackCases: { name: string; res: any }[] = [
    { name: '后端 ok 但没有 items（ddddocr）', res: { ok: true, text: '微信', confidence: 0.9, engine: 'ddddocr' } },
    { name: '后端 ok 但 items 为空', res: { ok: true, text: '微信', confidence: 0.9, engine: 'macos-vision', items: [] } },
  ];
  for (const c of fallbackCases) {
    installBackend({ items: [], width: 1920, height: 1080, logicalWidth: 1920, logicalHeight: 1080 });
    (globalThis as any).window.rpaNext.image.ocr = async () => c.res;
    tessCalls = [];
    out = await executeActivity({ ...BASE, activityType: 'image.findText', config: { text: '微信' } } as any);
    check(
      c.name + ' → Tesseract 回退找到 (140,220)',
      tessCalls.length === 1 && tessCalls[0].image === 'data:image/png;base64,AAAA' && tessCalls[0].language === 'chi_sim+eng'
        && out?.found === true && out?.x === 140 && out?.y === 220,
      JSON.stringify({ out, tessCalls }),
    );
  }

  // 非空 items 中没有目标文字 → 保持原行为：found=false，不再调用 Tesseract
  installBackend({ items: ITEMS, width: 3840, height: 2160, logicalWidth: 1920, logicalHeight: 1080 });
  tessCalls = [];
  out = await executeActivity({ ...BASE, activityType: 'image.findText', config: { text: '不存在的文字' } } as any);
  check('非空 items 未命中时 found=false 且不调用 Tesseract', out?.found === false && tessCalls.length === 0, JSON.stringify({ out, tessCalls }));
} finally {
  (globalThis as any).Function = originalFunction;
}

console.log(`\n${passed} passed, ${failed} failed`);
  if (failed > 0) throw new Error(`${failed} 项失败`);

}

main().catch((e) => { console.error(e); process.exit(1); });
