/**
 * 文件复制/移动的后端实现（Electron 主进程 fs:copy / fs:move 共用）。
 *
 * 单独抽出来，便于在不启动 Electron 的回归脚本里直接覆盖同一套真实执行路径。
 * 任何 mkdir、删除或写入之前先校验源/目标关系：同时比较规范化绝对路径与真实路径，
 * 避免同路径、目录嵌套，以及经目录联接/符号链接隐藏的包含关系在覆盖时先删掉源。
 */
import * as fs from 'fs';
import * as path from 'path';

export interface FsTransferResult {
  success: boolean;
  path?: string;
  error?: string;
}

const IS_WINDOWS = process.platform === 'win32';

interface FileIdentity {
  dev: bigint;
  ino: bigint;
}

interface PathInfo {
  abs: string;
  display: string;
  real: string;
  exists: boolean;
  isDir: boolean;
  identity: FileIdentity | null;
  error: string | null;
}

function errorText(err: any): string {
  return String(err?.message || err || '未知错误');
}

function compareKey(value: string): string {
  const abs = path.resolve(String(value || ''));
  return IS_WINDOWS ? abs.toLowerCase() : abs;
}

function nativeRealPath(p: string): string {
  const fn: any = fs.realpathSync as any;
  return typeof fn.native === 'function' ? fn.native(p) : fs.realpathSync(p);
}

/** 目标还不存在时：从最近的已存在父目录解析真实路径，再接回剩余名称。 */
function resolveRealForMissing(absRaw: string): string {
  const tail: string[] = [];
  let cur = absRaw;
  for (;;) {
    let statErr: any = null;
    try {
      fs.statSync(cur, { bigint: true });
    } catch (err: any) {
      statErr = err;
    }
    if (statErr) {
      if (statErr.code === 'ENOENT' || statErr.code === 'ENOTDIR') {
        let lst: any = null;
        try {
          lst = fs.lstatSync(cur, { bigint: true });
        } catch (lerr: any) {
          if (lerr.code !== 'ENOENT' && lerr.code !== 'ENOTDIR') throw lerr;
        }
        if (lst) throw new Error(`路径包含无法解析的链接: ${cur}`);
        const parent = path.dirname(cur);
        if (parent === cur) throw new Error(`找不到可用的父目录: ${cur}`);
        tail.unshift(path.basename(cur));
        cur = parent;
        continue;
      }
      throw statErr;
    }
    const realCur = nativeRealPath(cur);
    return tail.length ? path.join(realCur, ...tail) : realCur;
  }
}

/** 每个路径只 stat/realpath 一次；任何无法安全判断的异常都保留为 error，不静默放行。 */
function inspectPath(value: string): PathInfo {
  const raw = String(value || '');
  const absRaw = path.resolve(raw);
  const abs = compareKey(absRaw);
  const base: PathInfo = { abs, display: absRaw, real: '', exists: false, isDir: false, identity: null, error: null };
  try {
    let st: any;
    try {
      st = fs.statSync(absRaw, { bigint: true });
    } catch (err: any) {
      if (err && (err.code === 'ENOENT' || err.code === 'ENOTDIR')) {
        let lst: any = null;
        try {
          lst = fs.lstatSync(absRaw, { bigint: true });
        } catch (lerr: any) {
          if (lerr.code !== 'ENOENT' && lerr.code !== 'ENOTDIR') throw lerr;
        }
        if (lst) return { ...base, error: `路径包含无法解析的链接: ${absRaw}` };
        const real = resolveRealForMissing(absRaw);
        return { ...base, real: compareKey(real), exists: false };
      }
      throw err;
    }
    const realRaw = nativeRealPath(absRaw);
    // Windows/部分文件系统的 ino=0 只是占位，不能当可靠文件标识。
    const identity = st.ino !== 0n ? { dev: st.dev as bigint, ino: st.ino as bigint } : null;
    return {
      abs,
      display: absRaw,
      real: compareKey(realRaw),
      exists: true,
      isDir: st.isDirectory(),
      identity,
      error: null,
    };
  } catch (err: any) {
    return { ...base, error: errorText(err) };
  }
}

function isStrictAncestor(parent: string, child: string): boolean {
  if (!parent || !child) return false;
  const rel = path.relative(parent, child);
  if (!rel || rel === '..' || rel.startsWith('..' + path.sep) || path.isAbsolute(rel)) return false;
  return true;
}

function samePathInfo(a: PathInfo, b: PathInfo): boolean {
  if (a.identity && b.identity && a.identity.dev === b.identity.dev && a.identity.ino === b.identity.ino) return true;
  if (a.abs === b.abs) return true;
  return !!a.real && !!b.real && a.real === b.real;
}

function validatePathInfos(srcInfo: PathInfo, tgtInfo: PathInfo): string | null {
  if (srcInfo.error || tgtInfo.error) {
    return `无法安全校验路径关系，已取消操作：${srcInfo.error || tgtInfo.error}`;
  }
  const src = srcInfo.display;
  const tgt = tgtInfo.display;
  if (samePathInfo(srcInfo, tgtInfo)) return `源路径与目标路径相同，已取消操作：${src}`;

  // 同时检查规范化绝对路径（保留目录项/联接所在位置）和真实路径（解析链接指向）。
  if (tgtInfo.isDir && (isStrictAncestor(tgtInfo.abs, srcInfo.abs) || isStrictAncestor(tgtInfo.real, srcInfo.real))) {
    return `目标目录包含源路径，覆盖会删除源内容，已取消操作：${tgt}`;
  }
  if (srcInfo.isDir && (isStrictAncestor(srcInfo.abs, tgtInfo.abs) || isStrictAncestor(srcInfo.real, tgtInfo.real))) {
    return `目标路径位于源目录内部，已取消操作：${tgt}`;
  }
  return null;
}

/** 复制/移动前的关系校验（供回归测试直接检查关系判断）。 */
export function validateFsTransfer(source: string, target: string): string | null {
  const src = String(source || '');
  const tgt = String(target || '');
  if (!src || !tgt) return null;
  return validatePathInfos(inspectPath(src), inspectPath(tgt));
}

export async function copyFsPath(source: string, target: string, overwrite = true): Promise<FsTransferResult> {
  try {
    if (!String(source ?? '')) return { success: false, error: `源不存在: ${source}` };
    if (!String(target ?? '')) return { success: false, error: '目标路径为空，已取消操作' };
    const srcInfo = inspectPath(source);
    if (srcInfo.error) return { success: false, error: `无法安全校验源路径，已取消操作：${srcInfo.error}` };
    if (!srcInfo.exists) return { success: false, error: `源不存在: ${source}` };
    const tgtInfo = inspectPath(target);
    if (tgtInfo.error) return { success: false, error: `无法安全校验目标路径，已取消操作：${tgtInfo.error}` };
    if (tgtInfo.exists && !overwrite) return { success: false, error: `目标已存在: ${target}` };
    const invalid = validatePathInfos(srcInfo, tgtInfo);
    if (invalid) return { success: false, error: invalid };

    await fs.promises.mkdir(path.dirname(target), { recursive: true });
    if (srcInfo.isDir) await fs.promises.cp(source, target, { recursive: true, force: !!overwrite });
    else await fs.promises.copyFile(source, target);
    return { success: true, path: target };
  } catch (err: any) {
    return { success: false, error: err.message };
  }
}

export async function moveFsPath(source: string, target: string, overwrite = true): Promise<FsTransferResult> {
  try {
    if (!String(source ?? '')) return { success: false, error: `源不存在: ${source}` };
    if (!String(target ?? '')) return { success: false, error: '目标路径为空，已取消操作' };
    const srcInfo = inspectPath(source);
    if (srcInfo.error) return { success: false, error: `无法安全校验源路径，已取消操作：${srcInfo.error}` };
    if (!srcInfo.exists) return { success: false, error: `源不存在: ${source}` };
    const tgtInfo = inspectPath(target);
    if (tgtInfo.error) return { success: false, error: `无法安全校验目标路径，已取消操作：${tgtInfo.error}` };
    if (tgtInfo.exists && !overwrite) return { success: false, error: `目标已存在: ${target}` };
    const invalid = validatePathInfos(srcInfo, tgtInfo);
    if (invalid) return { success: false, error: invalid };

    if (tgtInfo.exists) {
      // 同盘下 Node 的 rename 不能直接覆盖目录，先删掉旧目标（影刀同款语义：覆盖）
      await fs.promises.rm(target, { recursive: true, force: true });
    }
    await fs.promises.mkdir(path.dirname(target), { recursive: true });
    try {
      await fs.promises.rename(source, target);
    } catch {
      // 跨盘 rename 会失败：退化成复制 + 删除
      if (srcInfo.isDir) await fs.promises.cp(source, target, { recursive: true, force: true });
      else await fs.promises.copyFile(source, target);
      await fs.promises.rm(source, { recursive: true, force: true });
    }
    return { success: true, path: target };
  } catch (err: any) {
    return { success: false, error: err.message };
  }
}
