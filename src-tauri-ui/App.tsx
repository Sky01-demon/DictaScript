import React, { useCallback, useEffect, useState } from 'react';
import { AppInfo, errText, pyInvoke } from './api';
import UiaTab from './tabs/UiaTab';
import WindowsTab from './tabs/WindowsTab';
import RecorderTab from './tabs/RecorderTab';
import AiTab from './tabs/AiTab';
import MigrationTab from './tabs/MigrationTab';

type TabKey = 'uia' | 'windows' | 'recorder' | 'ai' | 'migration';

const TABS: { key: TabKey; label: string; ico: string }[] = [
  { key: 'uia', label: '桌面元素', ico: '🎯' },
  { key: 'windows', label: '窗口', ico: '🪟' },
  { key: 'recorder', label: '录制', ico: '⏺' },
  { key: 'ai', label: 'AI', ico: '✨' },
  { key: 'migration', label: '迁移状态', ico: '🧭' },
];

const BrandMark: React.FC = () => (
  <svg className="brand-mark" viewBox="0 0 512 512" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
    <defs>
      <linearGradient id="brand-g" x1="0" y1="0" x2="1" y2="1">
        <stop offset="0" stopColor="#4d9cff" />
        <stop offset="1" stopColor="#7c5cff" />
      </linearGradient>
    </defs>
    <rect x="20" y="20" width="472" height="472" rx="108" fill="url(#brand-g)" />
    <circle cx="256" cy="256" r="106" fill="none" stroke="#fff" strokeWidth="28" />
    <g stroke="#fff" strokeWidth="26" strokeLinecap="round">
      <line x1="256" y1="80" x2="256" y2="144" />
      <line x1="256" y1="368" x2="256" y2="432" />
      <line x1="80" y1="256" x2="144" y2="256" />
      <line x1="368" y1="256" x2="432" y2="256" />
    </g>
    <circle cx="256" cy="256" r="28" fill="#fff" />
  </svg>
);

const App: React.FC = () => {
  const [info, setInfo] = useState<AppInfo | null>(null);
  const [err, setErr] = useState('');
  const [loading, setLoading] = useState(true);
  const [tab, setTab] = useState<TabKey>('uia');

  const loadInfo = useCallback(async () => {
    setLoading(true);
    setErr('');
    try {
      const i = await pyInvoke<AppInfo>('app.info', {}, { timeoutMs: 15000 });
      setInfo(i);
    } catch (e) {
      setErr(errText(e));
      setInfo(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadInfo();
  }, [loadInfo]);

  return (
    <div className="app-shell">
      <header className="topbar">
        <BrandMark />
        <div className="brand-text">
          <h1>Free-RPA <span>Next</span></h1>
          <div className="sub">Tauri 2 + Python 后端 · 桌面元素 / 窗口 / 录制 / AI 能力工作台</div>
        </div>
        <div className="spacer" />
        {info ? (
          <>
            <span className="tag-muted">{info.runtime}</span>
            <span className="pill ok"><span className="dot" />Python 后端已连接 · {info.python}</span>
            <button className="btn small icon" title="重新读取后端信息" onClick={loadInfo} disabled={loading}>
              {loading ? <span className="spin" /> : '⟳'}
            </button>
          </>
        ) : (
          <>
            <span className={`pill ${err ? 'err' : 'warn'}`}><span className="dot" />{loading ? '正在连接 Python 后端…' : 'Python 后端未连接'}</span>
            <button className="btn small" onClick={loadInfo} disabled={loading}>重试</button>
          </>
        )}
      </header>

      <nav className="tabbar">
        {TABS.map((t) => (
          <button key={t.key} className={`tab-btn ${tab === t.key ? 'active' : ''}`} onClick={() => setTab(t.key)}>
            <span className="ico">{t.ico}</span>
            {t.label}
          </button>
        ))}
        <div className="spacer" style={{ flex: 1 }} />
        <span className="hint" style={{ marginRight: 4 }}>所有操作都在本机执行 · 不上传数据（AI 除外）</span>
      </nav>

      <main className="tab-scroll">
        {!info ? (
          <div className="card" style={{ height: '100%' }}>
            <div className="card-body" style={{ height: '100%', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
              {loading ? (
                <div className="empty"><span className="spin" /><div>正在等待 Python 后端就绪…</div></div>
              ) : (
                <div className="empty">
                  <div className="big">🔌</div>
                  <div style={{ color: 'var(--text-2)', fontSize: 13 }}>Python 后端还没连上</div>
                  <pre className="result-pre err" style={{ maxWidth: 620, marginTop: 8 }}>{err || '未知错误'}</pre>
                  <div className="hint" style={{ maxWidth: 620 }}>
                    请确认：① 通过 Tauri 应用启动（不是浏览器直接打开）；② <span className="mono">src-python/main.py</span> 依赖已装好（<span className="mono">tauri-runtime</span>、<span className="mono">uiautomation</span>、<span className="mono">pynput</span>、<span className="mono">pillow</span>）；③ 看终端里 <span className="mono">[rpa_backend]</span> 的报错。
                  </div>
                  <button className="btn primary" onClick={loadInfo} style={{ marginTop: 8 }}>重试连接</button>
                </div>
              )}
            </div>
          </div>
        ) : (
          <div className="tab-body">
            {tab === 'uia' && <UiaTab />}
            {tab === 'windows' && <WindowsTab />}
            {tab === 'recorder' && <RecorderTab />}
            {tab === 'ai' && <AiTab />}
            {tab === 'migration' && <MigrationTab info={info} />}
          </div>
        )}
      </main>

      <div className="app-foot">
        <span>Free-RPA Next v{info?.version || '0.1.0'} · Tauri 2 + tauri-plugin-py-runtime</span>
        <span>Electron 版 1.7.1 仍保留可用；本应用用于新架构与桌面能力验证</span>
      </div>
    </div>
  );
};

export default App;
