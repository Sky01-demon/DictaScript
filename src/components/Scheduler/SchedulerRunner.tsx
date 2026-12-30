/**
 * 定时任务后台运行器：常驻主编辑器窗口，轮询后端调度事件并执行到点的流程。
 *
 * 为什么放主窗口而不是单独窗口：Next 的工作流引擎在渲染进程里（127 个组件的执行逻辑只有这一份），
 * 这里直接复用 WorkflowEngine，日志/结果回写 Python 调度器（schedule-logs 归档、重试、自动停用、通知）。
 * 与旧版一致，定时任务要求 DictaScript 保持运行；同一时刻只跑一个任务（其余排队），避免多个流程同时抢键鼠/弹窗。
 */
import React, { useEffect, useRef } from 'react';
import { WorkflowEngine } from '../../engines/execution-engine';

interface RunEvent {
  runId: string;
  taskId: string;
  attempt: number;
  totalAttempts: number;
  trigger: string;
  title: string;
}

const SchedulerRunner: React.FC = () => {
  const queueRef = useRef<RunEvent[]>([]);
  const busyRef = useRef(false);

  useEffect(() => {
    const api = (window as any).electronAPI?.scheduler;
    if (!api?.onRun || !api?.runSource) return;
    let disposed = false;

    const runOne = async (ev: RunEvent) => {
      if (busyRef.current) {
        queueRef.current.push(ev);
        return;
      }
      busyRef.current = true;
      try {
        const source: any = await api.runSource(ev.runId);
        if (!source) return; // 会话已结束（例如被强制超时收尾），不再重复收尾
        let flow: any;
        try {
          flow = JSON.parse(source.workflowJson);
        } catch (err: any) {
          await api.runLog?.(ev.runId, `[error] 流程文件解析失败: ${err.message}`);
          await api.runFinished?.(ev.runId, false, `流程文件解析失败: ${err.message}`);
          return;
        }
        const engine = new WorkflowEngine();
        engine.load(flow.nodes || [], flow.edges || [], flow.variables || [], flow.elements || []);
        try {
          await engine.run({
            onLog: (level, message) => {
              void api.runLog?.(ev.runId, `[${level}] ${message}`);
            },
          });
          await api.runFinished?.(ev.runId, true, '运行成功');
        } catch (err: any) {
          try { await api.runLog?.(ev.runId, `[error] 运行失败: ${err.message}`); } catch { /* 忽略日志写入失败 */ }
          await api.runFinished?.(ev.runId, false, `运行失败: ${err.message}`);
        }
      } catch (err: any) {
        try { await api.runFinished?.(ev.runId, false, `运行器异常: ${err.message}`); } catch { /* 忽略 */ }
      } finally {
        busyRef.current = false;
        const next = queueRef.current.shift();
        if (next && !disposed) void runOne(next);
      }
    };

    const off = api.onRun((ev: RunEvent) => {
      if (ev?.runId) void runOne(ev);
    });
    return () => {
      disposed = true;
      try { off?.(); } catch { /* 忽略 */ }
    };
  }, []);

  return null;
};

export default SchedulerRunner;
