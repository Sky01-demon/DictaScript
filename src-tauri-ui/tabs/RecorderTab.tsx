import React, { useCallback, useEffect, useRef, useState } from 'react';
import { RecordedStep, RecorderStatus, RecorderStopResult, errText, fmtTime, pyInvoke } from '../api';

const KIND_STYLE: Record<string, { ico: string; color: string; label: string }> = {
  click: { ico: '🖱', color: '#4d9cff', label: '点击' },
  text: { ico: '⌨️', color: '#3ddc97', label: '输入文本' },
  hotkey: { ico: '⚡', color: '#b9a6ff', label: '快捷键' },
  key: { ico: '⏎', color: '#ffb454', label: '按键' },
  scroll: { ico: '📜', color: '#3fc9d6', label: '滚动' },
};

function stepTitle(s: RecordedStep): string {
  switch (s.kind) {
    case 'click':
      return `点击 ${s.button === 'right' ? '右键' : s.button === 'middle' ? '中键' : '左键'} (${s.x}, ${s.y})`;
    case 'text':
      return `输入文本 ${JSON.stringify(s.text || '')}`;
    case 'hotkey':
      return `快捷键 ${s.keys || ''}`;
    case 'key':
      return `按键 ${s.key || ''}${s.mods && s.mods.length ? `（${s.mods.join('+')}）` : ''}`;
    case 'scroll':
      return `滚动 ${s.direction === 'up' ? '向上' : s.direction === 'left' ? '向左' : s.direction === 'right' ? '向右' : '向下'} ×${s.amount || 1} (${s.x}, ${s.y})`;
    default:
      return s.kind;
  }
}

const RecorderTab: React.FC = () => {
  const [status, setStatus] = useState<RecorderStatus | null>(null);
  const [outcome, setOutcome] = useState<RecorderStopResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [showRaw, setShowRaw] = useState(false);
  const timerRef = useRef<number | null>(null);

  const poll = useCallback(async () => {
    try {
      const s = await pyInvoke<RecorderStatus>('recorder.status');
      setStatus(s);
      return s;
    } catch (e) {
      setError(errText(e));
      return null;
    }
  }, []);

  useEffect(() => {
    poll();
    return () => {
      if (timerRef.current) window.clearInterval(timerRef.current);
    };
  }, [poll]);

  // 录制中定时刷新计数/时长
  useEffect(() => {
    if (status?.recording) {
      if (!timerRef.current) {
        timerRef.current = window.setInterval(() => {
          poll();
        }, 500);
      }
    } else if (timerRef.current) {
      window.clearInterval(timerRef.current);
      timerRef.current = null;
    }
    return () => {
      if (timerRef.current) {
        window.clearInterval(timerRef.current);
        timerRef.current = null;
      }
    };
  }, [status?.recording, poll]);

  const start = async () => {
    setBusy(true);
    setError('');
    setOutcome(null);
    try {
      await pyInvoke('recorder.start', { includeMouse: true, includeKeyboard: true, includeScroll: true });
      await poll();
    } catch (e) {
      setError(errText(e));
    } finally {
      setBusy(false);
    }
  };

  const stop = async () => {
    setBusy(true);
    setError('');
    try {
      const r = await pyInvoke<RecorderStopResult>('recorder.stop');
      setOutcome(r);
      setStatus({
        recording: false,
        eventCount: r.eventCount,
        stepCount: r.stepCount,
        elapsedMs: r.elapsedMs,
        truncated: r.truncated,
        modifiers: [],
      });
    } catch (e) {
      setError(errText(e));
    } finally {
      setBusy(false);
    }
  };

  const clear = async () => {
    setOutcome(null);
    setError('');
    try {
      await pyInvoke('recorder.clear');
      await poll();
    } catch (e) {
      setError(errText(e));
    }
  };

  const recording = !!status?.recording;
  const steps = outcome?.steps || [];
  const events = outcome?.events || [];

  return (
    <div className="rec-grid fade-in">
      <div className="uia-side">
        <div className="card">
          <div className="card-head">
            <h2>桌面操作录制</h2>
            <div className="spacer" />
            <span className={`pill ${recording ? 'err' : 'ok'}`}>
              <span className="dot" />
              {recording ? '录制中' : '空闲'}
            </span>
          </div>
          <div className="rec-hero">
            <div className="rec-state">
              <span className={`rec-dot ${recording ? 'on' : ''}`} />
              <div>
                <div className="rec-big">{fmtTime(status?.elapsedMs || 0)}</div>
                <div className="hint">{recording ? '正在记录全局鼠标键盘事件…' : '点「开始录制」后，操作任意窗口'}</div>
              </div>
            </div>
            <div className="rec-stats">
              <div className="stat"><div className="n">{status?.eventCount ?? 0}</div><div className="l">原始事件</div></div>
              <div className="stat"><div className="n">{status?.stepCount ?? 0}</div><div className="l">归并步骤</div></div>
            </div>
            <div className="btn-row">
              {!recording ? (
                <button className="btn primary" onClick={start} disabled={busy} style={{ flex: 1 }}>
                  {busy ? <span className="spin" /> : '●'} 开始录制
                </button>
              ) : (
                <button className="btn danger" onClick={stop} disabled={busy} style={{ flex: 1 }}>
                  {busy ? <span className="spin" /> : '■'} 停止并查看结果
                </button>
              )}
              <button className="btn" onClick={clear} disabled={busy || recording}>清空</button>
            </div>
            {status?.truncated && <div className="hint" style={{ color: 'var(--warn)' }}>事件数达到上限（5000），后续事件已忽略。</div>}
            {error && <pre className="result-pre err">{error}</pre>}
          </div>
        </div>
        <div className="card">
          <div className="card-body">
            <div className="hint" style={{ lineHeight: 1.8 }}>
              <b style={{ color: 'var(--text-2)' }}>录制说明</b><br />
              · 记录全局鼠标点击、滚轮、键盘输入（含快捷键），并附带当时的前台窗口；<br />
              · 连续输入会归并成一条「输入文本」，适合直接用于表单填写；<br />
              · 录制的是坐标点击；下一步会加入「拾取元素后录制元素操作」与「步骤→流程节点」的转换；<br />
              · 录制只发生在本机内存，停止后展示；不会上传。
            </div>
          </div>
        </div>
      </div>

      <div className="uia-main">
        <div className="card grow">
          <div className="card-head">
            <h2>录制步骤</h2>
            {outcome && <span className="chip">{steps.length} 步</span>}
            {outcome?.truncated && <span className="chip orange">已截断</span>}
            <div className="spacer" />
            {outcome && (
              <button className="btn small" onClick={() => setShowRaw((v) => !v)}>
                {showRaw ? '隐藏原始事件' : `查看原始事件 (${events.length})`}
              </button>
            )}
          </div>
          <div className="step-list">
            {!outcome ? (
              <div className="empty">
                <div className="big">⏺</div>
                <div>{recording ? '录制中…做完操作后点「停止并查看结果」' : '还没有录制结果'}</div>
                <div className="hint">点左侧「开始录制」，在任意窗口点几下、输入文字、按个快捷键，再回来停止。</div>
              </div>
            ) : steps.length === 0 ? (
              <div className="empty"><div className="big">🫙</div><div>这次没有录到任何操作</div></div>
            ) : (
              steps.map((s, i) => {
                const st = KIND_STYLE[s.kind] || { ico: '•', color: '#7386a0', label: s.kind };
                return (
                  <div className="step-item" key={i}>
                    <span className="step-kind" style={{ background: `${st.color}20`, color: st.color }}>{st.ico}</span>
                    <div className="step-main">
                      <div className="step-title">{stepTitle(s)}</div>
                      <div className="step-sub">
                        {st.label}
                        {s.window?.title ? ` · 窗口: ${s.window.title}` : ''}
                        {s.window?.processName ? ` (${s.window.processName})` : ''}
                      </div>
                    </div>
                    <span className="step-ts">+{(s.ts / 1000).toFixed(1)}s</span>
                  </div>
                );
              })
            )}
            {outcome && showRaw && (
              <>
                <div className="divider" />
                <div className="hint" style={{ marginBottom: 6 }}>原始事件（前 200 条）</div>
                <pre className="result-pre events-pre">{JSON.stringify(events.slice(0, 200), null, 2)}</pre>
              </>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};

export default RecorderTab;
