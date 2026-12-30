/** 鼠标可能仍被按住：必须让整条调用链停下，不能进入用户配置的重试/异常分支。 */
export class MouseReleaseError extends Error {}

/** 主平台使用物理像素；多屏坐标可以为负数，不是语音模型的 0..1000 坐标。 */
export function isDragPoint(value: unknown): value is [number, number] {
  return Array.isArray(value) && value.length === 2 && Number.isFinite(value[0]) && Number.isFinite(value[1]);
}

// 历史流程的独立数字字段可能是十进制文本；不把空串、null、布尔或数组强转成坐标。
function readNumber(value: unknown): number | undefined {
  if (typeof value === 'string' && /^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?$/i.test(value.trim())) {
    value = Number(value);
  }
  return typeof value === 'number' && Number.isFinite(value) ? value : undefined;
}

/** 执行器和可直接调用的 Tauri 桥共用检查；已解析的路径不再转型、截断或补点。 */
export function prepareDesktopDrag(cfg: Record<string, unknown> | null | undefined) {
  const x = readNumber(cfg?.x);
  const y = readNumber(cfg?.y);
  const x2 = readNumber(cfg?.x2);
  const y2 = readNumber(cfg?.y2);
  const to = x2 !== undefined && y2 !== undefined ? [x2, y2] : [];
  const fail = (error: string) => ({ success: false as const, error, to });
  if (x === undefined || y === undefined) return fail('起点 x、y 必须是有限的像素坐标');
  if (x2 === undefined || y2 === undefined) return fail('终点 x2、y2 必须是有限的像素坐标');

  let points = cfg?.points;
  if (typeof points === 'string') {
    try {
      points = points.trim() ? JSON.parse(points) : undefined;
    } catch {
      return fail('拖拽路径 points 不是合法 JSON，请填写 [[x,y],…] 或留空以直线拖动');
    }
  }
  if (points !== undefined) {
    if (!Array.isArray(points) || !points.length) return fail('拖拽路径 points 必须是非空的 [[x,y],…] 数组');
    if (points.length > 400) return fail('拖拽路径 points 最多允许 400 个点');
    for (let i = 0; i < points.length; i++) {
      if (!isDragPoint(points[i])) return fail(`拖拽路径 points[${i}] 必须是两个有限数字组成的 [x,y]`);
    }
  }

  const button = cfg?.button ?? 'left';
  if (button !== 'left' && button !== 'right' && button !== 'middle') return fail('拖拽按键必须是 left、right 或 middle');
  const duration = readNumber(cfg?.duration ?? 500);
  const hold = readNumber(cfg?.holdMs ?? cfg?.hold_ms ?? 80);
  if (duration === undefined || hold === undefined) return fail('拖动耗时和按下后停顿必须是有限的毫秒数');
  const options = {
    x, y, x2, y2, button,
    durationMs: Math.max(50, Math.min(15000, Math.round(duration))),
    holdMs: Math.max(0, Math.min(1000, Math.round(hold))),
    ...(points !== undefined ? { points } : {}),
  };
  return { success: true as const, options, to };
}
