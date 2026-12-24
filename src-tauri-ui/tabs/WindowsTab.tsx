import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { WindowInfo, errText, pyInvoke, shortBounds } from '../api';

interface ActionResult {
  label: string;
  data?: any;
  error?: string;
}

const WindowsTab: React.FC = () => {
  const [windows, setWindows] = useState<WindowInfo[]>([]);
  const [active, setActive] = useState<WindowInfo | null>(null);
  const [loading, setLoading] = useState(false);
  const [search, setSearch] = useState('');
  const [selected, setSelected] = useState<WindowInfo | null>(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<ActionResult | null>(null);
  const [move, setMove] = useState({ x: '0', y: '0', w: '900', h: '640' });

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      const r = await pyInvoke<{ windows: WindowInfo[]; active: WindowInfo | null }>('window.list', {
        visibleOnly: true,
        titleOnly: false,
        minWidth: 60,
        minHeight: 30,
      });
      setWindows(r.windows || []);
      setActive(r.active || null);
      setSelected((prev) => {
        const list = r.windows || [];
        if (prev && list.some((w) => w.hwnd === prev.hwnd)) return list.find((w) => w.hwnd === prev.hwnd) || prev;
        return list.find((w) => w.active && w.title) || list.find((w) => w.title) || list[0] || null;
      });
    } catch (e) {
      setResult({ label: '刷新窗口', error: errText(e) });
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    refresh();
  }, [refresh]);

  useEffect(() => {
    if (selected) {
      setMove({
        x: String(selected.bounds.x),
        y: String(selected.bounds.y),
        w: String(selected.bounds.width),
        h: String(selected.bounds.height),
      });
    }
  }, [selected?.hwnd]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return windows;
    return windows.filter(
      (w) => (w.title || '').toLowerCase().includes(q) || (w.processName || '').toLowerCase().includes(q),
    );
  }, [windows, search]);

  const act = async (label: string, fn: () => Promise<any>) => {
    setBusy(true);
    setResult(null);
    try {
      const data = await fn();
      setResult({ label, data });
      await refresh();
      return data;
    } catch (e) {
      setResult({ label, error: errText(e) });
    } finally {
      setBusy(false);
    }
  };

  const needSel = (fn: (w: WindowInfo) => Promise<any> | void) => {
    if (!selected) {
      setResult({ label: '操作', error: '先在左侧选择一个窗口' });
      return;
    }
    return fn(selected);
  };

  const applyMove = () =>
    needSel((w) => {
      const x = Number(move.x);
      const y = Number(move.y);
      const width = Number(move.w);
      const height = Number(move.h);
      if (![x, y, width, height].every(Number.isFinite) || width <= 0 || height <= 0) {
        setResult({ label: '调整窗口', error: '请填写有效的 X / Y / 宽 / 高' });
        return;
      }
      return act('调整窗口大小/位置', () =>
        pyInvoke('window.moveResize', { hwnd: w.hwnd, x: Math.round(x), y: Math.round(y), width: Math.round(width), height: Math.round(height) }),
      );
    });

  return (
    <div className="win-grid fade-in">
      <div className="card grow">
        <div className="card-head">
          <h2>窗口列表</h2>
          <span className="chip">{windows.length}</span>
          <div className="spacer" />
          <button className="btn small icon" onClick={refresh} disabled={loading} title="刷新">
            {loading ? <span className="spin" /> : '⟳'}
          </button>
        </div>
        <div className="win-search">
          <input
            className="input"
            style={{ width: '100%' }}
            placeholder="搜索标题 / 进程…"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </div>
        <div className="win-list">
          {filtered.length === 0 ? (
            <div className="empty">
              <div className="big">🪟</div>
              <div>{loading ? '正在读取…' : '没有匹配的窗口'}</div>
            </div>
          ) : (
            filtered.map((w) => (
              <div
                key={w.hwnd}
                className={`win-item ${selected?.hwnd === w.hwnd ? 'active' : ''}`}
                onClick={() => setSelected(w)}
              >
                <div className="row1">
                  <span className="title">{w.title || `(无标题 · ${w.className || 'window'})`}</span>
                  {w.active && <span className="chip green">前台</span>}
                  {w.minimized && <span className="chip orange">最小化</span>}
                </div>
                <div className="proc">{w.processName || '未知进程'} · {shortBounds(w.bounds)}</div>
              </div>
            ))
          )}
        </div>
      </div>

      <div className="uia-main">
        <div className="card">
          <div className="card-head">
            <h2>窗口详情与操作</h2>
            <div className="spacer" />
            {active && <span className="chip blue">当前前台：{active.title || active.processName}</span>}
          </div>
          <div className="card-body">
            {!selected ? (
              <div className="empty"><div className="big">👉</div><div>先在左侧选择一个窗口</div></div>
            ) : (
              <>
                <div className="detail-grid">
                  <div className="k">标题</div>
                  <div className="v">{selected.title || '(无标题)'}</div>
                  <div className="k">进程</div>
                  <div className="v">{selected.processName || '未知'} · PID {selected.pid}</div>
                  <div className="k">类名</div>
                  <div className="v">{selected.className || '-'}</div>
                  <div className="k">句柄</div>
                  <div className="v">{selected.hwnd}</div>
                  <div className="k">位置 / 大小</div>
                  <div className="v">{shortBounds(selected.bounds)}</div>
                  <div className="k">状态</div>
                  <div className="v">
                    {selected.active ? '前台 ' : ''}
                    {selected.minimized ? '最小化 ' : ''}
                    {selected.maximized ? '最大化 ' : ''}
                    {selected.visible ? '可见' : '隐藏'}
                  </div>
                </div>
                <div className="divider" />
                <div className="btn-row">
                  <button className="btn primary" disabled={busy} onClick={() => needSel((w) => act('激活窗口', () => pyInvoke('window.activate', { hwnd: w.hwnd })))}>激活到前台</button>
                  <button className="btn" disabled={busy} onClick={() => needSel((w) => act('最小化', () => pyInvoke('window.minimize', { hwnd: w.hwnd })))}>最小化</button>
                  <button className="btn" disabled={busy} onClick={() => needSel((w) => act('最大化', () => pyInvoke('window.maximize', { hwnd: w.hwnd })))}>最大化</button>
                  <button className="btn" disabled={busy} onClick={() => needSel((w) => act('恢复', () => pyInvoke('window.restore', { hwnd: w.hwnd })))}>恢复</button>
                  <button className="btn danger" disabled={busy} onClick={() => needSel((w) => act('关闭窗口', () => pyInvoke('window.close', { hwnd: w.hwnd, waitMs: 600 })))}>关闭窗口</button>
                </div>
                <div className="divider" />
                <div className="hint" style={{ marginBottom: 8 }}>移动 / 调整大小（屏幕物理像素）</div>
                <div className="move-row">
                  <div className="field"><label>X</label><input className="input mono" value={move.x} onChange={(e) => setMove({ ...move, x: e.target.value })} /></div>
                  <div className="field"><label>Y</label><input className="input mono" value={move.y} onChange={(e) => setMove({ ...move, y: e.target.value })} /></div>
                  <div className="field"><label>宽</label><input className="input mono" value={move.w} onChange={(e) => setMove({ ...move, w: e.target.value })} /></div>
                  <div className="field"><label>高</label><input className="input mono" value={move.h} onChange={(e) => setMove({ ...move, h: e.target.value })} /></div>
                  <button className="btn primary" disabled={busy} onClick={applyMove}>应用</button>
                </div>
              </>
            )}
          </div>
        </div>

        <div className="card grow">
          <div className="card-head">
            <h2>操作结果</h2>
            {busy && <span className="spin" />}
            {!busy && result && (result.error ? <span className="chip red">失败</span> : <span className="chip green">成功</span>)}
          </div>
          <div className="card-body" style={{ flex: 1, minHeight: 0 }}>
            {!result ? (
              <div className="hint">窗口操作结果会显示在这里。窗口操作是「元素级自动化」的补充：先用「桌面元素」页定位控件，再用窗口页做激活/布局。</div>
            ) : result.error ? (
              <pre className="result-pre err">{result.error}</pre>
            ) : (
              <>
                <div className="hint" style={{ marginBottom: 6 }}>{result.label}</div>
                <pre className="result-pre">{JSON.stringify(result.data, null, 2)}</pre>
              </>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};

export default WindowsTab;
