import React, { useEffect, useMemo, useRef, useState } from 'react';
import { AiConfig, ChatMessage, errText, pyInvoke } from '../api';
import { allActivities } from '../../src/activities';

const SYSTEM_DEFAULT = '你是 Free-RPA 的自动化助手。回答简洁、可执行；涉及流程时优先给出步骤与对应组件。';

const AiTab: React.FC = () => {
  const [config, setConfig] = useState<AiConfig | null>(null);
  const [baseUrl, setBaseUrl] = useState('https://api.deepseek.com/v1');
  const [model, setModel] = useState('deepseek-chat');
  const [apiKey, setApiKey] = useState('');
  const [temperature, setTemperature] = useState('0.2');
  const [timeoutSec, setTimeoutSec] = useState('60');
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [testRes, setTestRes] = useState<any>(null);
  const [cfgMsg, setCfgMsg] = useState('');

  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [prompt, setPrompt] = useState('');
  const [system, setSystem] = useState(SYSTEM_DEFAULT);
  const [sending, setSending] = useState(false);
  const [chatErr, setChatErr] = useState('');
  const chatBoxRef = useRef<HTMLDivElement>(null);

  const [instruction, setInstruction] = useState('');
  const [genBusy, setGenBusy] = useState(false);
  const [genRes, setGenRes] = useState<any>(null);
  const [genErr, setGenErr] = useState('');

  const loadConfig = async () => {
    try {
      const c = await pyInvoke<AiConfig>('ai.getConfig');
      setConfig(c);
      setBaseUrl(c.baseUrl || '');
      setModel(c.model || '');
      setTemperature(String(c.temperature ?? 0.2));
      setTimeoutSec(String(c.timeoutSec ?? 60));
    } catch (e) {
      setCfgMsg(errText(e));
    }
  };

  useEffect(() => {
    loadConfig();
  }, []);

  useEffect(() => {
    const el = chatBoxRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [messages.length, sending]);

  const saveConfig = async () => {
    setSaving(true);
    setCfgMsg('');
    try {
      const patch: Record<string, any> = {
        baseUrl: baseUrl.trim(),
        model: model.trim(),
        temperature: Number(temperature),
        timeoutSec: Number(timeoutSec),
      };
      if (apiKey.trim()) patch.apiKey = apiKey.trim();
      const c = await pyInvoke<AiConfig>('ai.setConfig', { config: patch });
      setConfig(c);
      setApiKey('');
      setCfgMsg('已保存');
      window.setTimeout(() => setCfgMsg(''), 2500);
    } catch (e) {
      setCfgMsg(errText(e));
    } finally {
      setSaving(false);
    }
  };

  const clearKey = async () => {
    setSaving(true);
    try {
      const c = await pyInvoke<AiConfig>('ai.setConfig', { config: { apiKey: '' } });
      setConfig(c);
      setCfgMsg('已清除 API Key');
    } catch (e) {
      setCfgMsg(errText(e));
    } finally {
      setSaving(false);
    }
  };

  const testConnection = async () => {
    setTesting(true);
    setTestRes(null);
    try {
      const r = await pyInvoke('ai.testConnection');
      setTestRes(r);
    } catch (e) {
      setTestRes({ ok: false, error: errText(e) });
    } finally {
      setTesting(false);
    }
  };

  const sendChat = async () => {
    const text = prompt.trim();
    if (!text || sending) return;
    setChatErr('');
    const history = messages.filter((m) => m.role !== 'system');
    const nextMessages = [...messages, { role: 'user' as const, content: text }];
    setMessages(nextMessages);
    setPrompt('');
    setSending(true);
    try {
      const r = await pyInvoke<{ content: string; model: string; usage?: any }>('ai.chat', {
        prompt: text,
        system,
        history,
      });
      setMessages([...nextMessages, { role: 'assistant', content: r.content || '(空回复)' }]);
    } catch (e) {
      setChatErr(errText(e));
      setMessages(nextMessages);
    } finally {
      setSending(false);
    }
  };

  const activityCatalog = useMemo(
    () =>
      allActivities.map((a) => ({
        type: a.type,
        label: a.label,
        category: a.category,
        description: a.description,
        properties: a.properties.map((p) => ({
          name: p.name,
          label: p.label,
          type: p.type,
          required: !!p.required,
          options: p.options ? p.options.map((o) => ({ label: o.label, value: o.value })) : undefined,
        })),
        outputs: a.outputs.map((o) => ({ name: o.name, label: o.label, type: o.type })),
      })),
    [],
  );

  const generate = async () => {
    const text = instruction.trim();
    if (!text || genBusy) return;
    setGenErr('');
    setGenRes(null);
    setGenBusy(true);
    try {
      const r = await pyInvoke<any>('ai.generateWorkflow', { instruction: text, activities: activityCatalog });
      setGenRes(r);
    } catch (e) {
      setGenErr(errText(e));
    } finally {
      setGenBusy(false);
    }
  };

  const copyFlow = async () => {
    if (!genRes?.flow) return;
    try {
      await navigator.clipboard.writeText(JSON.stringify(genRes.flow, null, 2));
      setGenErr('');
    } catch {
      /* ignore */
    }
  };

  const downloadFlow = () => {
    if (!genRes?.flow) return;
    try {
      const blob = new Blob([JSON.stringify(genRes.flow, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `${genRes.flow.name || 'ai-flow'}.rpa.json`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (e) {
      setGenErr(errText(e));
    }
  };

  return (
    <div className="ai-grid fade-in">
      {/* 左：配置 + 生成流程 */}
      <div className="ai-left">
        <div className="card">
          <div className="card-head">
            <h2>模型配置</h2>
            <div className="spacer" />
            {config?.hasKey ? <span className="chip green">已配置 Key</span> : <span className="chip orange">未配置 Key</span>}
          </div>
          <div className="card-body">
            <div className="form-grid">
              <div className="field" style={{ gridColumn: '1 / -1' }}>
                <label>接口地址（OpenAI 兼容，Base URL）</label>
                <input className="input mono" value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} placeholder="https://api.deepseek.com/v1" />
              </div>
              <div className="field">
                <label>模型</label>
                <input className="input mono" value={model} onChange={(e) => setModel(e.target.value)} placeholder="deepseek-chat" />
              </div>
              <div className="field">
                <label>API Key{config?.hasKey ? `（当前 ${config.apiKeyMasked}）` : ''}</label>
                <input className="input mono" type="password" value={apiKey} onChange={(e) => setApiKey(e.target.value)} placeholder="留空表示不修改" />
              </div>
              <div className="field">
                <label>温度</label>
                <input className="input mono" value={temperature} onChange={(e) => setTemperature(e.target.value)} />
              </div>
              <div className="field">
                <label>超时（秒）</label>
                <input className="input mono" value={timeoutSec} onChange={(e) => setTimeoutSec(e.target.value)} />
              </div>
            </div>
            <div className="btn-row" style={{ marginTop: 10 }}>
              <button className="btn primary" onClick={saveConfig} disabled={saving}>
                {saving ? <span className="spin" /> : null} 保存配置
              </button>
              <button className="btn" onClick={testConnection} disabled={testing}>
                {testing ? <span className="spin" /> : null} 测试连接
              </button>
              {config?.hasKey && <button className="btn" onClick={clearKey} disabled={saving}>清除 Key</button>}
              {cfgMsg && <span className="hint" style={{ color: cfgMsg === '已保存' ? 'var(--ok)' : 'var(--warn)' }}>{cfgMsg}</span>}
            </div>
            <div className="hint" style={{ marginTop: 8 }}>
              也支持环境变量 <span className="mono">RPA_AI_API_KEY</span> / <span className="mono">OPENAI_API_KEY</span>；配置保存在 <span className="mono">{config?.configPath || '%APPDATA%/free-rpa/ai-config.json'}</span>。
            </div>
            {testRes && (
              <pre className={`result-pre ${testRes.ok ? '' : 'err'}`} style={{ marginTop: 8 }}>
                {JSON.stringify(testRes, null, 2)}
              </pre>
            )}
          </div>
        </div>

        <div className="card">
          <div className="card-head">
            <h2>AI 生成流程</h2>
            <span className="chip mono">{allActivities.length} 个组件可用</span>
          </div>
          <div className="card-body">
            <div className="field">
              <label>用自然语言描述想要的流程</label>
              <textarea
                className="textarea"
                rows={3}
                placeholder="例如：读取 D:\报表\订单.xlsx，按金额大于 1000 筛选，导出到新 Excel，并发邮件通知我"
                value={instruction}
                onChange={(e) => setInstruction(e.target.value)}
              />
            </div>
            <div className="btn-row" style={{ marginTop: 8 }}>
              <button className="btn primary" onClick={generate} disabled={genBusy}>
                {genBusy ? <span className="spin" /> : '✨'} 生成流程 JSON
              </button>
              {genRes && (
                <>
                  <button className="btn small" onClick={copyFlow}>复制 JSON</button>
                  <button className="btn small" onClick={downloadFlow}>下载 .rpa.json</button>
                </>
              )}
            </div>
            {genErr && <pre className="result-pre err" style={{ marginTop: 8 }}>{genErr}</pre>}
            {genRes?.flow && (
              <div style={{ marginTop: 8 }}>
                <div className="hint" style={{ marginBottom: 5 }}>
                  {genRes.flow.name} · {genRes.flow.nodes?.length || 0} 个节点 · 模型 {genRes.model || '-'} · {genRes.elapsedMs || 0}ms
                </div>
                <pre className="result-pre" style={{ maxHeight: 240 }}>{JSON.stringify(genRes.flow, null, 2)}</pre>
              </div>
            )}
          </div>
        </div>
      </div>

      {/* 右：对话 */}
      <div className="ai-right">
        <div className="card grow">
          <div className="card-head">
            <h2>AI 对话</h2>
            <div className="spacer" />
            <button className="btn small" onClick={() => { setMessages([]); setChatErr(''); }} disabled={sending || messages.length === 0}>清空对话</button>
          </div>
          <div className="chat-box" ref={chatBoxRef}>
            {messages.length === 0 && (
              <div className="empty" style={{ height: '100%' }}>
                <div className="big">✨</div>
                <div>向 AI 提问：如何设计流程、某个组件怎么用、报错怎么排查</div>
                <div className="hint">先在左侧配置 API Key 并点「测试连接」</div>
              </div>
            )}
            {messages.map((m, i) => (
              <div key={i} className={`msg ${m.role}`}>
                <div className="role">{m.role === 'user' ? '你' : 'AI'}</div>
                {m.content}
              </div>
            ))}
            {sending && (
              <div className="msg assistant">
                <div className="role">AI</div>
                <span className="spin" /> 正在思考…
              </div>
            )}
          </div>
          {chatErr && <div style={{ padding: '0 12px 6px' }}><pre className="result-pre err">{chatErr}</pre></div>}
          <div className="composer">
            <div className="field">
              <label>系统提示词</label>
              <input className="input" value={system} onChange={(e) => setSystem(e.target.value)} />
            </div>
            <div className="composer-row">
              <textarea
                className="textarea"
                placeholder="输入问题…（Ctrl+Enter 发送）"
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
                onKeyDown={(e) => {
                  if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
                    e.preventDefault();
                    sendChat();
                  }
                }}
              />
              <button className="btn primary" onClick={sendChat} disabled={sending || !prompt.trim()}>
                {sending ? <span className="spin" /> : '发送'}
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};

export default AiTab;
