/**
 * 执行引擎 / 执行器共用的数值参数解析。
 * 关键点：显式 0 是有效值，不能因为 `0 || 默认值` 被当成「没填」。
 */

export const DEFAULT_FOR_COUNT = 10;
export const DEFAULT_WAIT_MS = 1000;

/** For 循环次数：缺失 / 空串 / 非数字才回退 10；0 就是 0 次，负数按 0 次，其他数字向下取整。 */
export function parseForCount(raw: unknown): number {
  if (raw === undefined || raw === null || String(raw).trim() === '') return DEFAULT_FOR_COUNT;
  const n = Number(raw);
  if (!Number.isFinite(n)) return DEFAULT_FOR_COUNT;
  return Math.max(0, Math.floor(n));
}

/** 等待毫秒：显式 0 就是 0ms；缺失 / 空串 / 非数字才回退 1000ms；负数按 0ms。 */
export function parseWaitMs(raw: unknown): number {
  if (raw === undefined || raw === null || String(raw).trim() === '') return DEFAULT_WAIT_MS;
  const n = Number(raw);
  if (!Number.isFinite(n)) return DEFAULT_WAIT_MS;
  return Math.max(0, n);
}
