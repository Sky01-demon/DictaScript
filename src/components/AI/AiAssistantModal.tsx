import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Alert, AutoComplete, Button, Checkbox, Input, Modal, Tabs, Tag, message } from 'antd';
import {
  RobotOutlined, SendOutlined, SettingOutlined, ThunderboltOutlined, CopyOutlined, ClearOutlined, ReloadOutlined, AudioOutlined,
} from '@ant-design/icons';
import { allActivities, isNextAvailableActivity } from '../../activities';
import { getNextApi } from '../../utils/runtime';
import { normalizeAiFlow } from '../../utils/ai-flow';
import { useWorkflowStore } from '../../store/workflow-store';
import { useUIStore } from '../../store/ui-store';

interface Props {
  open: boolean;
  onClose: () => void;
}

interface ChatMsg {
  role: 'user' | 'assistant';
  content: string;
}

const CHAT_SYSTEM_DEFAULT = '你是 DictaScript 的自动化助手。回答简洁、可执行；只能使用随消息提供的真实组件清单里的 activityType 与参数名，不要编造组件或字段。涉及流程时按顺序列出每一步的 activityType + 关键参数，并确保覆盖完成任务所需的全部步骤（打开/输入/等待/提取/输出等）；用户问「最少需要哪些组件」时也不能漏掉提取/输出步骤。';

function activityCatalog(): any[] {
  return allActivities.filter(isNextAvailableActivity).map((a) => ({
    type: a.type,
    label: a.label,
    category: a.category,
    description: a.description,
    properties: a.properties.map((p) => ({
      name: p.name,
      label: p.label,
      type: p.type,
      required: !!p.required,
      defaultValue: p.defaultValue,
      placeholder: p.placeholder,
      description: p.description,
      group: p.group,
      options: p.options ? p.options.map((o) => ({ label: o.label, value: o.value })) : undefined,
    })),
    outputs: a.outputs.map((o) => ({ name: o.name, label: o.label, type: o.type })),
  }));
}

/** 对话时附带的真实组件清单（紧凑版）：避免 AI 凭空编造「打开浏览器」「获取页面标题」等不存在的组件名。 */
function buildChatCatalogText(catalog: any[]): string {
  return catalog.map((a) => {
    const props = (a.properties || []).map((p: any) => {
      let s = `${p.name}${p.required ? '*' : ''}「${String(p.label || '').slice(0, 30)}」:${p.type}`;
      if (p.options?.length) s += `[${p.options.map((o: any) => o.value).join('/')}]`;
      if (p.defaultValue !== undefined && p.defaultValue !== '') {
        const dv = typeof p.defaultValue === 'string' ? p.defaultValue : JSON.stringify(p.defaultValue);
        s += ` 默认=${String(dv).slice(0, 24)}`;
      }
      if (p.description) s += ` 说明=${String(p.description).replace(/\s+/g, ' ').slice(0, 50)}`;
      return s;
    }).join('; ');
    const outs = (a.outputs || []).map((o: any) => `${o.name}(${o.label || ''})`).join(',');
    return `- ${a.type} | ${a.label} | ${String(a.description || '').replace(/\s+/g, ' ').slice(0, 70)} | 参数: ${props} | 输出: ${outs}`;
  }).join('\n');
}

/** 把当前画布流程压缩成摘要，供对话/生成流程时参考。 */
function currentFlowSummary(): string {
  try {
    const st = useWorkflowStore.getState();
    if (!st.nodes || st.nodes.length <= 1) return '';
    // 只给摘要（不带具体配置/URL），避免对话把当前画布里的旧地址/旧选择器串进无关问题的回答
    const data = {
      name: st.workflow?.name || '',
      nodes: st.nodes.map((n: any) => ({ id: n.id, type: n.data?.activityType, label: n.data?.label })),
      edges: (st.edges || []).map((e: any) => ({ source: e.source, target: e.target, sourceHandle: e.sourceHandle })),
    };
    return JSON.stringify(data).slice(0, 3500);
  } catch {
    return '';
  }
}

function buildChatSystem(system: string, catalog: any[]): string {
  const parts = [String(system || '').trim()];
  parts.push('【当前 DictaScript 真实可用组件清单（回答里推荐组件/写配置时只能使用清单中的 type 与参数名；不要编造不存在的组件或字段）】\n' + buildChatCatalogText(catalog));
  const flow = currentFlowSummary();
  if (flow) parts.push('【当前画布流程摘要】' + flow);
  parts.push('【回答要求】用户问「最少需要哪些组件/步骤」时，必须按顺序列出完成整个任务的每一步（不能只给打开和打日志而漏掉提取/输入/等待等步骤）；流程 JSON 必须用 WorkflowData 节点结构：节点是 {"id","type":"base"|"startEnd","position","data":{"label","activityType","config"}}，连线是 {"id","source","target","sourceHandle"}；主流程节点用 type:"base"，开始/结束用 type:"startEnd"。不确定页面结构时说明需要用网页快照或先拾取，不要假设旧版选择器。');
  return parts.filter(Boolean).join('\n\n');
}

/**
 * 编辑器 AI 助手：对话 + 用自然语言生成流程并应用到画布。
 * 模型配置（Base URL / 模型 / Key）与工作台共用同一份本机配置（%APPDATA%/free-rpa/ai-config.json）。
 */
const AiAssistantModal: React.FC<Props> = ({ open, onClose }) => {
  const loadWorkflow = useWorkflowStore((s) => s.loadWorkflow);
  const [tab, setTab] = useState<'chat' | 'gen'>('gen');
  const [showConfig, setShowConfig] = useState(false);
  const [config, setConfig] = useState<any>(null);
  const [baseUrl, setBaseUrl] = useState('https://api.deepseek.com/v1');
  const [model, setModel] = useState('deepseek-chat');
  const [modelOptions, setModelOptions] = useState<string[]>([]);
  const [modelsBusy, setModelsBusy] = useState(false);
  const [modelsMsg, setModelsMsg] = useState('');
  const [modelsErr, setModelsErr] = useState('');
  const modelsReqRef = useRef(0);
  const [apiKey, setApiKey] = useState('');
  const [temperature, setTemperature] = useState('0.2');
  const [timeoutSec, setTimeoutSec] = useState('120');
  const [cfgBusy, setCfgBusy] = useState(false);
  const [cfgMsg, setCfgMsg] = useState('');
  const [testing, setTesting] = useState(false);
  const [testRes, setTestRes] = useState<any>(null);

  const [messages, setMessages] = useState<ChatMsg[]>([]);
  const [prompt, setPrompt] = useState('');
  const [system, setSystem] = useState(CHAT_SYSTEM_DEFAULT);
  const [sending, setSending] = useState(false);
  const [chatErr, setChatErr] = useState('');
  const chatRef = useRef<HTMLDivElement>(null);

  const [instruction, setInstruction] = useState('');
  const [genBusy, setGenBusy] = useState(false);
  const [genRes, setGenRes] = useState<any>(null);
  const [genErr, setGenErr] = useState('');
  const [applying, setApplying] = useState(false);
  const [inspectPage, setInspectPage] = useState(true);
  const [useCurrent, setUseCurrent] = useState(false);
  const runStatus = useUIStore((s) => s.runStatus);
  const runResults = useUIStore((s) => s.runResults);
  const logs = useUIStore((s) => s.logs);
  const failedResults = useMemo(() => runResults.filter((r) => r.status === 'error'), [runResults]);
  const recentErrors = useMemo(() => logs.filter((l) => l.level === 'error').slice(-6), [logs]);

  const catalog = useMemo(() => activityCatalog(), []);
  const preview = useMemo(() => {
    if (!genRes?.flow) return null;
    try {
      return { ...normalizeAiFlow(genRes.flow), error: '' };
    } catch (e: any) {
      return { workflow: null as any, warnings: [] as string[], error: e?.message || String(e) };
    }
  }, [genRes]);

  const loadConfig = async () => {
    try {
      const c = await getNextApi().ai.getConfig();
      setConfig(c);
      setBaseUrl(c.baseUrl || 'https://api.deepseek.com/v1');
      setModel(c.model || 'deepseek-chat');
      setModelOptions([]);
      setModelsMsg('');
      setModelsErr('');
      setTemperature(String(c.temperature ?? 0.2));
      setTimeoutSec(String(c.timeoutSec ?? 120));
    } catch (e: any) {
      setCfgMsg(e?.message || String(e));
    }
  };

  /** 从当前接口的 OpenAI 兼容 GET /models 读取可选模型，填充下拉框。 */
  const loadModelOptions = async (draft?: { baseUrl?: string; apiKey?: string }) => {
    const seq = ++modelsReqRef.current;
    setModelsBusy(true);
    setModelsErr('');
    setModelsMsg('');
    try {
      const res = await getNextApi().ai.listModels({
        baseUrl: draft?.baseUrl ?? baseUrl.trim(),
        apiKey: draft?.apiKey ?? apiKey.trim(),
      });
      if (seq !== modelsReqRef.current) return;
      const ids = Array.isArray(res?.models) ? res.models.map((x: any) => String(x || '').trim()).filter(Boolean) : [];
      setModelOptions(ids);
      setModelsMsg(ids.length
        ? `已获取 ${ids.length} 个可选模型，点击下方模型框的下拉箭头选择。`
        : '接口返回了空列表；请检查服务配置，或直接输入模型 ID 后测试连接。');
    } catch (e: any) {
      if (seq !== modelsReqRef.current) return;
      setModelOptions([]);
      setModelsErr(String(e?.message || e).replace(/^Error:\s*/, ''));
    } finally {
      if (seq === modelsReqRef.current) setModelsBusy(false);
    }
  };

  useEffect(() => {
    if (open) {
      loadConfig();
      setCfgMsg('');
      setTestRes(null);
      setGenErr('');
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  // 打开「模型配置」时自动读一次已保存服务的模型列表；用户改了 Base URL/Key 后也可点「刷新」。
  useEffect(() => {
    if (open && showConfig && config) {
      void loadModelOptions({ baseUrl: baseUrl.trim(), apiKey: apiKey.trim() });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, showConfig, config?.baseUrl]);

  const modelSelectOptions = useMemo(() => {
    const current = model.trim();
    const listed = new Set(modelOptions);
    const out = modelOptions.map(id => ({ value: id, label: id }));
    if (current && !listed.has(current)) out.unshift({ value: current, label: `${current}（当前值，不在服务返回列表中）` });
    return out;
  }, [modelOptions, model]);

  const modelNotListed = !!model.trim() && modelOptions.length > 0 && !modelOptions.includes(model.trim());

  useEffect(() => {
    const el = chatRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [messages.length, sending]);

  const saveConfig = async () => {
    setCfgBusy(true);
    setCfgMsg('');
    try {
      const patch: Record<string, any> = {
        baseUrl: baseUrl.trim(),
        model: model.trim(),
        temperature: Number(temperature),
        timeoutSec: Number(timeoutSec),
      };
      if (apiKey.trim()) patch.apiKey = apiKey.trim();
      const c = await getNextApi().ai.setConfig(patch);
      setConfig(c);
      setApiKey('');
      setCfgMsg('已保存');
      message.success('AI 配置已保存');
    } catch (e: any) {
      setCfgMsg(e?.message || String(e));
    } finally {
      setCfgBusy(false);
    }
  };

  const testConnection = async () => {
    setTesting(true);
    setTestRes(null);
    try {
      setTestRes(await getNextApi().ai.testConnection());
    } catch (e: any) {
      setTestRes({ ok: false, error: e?.message || String(e) });
    } finally {
      setTesting(false);
    }
  };

  const sendChat = async () => {
    const text = prompt.trim();
    if (!text || sending) return;
    setChatErr('');
    const next = [...messages, { role: 'user' as const, content: text }];
    setMessages(next);
    setPrompt('');
    setSending(true);
    try {
      const r = await getNextApi().ai.chat({
        prompt: text,
        system: buildChatSystem(system, catalog),
        history: messages.map((m) => ({ role: m.role, content: m.content })),
      });
      setMessages([...next, { role: 'assistant', content: r.content || '(空回复)' }]);
    } catch (e: any) {
      setChatErr(e?.message || String(e));
      setMessages(next);
    } finally {
      setSending(false);
    }
  };

  const generateFlow = async (text: string, opts?: { useCurrent?: boolean; inspectPage?: boolean }) => {
    const trimmed = String(text || '').trim();
    if (!trimmed || genBusy) return;
    const wantCurrent = opts?.useCurrent !== undefined ? opts.useCurrent : useCurrent;
    const wantInspect = opts?.inspectPage !== undefined ? opts.inspectPage : inspectPage;
    setGenErr('');
    setGenRes(null);
    setGenBusy(true);
    try {
      const st = useWorkflowStore.getState();
      let currentWorkflow: any = undefined;
      if (wantCurrent && st.nodes && st.nodes.length > 1) {
        try {
          currentWorkflow = JSON.parse(st.saveWorkflow());
        } catch {
          currentWorkflow = undefined;
        }
      }
      const r = await getNextApi().ai.generateWorkflow({ instruction: trimmed, activities: catalog, inspectPage: wantInspect, currentWorkflow });
      setGenRes(r);
    } catch (e: any) {
      setGenErr(e?.message || String(e));
    } finally {
      setGenBusy(false);
    }
  };

  const generate = async () => {
    await generateFlow(instruction);
  };

  /** 把最近一次运行失败的节点/错误日志 + 当前流程一起交给 AI，按最小改动修复并重新生成。 */
  const repairWithAi = async () => {
    const nodesDesc = failedResults.slice(0, 6).map((r) => `${r.label}（${r.activityType}）：${r.error || '未知错误'}`).join('\n');
    const logDesc = recentErrors.map((l) => l.message).join('\n');
    const parts = ['当前流程运行失败，请修复。'];
    if (nodesDesc) parts.push('失败节点：\n' + nodesDesc);
    if (logDesc) parts.push('错误日志（最近）：\n' + logDesc);
    parts.push('请基于当前画布流程做最小必要修改：保留原有步骤和功能，只改导致失败的节点；输出完整流程 JSON。若页面改版导致选择器失效，优先参考网页快照改用真实可见控件或 browser.executeJs 通用提取；如因登录/验证码/权限/人工确认，不要绕过，改为安全兜底并明确提示。');
    const text = parts.join('\n\n');
    setInstruction(text);
    setUseCurrent(true);
    setInspectPage(true);
    setTab('gen');
    await generateFlow(text, { useCurrent: true, inspectPage: true });
  };

  const applyFlow = () => {
    if (!genRes?.flow) return;
    setApplying(true);
    try {
      if (preview?.error) throw new Error(preview.error);
      const { workflow, warnings } = preview?.workflow ? preview : normalizeAiFlow(genRes.flow);
      const ok = loadWorkflow(JSON.stringify(workflow), { keepUndo: true });
      if (!ok) throw new Error('写入画布失败：流程数据不合法');
      message.success(`已应用到画布：${workflow.name}（${workflow.nodes.length} 个节点）${warnings.length ? `；${warnings.join('；')}` : ''}；可按 Ctrl+Z 撤销`);
      onClose();
    } catch (e: any) {
      setGenErr(e?.message || String(e));
    } finally {
      setApplying(false);
    }
  };

  const copyFlow = async () => {
    if (!genRes?.flow) return;
    try {
      await navigator.clipboard.writeText(JSON.stringify(genRes.flow, null, 2));
      message.success('已复制流程 JSON');
    } catch {
      message.warning('复制失败：请手动选择 JSON 复制');
    }
  };

  const launchVoiceAssistant = async () => {
    try {
      const paths = await getNextApi().app.paths();
      const exeDir = String(paths?.exeDir || '').trim();
      const exePath = exeDir ? `${exeDir}\\voice-assistant\\Free-RPA-Voice-Assistant.exe` : '';
      const electron = (window as any).electronAPI;
      const st = exePath && electron?.fsExists ? await electron.fsExists(exePath) : null;
      if (!exePath || !st?.isFile) {
        message.warning('未找到随包的语音助手（voice-assistant\\Free-RPA-Voice-Assistant.exe）。请使用新 release / 安装版；开发模式可运行仓库根「启动Free-RPA语音助手.cmd」。');
        return;
      }
      const res = await electron.process.start({ filePath: exePath, args: '--ui', workDir: exeDir });
      if (res && res.success === false) throw new Error(res.error || '启动失败');
      message.success('已启动语音 / 录制脚本助手：Ctrl+Alt+V 开关录音，双击 Esc 急停');
    } catch (e: any) {
      message.warning('启动语音助手失败：' + (e?.message || String(e)));
    }
  };

  const keyReady = !!config?.hasKey;

  return (
    <Modal
      open={open}
      onCancel={onClose}
      width={920}
      title={
        <span className="flex items-center gap-2">
          <RobotOutlined style={{ color: 'var(--purple-text)' }} />
          AI 助手
          {keyReady
            ? <Tag color="green" style={{ marginInlineEnd: 0 }}>Key 已配置 · {config?.apiKeyMasked}</Tag>
            : <Tag color="orange" style={{ marginInlineEnd: 0 }}>未配置 API Key</Tag>}
          <span className="rpa-help" style={{ fontWeight: 400 }}>模型：{config?.model || model}</span>
        </span>
      }
      footer={null}
      destroyOnClose
    >
      <div style={{ fontSize: 12.5 }}>
        <div className="flex items-center gap-2 mb-2 flex-wrap">
          <Button size="small" icon={<SettingOutlined />} onClick={() => setShowConfig(v => !v)}>
            {showConfig ? '收起模型配置' : '模型配置'}
          </Button>
          <Button size="small" icon={<AudioOutlined />} onClick={launchVoiceAssistant}>
            语音操作屏幕 / 录制脚本
          </Button>
          <span className="rpa-help">
            与工作台共用本机配置；Key 只保存在 <span className="rpa-mono">%APPDATA%\free-rpa\ai-config.json</span> 或环境变量里
          </span>
        </div>
        {showConfig && (
          <div style={{ background: 'var(--bg-sunken)', border: '1px solid var(--border)', borderRadius: 8, padding: 10, marginBottom: 10 }}>
            <div className="grid grid-cols-2 gap-2" style={{ gap: 8 }}>
              <div className="flex items-center gap-2">
                <span style={{ width: 74, color: 'var(--text-3)' }}>Base URL</span>
                <Input size="small" value={baseUrl} onChange={e => setBaseUrl(e.target.value)} placeholder="https://api.deepseek.com/v1" />
              </div>
              <div className="flex items-center gap-2">
                <span style={{ width: 74, color: 'var(--text-3)' }}>模型</span>
                <div className="flex items-center gap-1.5 flex-1 min-w-0">
                  <AutoComplete
                    size="small"
                    style={{ flex: 1, minWidth: 0 }}
                    value={model}
                    options={modelSelectOptions}
                    onChange={(value) => setModel(String(value ?? ''))}
                    placeholder="从下拉选择，或手动输入模型 ID"
                    aria-label="模型 ID，可从服务返回的模型列表选择"
                    allowClear
                    filterOption={false}
                    popupMatchSelectWidth={false}
                    listHeight={320}
                  />
                  <Button
                    size="small"
                    icon={<ReloadOutlined />}
                    loading={modelsBusy}
                    onClick={() => loadModelOptions({ baseUrl: baseUrl.trim(), apiKey: apiKey.trim() })}
                  >
                    刷新
                  </Button>
                </div>
              </div>
              <div className="flex items-center gap-2">
                <span style={{ width: 74, color: 'var(--text-3)' }}>API Key</span>
                <Input.Password size="small" value={apiKey} onChange={e => setApiKey(e.target.value)} placeholder={keyReady ? '留空表示不修改' : 'sk-...'} />
              </div>
              <div className="flex items-center gap-2">
                <span style={{ width: 74, color: 'var(--text-3)' }}>温度 / 超时</span>
                <Input size="small" style={{ width: 74 }} value={temperature} onChange={e => setTemperature(e.target.value)} />
                <Input size="small" style={{ width: 74 }} value={timeoutSec} onChange={e => setTimeoutSec(e.target.value)} />
              </div>
            </div>
            <div className="rpa-help" style={{ marginTop: 6, lineHeight: 1.6 }} role="status" aria-live="polite">
              {modelsBusy && <span>正在读取当前服务的可选模型…</span>}
              {!modelsBusy && modelsErr && (
                <span style={{ color: 'var(--err-text)' }}>
                  读取模型列表失败：{modelsErr.length > 220 ? `${modelsErr.slice(0, 220)}…` : modelsErr}。可以手动输入模型 ID，或检查 Base URL / API Key 后点「刷新」。
                </span>
              )}
              {!modelsBusy && !modelsErr && modelsMsg && <span>{modelsMsg}</span>}
              {!modelsBusy && !modelsErr && modelNotListed && (
                <span style={{ color: 'var(--warn-text)' }}> 当前模型「{model.trim()}」不在服务返回的列表里，请重新选择或测试连接。</span>
              )}
              {!modelsBusy && !modelsErr && !modelsMsg && <span>打开后自动读取当前服务的模型列表；也可以手动输入模型 ID。</span>}
            </div>
            <div className="flex items-center gap-2 mt-2">
              <Button size="small" type="primary" loading={cfgBusy} onClick={saveConfig}>保存配置</Button>
              <Button size="small" loading={testing} onClick={testConnection}>测试连接</Button>
              {cfgMsg && <span className="rpa-help" style={{ color: cfgMsg === '已保存' ? 'var(--ok-text)' : 'var(--warn-text)' }}>{cfgMsg}</span>}
              {testRes && (
                <span className="rpa-help" style={{ color: testRes.ok ? 'var(--ok-text)' : 'var(--err-text)' }}>
                  {testRes.ok ? `连接成功（${testRes.model || model}，${testRes.elapsedMs || 0}ms）` : `连接失败：${testRes.error}`}
                </span>
              )}
            </div>
          </div>
        )}

        <Tabs
          activeKey={tab}
          onChange={(k) => setTab(k as 'chat' | 'gen')}
          size="small"
          items={[
            {
              key: 'gen',
              label: <span><ThunderboltOutlined /> 生成流程</span>,
              children: (
                <div>
                  <div className="rpa-help mb-2">
                    用自然语言描述流程，AI 会从 Next 版可用组件里挑选并生成流程 JSON；确认后点「应用到画布」。
                    当前可用 <b>{catalog.length}</b> 个组件（Next 版全部组件；生成时会附带字段标签/单位/默认值/选项/输出说明；指令带网址时会先只读查看目标网页结构）。
                  </div>
                  {runStatus === 'error' && (
                    <Alert
                      type="error"
                      showIcon
                      style={{ marginBottom: 8 }}
                      message={`检测到上一次运行失败${failedResults.length ? `（${failedResults.length} 个节点出错）` : ''}`}
                      description={(
                        <div style={{ fontSize: 12 }}>
                          {failedResults[0]?.error || recentErrors[recentErrors.length - 1]?.message || '查看运行日志了解失败原因'}
                          <div className="rpa-help" style={{ marginTop: 2 }}>
                            可一键把当前流程 + 失败节点/错误日志交给 AI，按最小改动修复并重新生成（应用后仍可 Ctrl+Z 撤销）。
                          </div>
                        </div>
                      )}
                      action={(
                        <Button size="small" type="primary" loading={genBusy} onClick={repairWithAi}>
                          填入失败信息并让 AI 修复
                        </Button>
                      )}
                    />
                  )}
                  <Input.TextArea
                    rows={3}
                    value={instruction}
                    onChange={(e) => setInstruction(e.target.value)}
                    placeholder="例如：打开记事本，在「字符映射表」窗口里把复制字符输入框写成「你好」，然后点击复制按钮，最后把剪贴板内容记到变量 result"
                  />
                  <div className="flex items-center gap-3 mt-2 flex-wrap">
                    <Checkbox checked={inspectPage} onChange={(e) => setInspectPage(e.target.checked)}>
                      生成前查看指令中的网页结构（推荐，只读不提交）
                    </Checkbox>
                    <Checkbox checked={useCurrent} onChange={(e) => setUseCurrent(e.target.checked)}>
                      参考当前画布流程
                    </Checkbox>
                    <span className="rpa-help">带 http(s) 网址时用无头浏览器抓取可见控件；勾选参考后 AI 可在现有流程上修改</span>
                  </div>
                  <div className="flex items-center gap-2 mt-2">
                    <Button type="primary" icon={<ThunderboltOutlined />} loading={genBusy} onClick={generate} disabled={!instruction.trim()}>
                      生成流程
                    </Button>
                    <span className="rpa-help">需要先配置 API Key；可在「模型配置」里测试连接</span>
                  </div>
                  {genErr && <Alert type="error" showIcon message="生成失败" description={genErr} style={{ marginTop: 8 }} />}
                  {genRes?.flow && (
                    <div style={{ marginTop: 10 }}>
                      <div className="flex items-center gap-2 mb-1 flex-wrap">
                        <span style={{ fontWeight: 600, color: 'var(--text-1)' }}>{genRes.flow.name || 'AI 生成的流程'}</span>
                        <Tag color="blue" style={{ marginInlineEnd: 0 }}>{genRes.flow.nodes?.length || 0} 节点</Tag>
                        <Tag style={{ marginInlineEnd: 0 }}>{genRes.flow.edges?.length || 0} 连线</Tag>
                        <span className="rpa-help">模型 {genRes.model || '-'} · {genRes.elapsedMs || 0}ms</span>
                      </div>
                      {genRes.flow.description && <div className="rpa-help mb-1">{genRes.flow.description}</div>}
                      {Array.isArray(genRes.pageSnapshots) && genRes.pageSnapshots.length > 0 && (
                        <div className="rpa-help mb-1">
                          网页快照：
                          {genRes.pageSnapshots.map((p: any, i: number) => p.ok
                            ? `已读取「${p.title || p.url}」（${p.counts?.inputs ?? 0} 输入框 / ${p.counts?.buttons ?? 0} 按钮${p.counts?.links ? ` / ${p.counts.links} 链接` : ''}）`
                            : `读取失败 ${p.url}（${p.error || '未知原因'}）`).join('；')}
                        </div>
                      )}
                      {preview?.error && (
                        <Alert type="error" showIcon message="流程预检未通过" description={preview.error} style={{ marginBottom: 8 }} />
                      )}
                      {preview && !preview.error && preview.warnings.length > 0 && (
                        <Alert
                          type="warning"
                          showIcon
                          style={{ marginBottom: 8 }}
                          message={`流程预检发现 ${preview.warnings.length} 个提醒（可继续应用，但建议先核对/修正）`}
                          description={(
                            <ul style={{ margin: 0, paddingLeft: 18 }}>
                              {preview.warnings.slice(0, 8).map((w: string, i: number) => <li key={i}>{w}</li>)}
                              {preview.warnings.length > 8 && <li>…还有 {preview.warnings.length - 8} 条，应用后的提示里会显示摘要</li>}
                            </ul>
                          )}
                        />
                      )}
                      <div style={{ maxHeight: 190, overflow: 'auto', border: '1px solid var(--border)', borderRadius: 8, padding: 8, background: 'var(--bg-sunken)' }}>
                        {(genRes.flow.nodes || []).slice(0, 40).map((n: any, i: number) => (
                          <div key={i} style={{ fontSize: 12, lineHeight: 1.9 }}>
                            <span className="rpa-mono rpa-help" style={{ marginRight: 6 }}>{i + 1}.</span>
                            <span style={{ color: 'var(--text-1)' }}>{n?.data?.label || n?.data?.activityType || n?.id}</span>
                            <span className="rpa-mono rpa-help" style={{ marginLeft: 6 }}>{n?.data?.activityType}</span>
                          </div>
                        ))}
                      </div>
                      <div className="flex items-center gap-2 mt-2 flex-wrap">
                        <Button type="primary" loading={applying} onClick={applyFlow} disabled={!!preview?.error}>应用到画布</Button>
                        <Button icon={<CopyOutlined />} onClick={copyFlow}>复制 JSON</Button>
                        <Button onClick={generate} loading={genBusy}>重新生成</Button>
                        <span className="rpa-help">应用后会替换当前画布（当前流程未保存的话先保存/复制）</span>
                      </div>
                      <details style={{ marginTop: 8 }}>
                        <summary className="rpa-help" style={{ cursor: 'pointer' }}>查看完整流程 JSON</summary>
                        <pre className="rpa-mono" style={{ fontSize: 11, marginTop: 6, maxHeight: 220, overflow: 'auto', background: 'var(--bg-sunken)', border: '1px solid var(--border)', borderRadius: 8, padding: 8 }}>
                          {JSON.stringify(genRes.flow, null, 2)}
                        </pre>
                      </details>
                    </div>
                  )}
                </div>
              ),
            },
            {
              key: 'chat',
              label: <span><SendOutlined /> 对话</span>,
              children: (
                <div>
                  <div ref={chatRef} style={{ height: 320, overflow: 'auto', border: '1px solid var(--border)', borderRadius: 8, padding: 10, background: 'var(--bg-sunken)', display: 'flex', flexDirection: 'column', gap: 8 }}>
                    {messages.length === 0 && (
                      <div className="rpa-help" style={{ margin: 'auto', textAlign: 'center', lineHeight: 1.9 }}>
                        问 AI：某个组件怎么用、流程怎么设计、报错怎么排查
                        <br />
                        例如：「用桌面元素组件点击记事本里的保存按钮，应该怎么配？」
                      </div>
                    )}
                    {messages.map((m, i) => (
                      <div
                        key={i}
                        style={{
                          alignSelf: m.role === 'user' ? 'flex-end' : 'flex-start',
                          maxWidth: '86%',
                          padding: '7px 10px',
                          borderRadius: 10,
                          whiteSpace: 'pre-wrap',
                          lineHeight: 1.7,
                          background: m.role === 'user' ? 'color-mix(in srgb, var(--accent) 18%, transparent)' : 'var(--bg-panel)',
                          border: `1px solid ${m.role === 'user' ? 'color-mix(in srgb, var(--accent) 40%, transparent)' : 'var(--border)'}`,
                          color: 'var(--text-1)',
                        }}
                      >
                        {m.content}
                      </div>
                    ))}
                    {sending && <div className="rpa-help">AI 正在思考…</div>}
                  </div>
                  {chatErr && <Alert type="error" showIcon message={chatErr} style={{ marginTop: 8 }} />}
                  <div className="flex items-center gap-2 mt-2">
                    <span style={{ width: 64, color: 'var(--text-3)', whiteSpace: 'nowrap' }}>系统提示词</span>
                    <Input size="small" value={system} onChange={(e) => setSystem(e.target.value)} />
                  </div>
                  <div className="rpa-help mt-1">
                    发送时会自动附带当前 {catalog.length} 个真实可用组件清单与画布摘要（只推荐真实组件名与参数）。
                  </div>
                  <div className="flex gap-2 mt-2">
                    <Input.TextArea
                      rows={2}
                      value={prompt}
                      onChange={(e) => setPrompt(e.target.value)}
                      onKeyDown={(e) => { if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') { e.preventDefault(); sendChat(); } }}
                      placeholder="输入问题…（Ctrl+Enter 发送）"
                    />
                    <Button type="primary" icon={<SendOutlined />} loading={sending} onClick={sendChat} disabled={!prompt.trim() || sending}>发送</Button>
                  </div>
                  <div className="flex items-center gap-2 mt-1">
                    <Button size="small" type="text" icon={<ClearOutlined />} onClick={() => { setMessages([]); setChatErr(''); }} disabled={messages.length === 0}>清空对话</Button>
                  </div>
                </div>
              ),
            },
          ]}
        />
      </div>
    </Modal>
  );
};

export default AiAssistantModal;
