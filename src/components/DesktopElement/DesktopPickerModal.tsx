import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Alert, Button, Input, Modal, Tag, message } from 'antd';
import { AimOutlined, CheckCircleOutlined, LoadingOutlined, ReloadOutlined } from '@ant-design/icons';
import { RpaElement } from '../../types';
import { getNextApi } from '../../utils/runtime';
import { DesktopPickResult, defaultDesktopElementName, desktopElementSummary } from '../../utils/desktop-element';

interface Props {
  open: boolean;
  /** 传入表示「重拾 / 更新已有桌面元素」；不传表示新建 */
  existing?: RpaElement | null;
  onClose: () => void;
  onSave: (payload: { name: string; result: DesktopPickResult; existingId?: string }) => void;
}

const PICK_DELAY_MS = 4000;

/**
 * 桌面元素拾取弹窗（UIA）。
 *
 * 交互：点「开始抓取」→ 本窗口最小化让出屏幕 → 倒计时 4 秒内把鼠标移到目标控件上（只移动，不用点）
 * → 后端用 ControlFromPoint 抓取鼠标下的 UIA 元素 → 恢复本窗口 → 确认命名后保存到元素库。
 * 比「窗口树里一层层点」快得多，也不要求目标窗口是当前前台窗口。
 */
const DesktopPickerModal: React.FC<Props> = ({ open, existing, onClose, onSave }) => {
  const [phase, setPhase] = useState<'idle' | 'picking' | 'captured' | 'error'>('idle');
  const [countdown, setCountdown] = useState(0);
  const [result, setResult] = useState<DesktopPickResult | null>(null);
  const [name, setName] = useState('');
  const [error, setError] = useState('');
  const timerRef = useRef<number | null>(null);
  const runIdRef = useRef(0);
  const minimizedRef = useRef(false);

  const clearTimer = () => {
    if (timerRef.current) {
      window.clearInterval(timerRef.current);
      timerRef.current = null;
    }
  };

  const restoreWindow = useCallback(async () => {
    if (!minimizedRef.current) return;
    minimizedRef.current = false;
    try {
      await (window as any).electronAPI?.restore?.();
    } catch { /* ignore */ }
  }, []);

  const reset = useCallback(() => {
    runIdRef.current += 1;
    clearTimer();
    setPhase('idle');
    setCountdown(0);
    setResult(null);
    setError('');
    setName(existing?.name || '');
    void restoreWindow();
  }, [existing?.name, restoreWindow]);

  useEffect(() => {
    if (open) reset();
    else {
      runIdRef.current += 1;
      clearTimer();
      void restoreWindow();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  useEffect(() => () => { clearTimer(); void restoreWindow(); }, [restoreWindow]);

  const startPick = async () => {
    const runId = ++runIdRef.current;
    clearTimer();
    setError('');
    setResult(null);
    setPhase('picking');
    setCountdown(Math.round(PICK_DELAY_MS / 1000));
    try {
      // 先把本窗口最小化，让目标窗口露出来（用户只需移动鼠标，不用点击）
      minimizedRef.current = true;
      try { await (window as any).electronAPI?.minimize?.(); } catch { /* ignore */ }
      await new Promise(r => setTimeout(r, 250));
      let left = Math.round(PICK_DELAY_MS / 1000);
      timerRef.current = window.setInterval(() => {
        left = Math.max(0, left - 1);
        setCountdown(left);
      }, 1000);
      const api = getNextApi();
      const res: any = await api.uia.pickAtCursor(PICK_DELAY_MS);
      clearTimer();
      await restoreWindow();
      if (runId !== runIdRef.current) return;
      const picked: DesktopPickResult = { descriptor: res.descriptor, info: res.info || {}, window: res.window, cursor: res.cursor };
      setResult(picked);
      setName(existing?.name || defaultDesktopElementName(picked));
      setPhase('captured');
    } catch (err: any) {
      clearTimer();
      await restoreWindow();
      if (runId !== runIdRef.current) return;
      setError(err?.message || String(err));
      setPhase('error');
    }
  };

  const save = () => {
    if (!result) return;
    const finalName = name.trim() || defaultDesktopElementName(result);
    onSave({ name: finalName, result, existingId: existing?.id });
    message.success(existing ? `已更新桌面元素「${finalName}」` : `已保存桌面元素「${finalName}」`);
  };

  const info = result?.info;
  const win = result?.window || result?.descriptor?.window;
  const summary = result ? desktopElementSummary(result.descriptor, result.info) : '';

  return (
    <Modal
      open={open}
      title={existing ? `重拾桌面元素：${existing.name}` : '拾取桌面元素（UIA）'}
      onCancel={() => { reset(); onClose(); }}
      width={560}
      footer={null}
      destroyOnClose
    >
      <div style={{ fontSize: 12.5, lineHeight: 1.8, color: 'var(--text-2)' }}>
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          message="抓取方法"
          description={
            <div style={{ fontSize: 12, lineHeight: 1.75 }}>
              点「开始抓取」后，<b>本窗口会自动最小化</b>；请在倒计时结束前把鼠标<b>移动</b>到目标控件上（不用点击）。
              倒计时结束会抓取鼠标下的 UIA 元素并自动恢复本窗口。
              <br />
              只支持有 UIA 元素树的控件（Win32 / WinForms / WPF / Chromium / WebView2）；自绘或游戏窗口可能抓不到，需要改用坐标点击。
            </div>
          }
        />

        {phase === 'idle' && (
          <div style={{ textAlign: 'center', padding: '18px 0 8px' }}>
            <Button type="primary" size="large" icon={<AimOutlined />} onClick={startPick}>
              {existing ? '重新抓取' : '开始抓取（4 秒倒计时）'}
            </Button>
            <div className="rpa-help" style={{ marginTop: 10 }}>
              抓取时本窗口会暂时最小化，抓完自动恢复
            </div>
          </div>
        )}

        {phase === 'picking' && (
          <div style={{ textAlign: 'center', padding: '16px 0 10px' }}>
            <div style={{ fontSize: 34, fontWeight: 700, fontFamily: 'var(--font-mono)', color: 'var(--accent-text)' }}>
              {countdown > 0 ? countdown : '…'}
            </div>
            <div style={{ marginTop: 6 }}>
              <LoadingOutlined /> 请把鼠标移到目标控件上，保持不动…
            </div>
            <div className="rpa-help" style={{ marginTop: 8 }}>本窗口已最小化；抓取结束后会自动恢复</div>
          </div>
        )}

        {phase === 'error' && (
          <div>
            <Alert
              type="error"
              showIcon
              message="这次没有抓到元素"
              description={
                <div style={{ fontSize: 12, lineHeight: 1.7 }}>
                  {error || '鼠标位置处没有可用的 UIA 元素'}
                  <br />
                  可以：① 确认目标窗口不是自绘/游戏窗口；② 把鼠标移到窗口内的按钮/输入框上再试；③ 如果目标窗口以管理员运行，本应用也需要管理员权限。
                </div>
              }
              style={{ marginBottom: 10 }}
            />
            <Button icon={<ReloadOutlined />} onClick={startPick}>再试一次</Button>
          </div>
        )}

        {phase === 'captured' && result && (
          <div>
            <div className="flex items-center gap-2 mb-2">
              <CheckCircleOutlined style={{ color: 'var(--ok-text)' }} />
              <span style={{ fontWeight: 600, color: 'var(--text-1)' }}>抓到了这个控件</span>
            </div>
            <div
              style={{
                background: 'var(--bg-sunken)', border: '1px solid var(--border)', borderRadius: 8,
                padding: '8px 10px', marginBottom: 10, fontSize: 12,
              }}
            >
              <div className="flex flex-wrap items-center gap-1.5">
                <Tag color="blue" style={{ marginInlineEnd: 0 }}>{info?.controlType || '未知类型'}</Tag>
                {info?.name && <span style={{ color: 'var(--text-1)' }}>{info.name}</span>}
                {info?.automationId && <span className="rpa-mono rpa-help">aid={info.automationId}</span>}
              </div>
              <div className="rpa-mono rpa-help" style={{ marginTop: 5 }}>
                窗口：{win?.title || '(无标题)'} · {win?.processName || '未知进程'}
              </div>
              {info?.patterns && info.patterns.length > 0 && (
                <div style={{ marginTop: 5, display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                  {info.patterns.map(p => (
                    <span key={p} className="rpa-tag" style={{ background: 'color-mix(in srgb, var(--purple) 14%, transparent)', color: 'var(--purple-text)' }}>{p}</span>
                  ))}
                </div>
              )}
              <div className="rpa-help" style={{ marginTop: 5 }}>{summary}</div>
            </div>
            <div className="flex flex-col gap-2">
              <div className="flex items-center gap-2">
                <span style={{ whiteSpace: 'nowrap', width: 64, color: 'var(--text-3)' }}>元素名称</span>
                <Input
                  size="small"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="给这个元素起个名字，如：提交按钮 / 用户名输入框"
                  onPressEnter={save}
                />
              </div>
              <div className="flex gap-2 mt-1">
                <Button type="primary" onClick={save}>{existing ? '更新元素' : '保存到元素库并选中'}</Button>
                <Button icon={<ReloadOutlined />} onClick={startPick}>重新抓取</Button>
                <div className="flex-1" />
                <Button type="text" onClick={() => { reset(); onClose(); }}>取消</Button>
              </div>
            </div>
          </div>
        )}
      </div>
    </Modal>
  );
};

export default DesktopPickerModal;
