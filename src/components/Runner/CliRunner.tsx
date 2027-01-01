/**
 * CLI 无界面运行器：仅在隐藏窗口的 `run` / `validate` 模式下渲染，不显示任何界面。
 * 流程执行与校验逻辑在 `src/cli/runner.ts`（Node 测试壳复用同一份）。
 */
import React, { useEffect, useRef } from 'react';
import { runCliFlow, validateCliFlow } from '../../cli/runner';
import { runCliAction } from '../../cli/actions';

const CliRunner: React.FC = () => {
  const startedRef = useRef(false);
  useEffect(() => {
    if (startedRef.current) return;
    startedRef.current = true;
    const api = (window as any).rpaNext?.cli;
    void (async () => {
      let info: any = null;
      try {
        info = await api?.info?.();
      } catch { /* 由 runner 统一报错 */ }
      try {
        if (info?.action === 'validate') await validateCliFlow(api || {});
        else if (info && info.action && info.action !== 'run') await runCliAction(api || {}, info);
        else await runCliFlow(api || {});
      } catch (err: any) {
        try {
          await api?.finished?.(false, String(err?.message || err));
        } catch { /* 输出管道异常时无法再报告 */ }
      }
    })();
  }, []);
  return null;
};

export default CliRunner;
