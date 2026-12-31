/**
 * Electron 文件复制/移动数据保护回归（独立临时目录合成，不启动 Electron）。
 * 运行：见 scripts/run-fs-ops-check.mjs。
 */
import assert from 'node:assert/strict';
import * as fs from 'node:fs';
import * as os from 'node:os';
import * as path from 'node:path';
import * as fsOps from '../electron/fs-safe-ops';

const { copyFsPath, moveFsPath } = fsOps;
type TransferResult = { success: boolean; path?: string; error?: string };

function writeFile(file: string, text: string): void {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, text, 'utf8');
}

function readFile(file: string): string {
  return fs.readFileSync(file, 'utf8');
}

function linkDir(link: string, target: string): void {
  if (process.platform === 'win32') fs.symlinkSync(target, link, 'junction');
  else fs.symlinkSync(target, link, 'dir');
}

function expectRejected(res: TransferResult, keyword?: string): void {
  assert.equal(res.success, false, `应拒绝但返回成功: ${JSON.stringify(res)}`);
  const err = String(res.error || '');
  assert.ok(err, `应返回中文错误: ${JSON.stringify(res)}`);
  if (keyword) assert.ok(err.includes(keyword), `错误应包含「${keyword}」: ${res.error}`);
}

export async function runFsOpsRegression(): Promise<{ passed: number; failed: number }> {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'dicta-fs-safety-'));
  let passed = 0;
  let failed = 0;

  const fresh = (name: string): string => {
    const dir = path.join(root, name);
    fs.mkdirSync(dir, { recursive: true });
    return dir;
  };

  const check = async (name: string, fn: () => Promise<void>): Promise<void> => {
    try {
      await fn();
      passed++;
      console.log(`  ✓ ${name}`);
    } catch (err: any) {
      failed++;
      console.error(`  ✗ ${name} -> ${err?.message || err}`);
    }
  };

  try {
    await check('移动同一文件被拒绝且源文件不变', async () => {
      const f = path.join(fresh('same-file-move'), 'a.txt');
      writeFile(f, 'KEEP');
      const res = await moveFsPath(f, f, true);
      expectRejected(res, '相同');
      assert.equal(readFile(f), 'KEEP');
    });

    await check('复制同一文件被拒绝且源文件不变', async () => {
      const f = path.join(fresh('same-file-copy'), 'a.txt');
      writeFile(f, 'KEEP');
      const res = await copyFsPath(f, f, true);
      expectRejected(res, '相同');
      assert.equal(readFile(f), 'KEEP');
    });

    await check('移动同一目录被拒绝且目录内容不变', async () => {
      const dir = path.join(fresh('same-dir-move'), 'dir');
      writeFile(path.join(dir, 'keep.txt'), 'KEEP');
      const res = await moveFsPath(dir, dir, true);
      expectRejected(res, '相同');
      assert.equal(readFile(path.join(dir, 'keep.txt')), 'KEEP');
    });

    await check('复制同一目录被拒绝且目录内容不变', async () => {
      const dir = path.join(fresh('same-dir-copy'), 'dir');
      writeFile(path.join(dir, 'keep.txt'), 'KEEP');
      const res = await copyFsPath(dir, dir, true);
      expectRejected(res, '相同');
      assert.equal(readFile(path.join(dir, 'keep.txt')), 'KEEP');
    });

    await check('等价路径（sub/../sub/./a.txt）被拒绝且源不变', async () => {
      const dir = fresh('equivalent');
      const src = path.join(dir, 'sub', 'a.txt');
      writeFile(src, 'KEEP');
      // 不能用 path.join 拼这个别名：它会提前把 sub/.. 化简掉，测不到真实字符串别名。
      const alias = `${dir}${path.sep}sub${path.sep}..${path.sep}sub${path.sep}.${path.sep}a.txt`;
      for (const res of [await moveFsPath(src, alias, true), await copyFsPath(src, alias, true)]) {
        expectRejected(res, '相同');
        assert.equal(readFile(src), 'KEEP');
      }
    });

    if (process.platform === 'win32') {
      await check('Windows 大小写别名被拒绝且源不变', async () => {
        const dir = fresh('case-alias');
        const src = path.join(dir, 'Case.txt');
        writeFile(src, 'KEEP');
        const alias = path.join(dir, 'case.TXT');
        for (const res of [await moveFsPath(src, alias, true), await copyFsPath(src, alias, true)]) {
          expectRejected(res, '相同');
          assert.equal(readFile(src), 'KEEP');
        }
      });
    }

    await check('移动文件到其父目录被拒绝且源不变', async () => {
      const dir = fresh('move-file-parent');
      const src = path.join(dir, 'sub', 'a.txt');
      writeFile(src, 'KEEP');
      const res = await moveFsPath(src, dir, true);
      expectRejected(res);
      assert.equal(readFile(src), 'KEEP');
    });

    await check('移动目录到其父目录被拒绝且源不变', async () => {
      const dir = fresh('move-dir-parent');
      const src = path.join(dir, 'sub');
      writeFile(path.join(src, 'a.txt'), 'KEEP');
      const res = await moveFsPath(src, dir, true);
      expectRejected(res, '包含源');
      assert.equal(readFile(path.join(src, 'a.txt')), 'KEEP');
    });

    await check('复制目录到其父目录被拒绝且源不变', async () => {
      const dir = fresh('copy-dir-parent');
      const src = path.join(dir, 'sub');
      writeFile(path.join(src, 'a.txt'), 'KEEP');
      const res = await copyFsPath(src, dir, true);
      expectRejected(res, '包含源');
      assert.equal(readFile(path.join(src, 'a.txt')), 'KEEP');
    });

    await check('复制文件到其父目录被拒绝且源不变', async () => {
      const dir = fresh('copy-file-parent');
      const src = path.join(dir, 'sub', 'a.txt');
      writeFile(src, 'KEEP');
      const res = await copyFsPath(src, dir, true);
      expectRejected(res);
      assert.equal(readFile(src), 'KEEP');
    });

    await check('复制目录到自身内部被拒绝且不创建嵌套目标', async () => {
      const dir = fresh('copy-dir-self');
      const src = path.join(dir, 'sub');
      writeFile(path.join(src, 'a.txt'), 'KEEP');
      const target = path.join(src, 'inner');
      const res = await copyFsPath(src, target, true);
      expectRejected(res, '内部');
      assert.equal(readFile(path.join(src, 'a.txt')), 'KEEP');
      assert.equal(fs.existsSync(target), false, '嵌套目标不应被创建');
    });

    await check('移动目录到自身内部被拒绝且不创建嵌套目标', async () => {
      const dir = fresh('move-dir-self');
      const src = path.join(dir, 'sub');
      writeFile(path.join(src, 'a.txt'), 'KEEP');
      const target = path.join(src, 'inner');
      const res = await moveFsPath(src, target, true);
      expectRejected(res, '内部');
      assert.equal(readFile(path.join(src, 'a.txt')), 'KEEP');
      assert.equal(fs.existsSync(target), false, '嵌套目标不应被创建');
    });

    await check('同名前缀兄弟目录不被误拦（data → database）', async () => {
      const dir = fresh('prefix-sibling');
      const src = path.join(dir, 'data');
      writeFile(path.join(src, 'a.txt'), 'KEEP');
      const dst = path.join(dir, 'database');
      const res = await copyFsPath(src, dst, true);
      assert.equal(res.success, true, JSON.stringify(res));
      assert.equal(readFile(path.join(dst, 'a.txt')), 'KEEP');
      assert.equal(readFile(path.join(src, 'a.txt')), 'KEEP');

      const src2 = path.join(dir, 'data2');
      writeFile(path.join(src2, 'b.txt'), 'MOVE');
      const dst2 = path.join(dir, 'database2');
      const res2 = await moveFsPath(src2, dst2, true);
      assert.equal(res2.success, true, JSON.stringify(res2));
      assert.equal(readFile(path.join(dst2, 'b.txt')), 'MOVE');
      assert.equal(fs.existsSync(src2), false);
    });

    await check('overwrite=false 仍返回目标已存在且两边不变', async () => {
      const dir = fresh('no-overwrite');
      const src = path.join(dir, 'src.txt');
      const dst = path.join(dir, 'dst.txt');
      writeFile(src, 'SRC');
      writeFile(dst, 'OLD');
      expectRejected(await moveFsPath(src, dst, false), '目标已存在');
      assert.equal(readFile(src), 'SRC');
      assert.equal(readFile(dst), 'OLD');
      expectRejected(await copyFsPath(src, dst, false), '目标已存在');
      assert.equal(readFile(src), 'SRC');
      assert.equal(readFile(dst), 'OLD');
    });

    await check('正常覆盖异路径目标仍生效', async () => {
      const dir = fresh('normal-overwrite');
      const src = path.join(dir, 'src.txt');
      const dst = path.join(dir, 'dst.txt');
      writeFile(src, 'NEW');
      writeFile(dst, 'OLD');
      const res = await moveFsPath(src, dst, true);
      assert.equal(res.success, true, JSON.stringify(res));
      assert.equal(fs.existsSync(src), false);
      assert.equal(readFile(dst), 'NEW');

      const sdir = path.join(dir, 'srcdir');
      writeFile(path.join(sdir, 'new.txt'), 'NEWDIR');
      const ddir = path.join(dir, 'dstdir');
      writeFile(path.join(ddir, 'new.txt'), 'OLDDIR');
      writeFile(path.join(ddir, 'extra.txt'), 'EXTRA');
      const res2 = await copyFsPath(sdir, ddir, true);
      assert.equal(res2.success, true, JSON.stringify(res2));
      assert.equal(readFile(path.join(ddir, 'new.txt')), 'NEWDIR');
      assert.equal(readFile(path.join(sdir, 'new.txt')), 'NEWDIR');
      // Node fs.cp 的既有覆盖语义是合并目录并覆盖同名文件，不删除目标里的其他文件；本次不改这个语义。
      assert.equal(readFile(path.join(ddir, 'extra.txt')), 'EXTRA');
    });

    await check('正常异路径复制和移动仍可用', async () => {
      const dir = fresh('normal-transfer');
      const src = path.join(dir, 'a.txt');
      writeFile(src, 'A');
      const copyDst = path.join(dir, 'b.txt');
      const r1 = await copyFsPath(src, copyDst, true);
      assert.equal(r1.success, true, JSON.stringify(r1));
      assert.equal(readFile(src), 'A');
      assert.equal(readFile(copyDst), 'A');
      const moveDst = path.join(dir, 'c.txt');
      const r2 = await moveFsPath(src, moveDst, true);
      assert.equal(r2.success, true, JSON.stringify(r2));
      assert.equal(fs.existsSync(src), false);
      assert.equal(readFile(moveDst), 'A');
    });

    await check('真实硬链接别名被拒绝且两处内容不变', async () => {
      const dir = fresh('hardlink');
      const src = path.join(dir, 'orig.txt');
      const link = path.join(dir, 'alias.txt');
      writeFile(src, 'KEEP');
      try { fs.linkSync(src, link); } catch (err: any) { throw new Error(`创建硬链接失败: ${err?.message || err}`); }
      for (const res of [await moveFsPath(src, link, true), await copyFsPath(src, link, true)]) {
        expectRejected(res, '相同');
        assert.equal(readFile(src), 'KEEP');
        assert.equal(readFile(link), 'KEEP');
      }
    });

    await check('同一父目录改名与正常目录移动覆盖仍可用', async () => {
      const dir = fresh('same-parent');
      const oldFile = path.join(dir, 'old.txt');
      const newFile = path.join(dir, 'new.txt');
      writeFile(oldFile, 'RENAME');
      const r1 = await moveFsPath(oldFile, newFile, true);
      assert.equal(r1.success, true, JSON.stringify(r1));
      assert.equal(fs.existsSync(oldFile), false);
      assert.equal(readFile(newFile), 'RENAME');

      const srcDir = path.join(dir, 'dir_a');
      writeFile(path.join(srcDir, 'a.txt'), 'NEWDIR');
      const dstDir = path.join(dir, 'dir_b');
      writeFile(path.join(dstDir, 'old.txt'), 'OLDDIR');
      const r2 = await moveFsPath(srcDir, dstDir, true);
      assert.equal(r2.success, true, JSON.stringify(r2));
      assert.equal(fs.existsSync(srcDir), false);
      assert.equal(readFile(path.join(dstDir, 'a.txt')), 'NEWDIR');
      assert.equal(fs.existsSync(path.join(dstDir, 'old.txt')), false);
    });

    await check('目标目录内的目录联接作为源时被拒绝且源/目标不变', async () => {
      const target = path.join(fresh('junction-in-target'), 'target');
      const outside = path.join(root, 'outside-target');
      writeFile(path.join(target, 'marker.txt'), 'TARGET');
      writeFile(path.join(outside, 'keep.txt'), 'OUTSIDE');
      const junction = path.join(target, 'junction');
      linkDir(junction, outside);
      for (const res of [await moveFsPath(junction, target, true), await copyFsPath(junction, target, true)]) {
        expectRejected(res, '包含源');
        assert.equal(fs.lstatSync(junction).isSymbolicLink() || fs.existsSync(junction), true, '目录联接条目被删除');
        assert.equal(readFile(path.join(outside, 'keep.txt')), 'OUTSIDE');
        assert.equal(readFile(path.join(target, 'marker.txt')), 'TARGET');
      }
    });

    await check('源目录经内部目录联接指向目标路径时被拒绝且不创建目标', async () => {
      const source = path.join(fresh('junction-in-source'), 'source');
      const outside = path.join(root, 'outside-source');
      writeFile(path.join(source, 'a.txt'), 'SRC');
      fs.mkdirSync(outside, { recursive: true });
      const junction = path.join(source, 'junction');
      linkDir(junction, outside);
      const target = path.join(junction, 'nested');
      for (const res of [await copyFsPath(source, target, true), await moveFsPath(source, target, true)]) {
        expectRejected(res, '内部');
        assert.equal(fs.existsSync(target), false, '不应通过联接创建嵌套目标');
        assert.equal(readFile(path.join(source, 'a.txt')), 'SRC');
        assert.deepEqual(fs.readdirSync(outside), []);
      }
    });

    if (process.platform === 'win32') {
      await check('失效目录联接目标在覆盖前被拒绝且源不变', async () => {
        const dir = fresh('broken-junction');
        const target = path.join(dir, 'target');
        const outside = path.join(dir, 'gone');
        fs.mkdirSync(target, { recursive: true });
        fs.mkdirSync(outside, { recursive: true });
        const broken = path.join(target, 'broken');
        linkDir(broken, outside);
        fs.rmSync(outside, { recursive: true, force: true });
        const src = path.join(dir, 'src.txt');
        writeFile(src, 'KEEP');
        const res = await moveFsPath(src, broken, true);
        expectRejected(res);
        assert.equal(readFile(src), 'KEEP');
        assert.equal(fs.lstatSync(broken).isSymbolicLink(), true, '失效连接目标不应被覆盖或删除');
      });
    }

    await check('空源/空目标被拒绝且不会解析成当前目录', async () => {
      const dir = fresh('empty-path');
      const src = path.join(dir, 'src.txt');
      writeFile(src, 'KEEP');
      expectRejected(await moveFsPath('', src, true), '源不存在');
      expectRejected(await copyFsPath('', src, true), '源不存在');
      expectRejected(await moveFsPath(src, '', true), '为空');
      expectRejected(await copyFsPath(src, '', true), '为空');
      assert.equal(readFile(src), 'KEEP');
    });

    await check('路径关系校验：同名前缀兄弟与不同盘符不误判', async () => {
      const validate = (fsOps as any).validateFsTransfer as ((s: string, t: string) => string | null) | undefined;
      assert.equal(typeof validate, 'function', '缺少 validateFsTransfer');
      const dir = fresh('validate');
      const src = path.join(dir, 'data');
      fs.mkdirSync(src, { recursive: true });
      assert.equal(validate!(src, path.join(dir, 'database')), null);
      assert.equal(validate!(src, path.join(dir, 'data2')), null);
      if (process.platform === 'win32') {
        if (fs.existsSync('D:\\')) {
          assert.equal(validate!(String.raw`C:\dicta-fs-check\data`, String.raw`D:\dicta-fs-check\data`), null);
        }
        assert.equal(validate!(String.raw`C:\dicta-fs-check\data`, String.raw`C:\dicta-fs-check\database`), null);
        assert.equal(validate!(String.raw`C:\dicta-fs-check\a`, String.raw`C:\dicta-fs-check\b`), null);
      }
    });
  } finally {
    try { fs.rmSync(root, { recursive: true, force: true }); } catch { /* 清理失败不影响测试结论 */ }
  }

  return { passed, failed };
}
