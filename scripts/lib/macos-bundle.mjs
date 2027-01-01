/**
 * release 打包辅助：各平台的 Nuitka 参数，以及自包含 DictaScript.app 的组装。
 *
 * 从 tauri-build.mjs 里拆出来，是为了不依赖 Rust / Nuitka / macOS 也能测试：
 * 外部命令全部经由 `run(cmd, args)` 注入（见 scripts/tests/macos-bundle.test.mjs）。
 */
import fs from 'node:fs';
import path from 'node:path';

/** pyproject.toml 里只放跨平台参数；这里补上当前平台专用的部分。 */
export function nuitkaPlatformArgs(platform, sitePackages) {
  if (platform === 'win32') {
    return [
      // MSYS2 的 MinGW gcc（与 Rust GNU 工具链同一套）；让 Nuitka 接受非它自带的那份 gcc。
      '--mingw64',
      '--experimental=force-accept-windows-gcc',
      // comtypes 有运行期动态导入（comtypes.stream 等），静态分析看不到，必须整包收进去。
      '--include-package=comtypes',
      '--include-data-dir=.venv/Lib/site-packages/playwright/driver=playwright/driver',
    ];
  }
  if (platform === 'darwin') {
    const driver = path.join(sitePackages, 'playwright', 'driver');
    return [
      // options-nanny 见到 Foundation 就要求整个产物是 .app；这里编译的是嵌在 Tauri .app 里的
      // 后端进程，.app 由 assembleMacApp 组装。
      '--disable-plugin=options-nanny',
      // PyObjC 框架包按名字懒加载，静态分析看不全。
      ...['objc', 'PyObjCTools', 'CoreFoundation', 'Foundation', 'AppKit', 'Cocoa', 'Quartz',
        'ApplicationServices', 'HIServices', 'CoreText'].map((p) => `--include-package=${p}`),
      // pynput 以源码随附、不参与编译，它用到的 ctypes.util 等标准库模块静态分析看不到。
      '--include-package=ctypes',
      // driver 的 node 与 JS 由 Nuitka 内置的 playwright 配置收集，但它不带许可文本。
      `--include-data-files=${path.join(driver, 'LICENSE')}=playwright/driver/LICENSE`,
      ...['LICENSE', 'NOTICE', 'ThirdPartyNotices.txt'].map(
        (f) => `--include-data-files=${path.join(driver, 'package', f)}=playwright/driver/package/${f}`,
      ),
      '--nofollow-import-to=comtypes',
      '--nofollow-import-to=uiautomation',
    ];
  }
  throw new Error(`Nuitka release 构建只支持 Windows 与 macOS，当前平台：${platform}`);
}

/**
 * 编译成功不代表能启动（例如随附的 pynput 缺标准库模块，只有运行时才会暴露）。
 * 给后端一个空 stdin：正常情况下它发出 hello 帧，读到 EOF 后以 0 退出。不打开任何窗口。
 */
export function assertRuntimeStarts(runtimeExe, { env, spawn }) {
  // robot 模式不启动计划任务线程，避免构建时误触发到点的任务。
  const res = spawn(runtimeExe, [], {
    input: '', encoding: 'utf8', timeout: 60_000, env: { ...env, DICTASCRIPT_RUNTIME_MODE: 'robot' },
  });
  if (res.status !== 0 || !String(res.stdout).includes('"type":"hello"')) {
    const detail = String(res.stderr || res.error || '').trim().slice(-2000);
    throw new Error(`编译后的 Python 运行时无法启动（exit=${res.status}）：\n${detail}`);
  }
}

function escapeXml(value) {
  const map = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&apos;' };
  return String(value).replace(/[&<>"']/g, (ch) => map[ch]);
}

/** 由 tauri.conf.json 生成 Info.plist。辅助功能与屏幕录制没有用途说明键，只能在系统设置里授权。 */
export function renderInfoPlist({ productName, version, identifier }) {
  const strings = {
    CFBundleDevelopmentRegion: 'zh_CN',
    CFBundleDisplayName: productName,
    CFBundleExecutable: productName,
    CFBundleIconFile: 'icon.icns',
    CFBundleIdentifier: identifier,
    CFBundleInfoDictionaryVersion: '6.0',
    CFBundleName: productName,
    CFBundlePackageType: 'APPL',
    CFBundleShortVersionString: version,
    CFBundleVersion: version,
    LSMinimumSystemVersion: '12.0',
    NSPrincipalClass: 'NSApplication',
    NSAppleEventsUsageDescription: 'DictaScript 需要自动化权限，以便控制流程中指定的其他应用。',
  };
  for (const [key, value] of Object.entries(strings)) {
    if (!value) throw new Error(`tauri.conf.json 缺少生成 Info.plist 所需的字段（${key}）`);
  }
  return [
    '<?xml version="1.0" encoding="UTF-8"?>',
    '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">',
    '<plist version="1.0">',
    '<dict>',
    ...Object.entries(strings).map(([k, v]) => `  <key>${k}</key>\n  <string>${escapeXml(v)}</string>`),
    '  <key>NSHighResolutionCapable</key>\n  <true/>',
    '</dict>',
    '</plist>',
    '',
  ].join('\n');
}

// iconset 文件名 → 像素。源图是 public/icon.png（1024px，与 Windows 的 icon.ico 同一图案；
// src-tauri/icons 下的 PNG 是另一套旧图案，且 128x128@2x.png 实际只有 128px）。
const ICONSET = [16, 32, 128, 256, 512].flatMap((pt) => [
  [`icon_${pt}x${pt}.png`, pt],
  [`icon_${pt}x${pt}@2x.png`, pt * 2],
]);

// 与 Windows 安装包（tauri.installer.conf.json）随附的许可文件一致。
const LEGAL = ['LICENSE', 'NOTICE', 'THIRD-PARTY-NOTICES.md', 'licenses'];

function need(target, what) {
  if (!fs.existsSync(target)) throw new Error(`缺少${what}：${target}`);
}

/**
 * 组装、ad-hoc 签名并校验 `<outDir>/<productName>.app`，返回其路径。
 * 全程在 staging 目录里进行，校验通过后才替换旧的 .app，失败不会留下半成品。
 */
export function assembleMacApp({ repo, builtExe, runtimeDir, outDir, run }) {
  const conf = JSON.parse(fs.readFileSync(path.join(repo, 'src-tauri', 'tauri.conf.json'), 'utf8'));
  const infoPlist = renderInfoPlist(conf);
  need(builtExe, '主程序');
  need(path.join(runtimeDir, 'runtime'), ' Python 运行时');

  const staging = path.join(outDir, '.macos-staging');
  const app = path.join(staging, `${conf.productName}.app`);
  const macos = path.join(app, 'Contents', 'MacOS');
  const resources = path.join(app, 'Contents', 'Resources');
  const iconset = path.join(staging, 'icon.iconset');
  fs.rmSync(staging, { recursive: true, force: true });
  for (const dir of [macos, resources, iconset]) fs.mkdirSync(dir, { recursive: true });

  const exe = path.join(macos, conf.productName);
  fs.copyFileSync(builtExe, exe);
  fs.chmodSync(exe, 0o755);
  fs.writeFileSync(path.join(app, 'Contents', 'Info.plist'), infoPlist);

  // 插件在 resource_dir（Contents/Resources）下找 runtime/runtime。
  // verbatimSymlinks：默认行为会把相对链接改写成指向构建机的绝对路径。
  fs.cpSync(runtimeDir, path.join(resources, 'runtime'), { recursive: true, verbatimSymlinks: true });
  for (const name of LEGAL) {
    need(path.join(repo, name), '许可文件');
    fs.cpSync(path.join(repo, name), path.join(resources, name), { recursive: true });
  }

  const iconSource = path.join(repo, 'public', 'icon.png');
  need(iconSource, '图标');
  for (const [name, px] of ICONSET) {
    run('/usr/bin/sips', ['-z', String(px), String(px), iconSource, '--out', path.join(iconset, name)]);
  }
  run('/usr/bin/iconutil', ['-c', 'icns', iconset, '-o', path.join(resources, 'icon.icns')]);

  // iCloud 同步的桌面/文稿目录会附加 FinderInfo 等扩展属性，codesign 遇到会拒绝签名。
  run('/usr/bin/xattr', ['-cr', app]);
  run('/usr/bin/codesign', ['--force', '--sign', '-', app]);
  run('/usr/bin/codesign', ['--verify', '--deep', '--strict', app]);

  const dest = path.join(outDir, `${conf.productName}.app`);
  fs.rmSync(dest, { recursive: true, force: true });
  fs.renameSync(app, dest);
  fs.rmSync(staging, { recursive: true, force: true });
  return dest;
}
