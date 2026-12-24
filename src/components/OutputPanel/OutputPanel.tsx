import React, { useEffect, useRef, useState } from 'react';
import { Button, Table, Input, message, Popconfirm, Modal, Select } from 'antd';
import {
  ClearOutlined,
  PlusOutlined,
  DeleteOutlined,
  SearchOutlined,
  CopyOutlined,
  CheckCircleFilled,
  CloseCircleFilled,
  ExportOutlined,
  RollbackOutlined,
  ProfileOutlined,
  DatabaseOutlined,
  SaveOutlined,
  EditOutlined,
} from '@ant-design/icons';
import { useUIStore, NodeRunResult } from '../../store/ui-store';
import { useWorkflowStore } from '../../store/workflow-store';
import type { LogEntry, Variable } from '../../types';

// 变量「值」输入的提交延迟：输入过程中只更新本地态，停顿这么久（或失焦）才写回 store。
const VALUE_COMMIT_DELAY = 300;
// 变量名支持中文（非常符合国内用户直觉）；仍不允许空格和符号，避免 {{变量}} 解析歧义
const VARIABLE_NAME_RE = /^[\p{L}_][\p{L}\p{N}_]*$/u;
const VARIABLE_TYPE_OPTIONS = [
  { label: '字符串', value: 'string' },
  { label: '数字', value: 'number' },
  { label: '布尔值', value: 'boolean' },
  { label: '对象', value: 'object' },
  { label: '数组', value: 'array' },
];

/** 变量页签改类型/改值时的显式类型转换；格式不对时不悄悄存坏值。 */
function coerceVariableValue(raw: any, type: Variable['type']): { ok: boolean; value?: any; error?: string } {
  if (type === 'string') {
    if (raw === null || raw === undefined) return { ok: true, value: '' };
    if (typeof raw === 'string') return { ok: true, value: raw };
    return { ok: true, value: typeof raw === 'object' ? JSON.stringify(raw) : String(raw) };
  }
  if (type === 'number') {
    if (typeof raw === 'number') return Number.isFinite(raw) ? { ok: true, value: raw } : { ok: false, error: '不是有效数字' };
    const text = String(raw ?? '').trim();
    if (!text) return { ok: true, value: 0 };
    const n = Number(text);
    return Number.isFinite(n) ? { ok: true, value: n } : { ok: false, error: '不是有效数字' };
  }
  if (type === 'boolean') {
    if (typeof raw === 'boolean') return { ok: true, value: raw };
    const text = String(raw ?? '').trim().toLowerCase();
    if (['true', '1', 'yes', '是', '开'].includes(text)) return { ok: true, value: true };
    if (['', 'false', '0', 'no', '否', '关'].includes(text)) return { ok: true, value: false };
    return { ok: false, error: '请填 true/false' };
  }
  if (type === 'array' || type === 'object') {
    let parsed = raw;
    if (typeof raw === 'string') {
      try { parsed = JSON.parse(raw); } catch { return { ok: false, error: '请填合法的 JSON' }; }
    }
    if (type === 'array') return Array.isArray(parsed) ? { ok: true, value: parsed } : { ok: false, error: '需要数组 JSON，例如 [1,2]' };
    return parsed && typeof parsed === 'object' && !Array.isArray(parsed)
      ? { ok: true, value: parsed }
      : { ok: false, error: '需要对象 JSON，例如 {"a":1}' };
  }
  return { ok: true, value: raw };
}

// 日志高亮：用户填长流程日志时，关键字眼要一眼能扫到
const LEVEL_LABEL: Record<string, string> = { info: 'INFO', success: 'OK', warn: 'WARN', error: 'ERROR' };

const OutputPanel: React.FC = () => {
  const bottomPanelTab = useUIStore(s => s.bottomPanelTab);

  return (
    <div className="h-full flex flex-col">
      <div className="flex-1 overflow-hidden">
        {bottomPanelTab === 'log' && <LogView />}
        {bottomPanelTab === 'variables' && <VariablesView />}
        {bottomPanelTab === 'output' && <RunResultsView />}
      </div>
    </div>
  );
};

// ─────────────────────────────────────────────────────────────
// 运行日志
// ─────────────────────────────────────────────────────────────
const LogView: React.FC = () => {
  const logs = useUIStore(s => s.logs);
  const clearLogs = useUIStore(s => s.clearLogs);
  const selectNode = useWorkflowStore(s => s.selectNode);
  const scrollRef = useRef<HTMLDivElement>(null);
  const [filter, setFilter] = useState<'all' | 'warn' | 'error'>('all');
  const [keyword, setKeyword] = useState('');
  const [autoScroll, setAutoScroll] = useState(true);

  const filtered = React.useMemo(() => {
    let list = logs;
    if (filter === 'warn') list = list.filter(l => l.level === 'warn' || l.level === 'error');
    if (filter === 'error') list = list.filter(l => l.level === 'error');
    const kw = keyword.trim().toLowerCase();
    if (kw) list = list.filter(l => l.message.toLowerCase().includes(kw));
    return list;
  }, [logs, filter, keyword]);

  // 新日志自动滚到底（用户往上翻时不打扰）
  useEffect(() => {
    if (!autoScroll) return;
    const el = scrollRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [filtered.length, autoScroll]);

  const errorCount = logs.filter(l => l.level === 'error').length;
  const warnCount = logs.filter(l => l.level === 'warn').length;

  const exportLog = () => {
    const text = logs.map(l => `[${l.timestamp}] [${l.level.toUpperCase()}] ${l.message}`).join('\n');
    navigator.clipboard?.writeText(text).then(
      () => message.success(`已复制 ${logs.length} 行日志到剪贴板`),
      () => message.warning('复制失败：浏览器不允许访问剪贴板'),
    );
  };

  return (
    <div className="h-full flex flex-col">
      {/* 日志工具条 */}
      <div className="panel-toolbar">
        {([
          ['all', `全部 ${logs.length}`],
          ['warn', `警告 ${warnCount}`],
          ['error', `错误 ${errorCount}`],
        ] as const).map(([key, label]) => (
          <button key={key} className={`chip-btn ${filter === key ? 'is-on' : ''}`} onClick={() => setFilter(key)}>
            {label}
          </button>
        ))}
        <div style={{ width: 1, height: 14, background: 'var(--border)', margin: '0 4px' }} />
        <Input
          size="small"
          placeholder="过滤日志…"
          prefix={<SearchOutlined style={{ color: 'var(--text-4)', fontSize: 11 }} />}
          value={keyword}
          onChange={(e) => setKeyword(e.target.value)}
          allowClear
          style={{ width: 170, height: 24 }}
        />
        <div className="flex-1" />
        <button
          className={`chip-btn ${autoScroll ? 'is-on' : ''}`}
          onClick={() => setAutoScroll(v => !v)}
          title={autoScroll ? '自动滚动：开' : '自动滚动：关'}
        >
          自动滚动
        </button>
        <Button type="text" size="small" icon={<CopyOutlined />} title="复制全部日志" style={{ color: 'var(--text-3)' }} onClick={exportLog} disabled={logs.length === 0} />
        <Button type="text" size="small" icon={<ClearOutlined />} title="清空日志" style={{ color: 'var(--text-3)' }} onClick={clearLogs} disabled={logs.length === 0} />
      </div>

      <div ref={scrollRef} className="flex-1 overflow-y-auto py-1">
        {filtered.length === 0 ? (
          <div className="rpa-empty">
            <span className="rpa-empty__icon"><ProfileOutlined /></span>
            <div>{logs.length === 0 ? '点「运行」后，这里会显示每一步的执行情况' : '当前过滤条件下没有日志'}</div>
          </div>
        ) : (
          filtered.map((log: LogEntry) => (
            <div
              key={log.id}
              className={`log-line log-line--${log.level}`}
              onClick={() => log.nodeId && selectNode(log.nodeId)}
              style={{ cursor: log.nodeId ? 'pointer' : 'default' }}
              title={log.nodeId ? '点击定位到对应步骤' : undefined}
            >
              <span className="log-time">{log.timestamp}</span>
              <span style={{ width: 40, flex: 'none', fontWeight: 600, fontSize: 11, opacity: 0.8 }}>
                {LEVEL_LABEL[log.level] || log.level}
              </span>
              <span style={{ flex: 1, whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>{log.message}</span>
            </div>
          ))
        )}
      </div>
    </div>
  );
};

// ─────────────────────────────────────────────────────────────
// 变量
// ─────────────────────────────────────────────────────────────
const VariablesView: React.FC = () => {
  const variables = useWorkflowStore(s => s.variables);
  const addVariable = useWorkflowStore(s => s.addVariable);
  const updateVariable = useWorkflowStore(s => s.updateVariable);
  const removeVariable = useWorkflowStore(s => s.removeVariable);
  const [query, setQuery] = useState('');
  const [newName, setNewName] = useState('');
  const nameInputRef = useRef<any>(null);

  // ── 变量「值」输入防抖 ────────────────────────────────────────────────
  // 直接逐键 updateVariable 会让整张变量表（以及所有订阅 variables 的组件）每次按键都重渲染，
  // 变量一多就明显卡顿。这里改为：输入只更新本地态（受控框不丢字），停顿 300ms 或失焦后才写回 store。
  const [editingValues, setEditingValues] = useState<Record<string, string>>({});
  const editingValuesRef = useRef<Map<string, string>>(new Map());
  const valueTimersRef = useRef<Map<string, ReturnType<typeof setTimeout>>>(new Map());
  /** 本次聚焦编辑是否已经压过撤销快照（每个输入框一次聚焦只压一次） */
  const valueDirtyRef = useRef<Set<string>>(new Set());
  const pushHistory = useWorkflowStore(s => s.pushHistory);
  const renameVariable = useWorkflowStore(s => s.renameVariable);
  const [renameTarget, setRenameTarget] = useState<Variable | null>(null);
  const [renameDraft, setRenameDraft] = useState('');

  const dropEditingValue = React.useCallback((name: string) => {
    editingValuesRef.current.delete(name);
    setEditingValues(prev => {
      if (prev[name] === undefined) return prev;
      const next = { ...prev };
      delete next[name];
      return next;
    });
  }, []);

  const commitValue = React.useCallback((name: string, pending: string) => {
    const rec = useWorkflowStore.getState().variables.find(v => v.name === name);
    const result = coerceVariableValue(pending, rec?.type || 'string');
    if (!result.ok) {
      message.warning(`变量「${name}」的值未保存：${result.error}`);
      return false;
    }
    updateVariable(name, { defaultValue: result.value });
    return true;
  }, [updateVariable]);

  const discardValueEdit = React.useCallback((name: string) => {
    const timer = valueTimersRef.current.get(name);
    if (timer) clearTimeout(timer);
    valueTimersRef.current.delete(name);
    valueDirtyRef.current.delete(name);
    dropEditingValue(name);
  }, [dropEditingValue]);

  const flushValue = React.useCallback((name: string) => {
    const pending = editingValuesRef.current.get(name);
    if (pending === undefined) return;
    const timer = valueTimersRef.current.get(name);
    if (timer) {
      clearTimeout(timer);
      valueTimersRef.current.delete(name);
    }
    dropEditingValue(name);
    commitValue(name, pending);
  }, [dropEditingValue, commitValue]);

  const handleValueChange = React.useCallback((name: string, value: string) => {
    if (!valueDirtyRef.current.has(name)) {
      pushHistory();
      valueDirtyRef.current.add(name);
    }
    editingValuesRef.current.set(name, value);
    setEditingValues(prev => ({ ...prev, [name]: value }));
    const existing = valueTimersRef.current.get(name);
    if (existing) clearTimeout(existing);
    valueTimersRef.current.set(name, setTimeout(() => {
      valueTimersRef.current.delete(name);
      const pending = editingValuesRef.current.get(name);
      dropEditingValue(name);
      if (pending !== undefined) commitValue(name, pending);
    }, VALUE_COMMIT_DELAY));
  }, [dropEditingValue, commitValue, pushHistory]);

  // 组件卸载 / 切换页签时，把还没提交的输入立刻落盘，避免用户刚打完字就丢失
  useEffect(() => {
    const timers = valueTimersRef.current;
    const values = editingValuesRef.current;
    return () => {
      timers.forEach(t => clearTimeout(t));
      timers.clear();
      values.forEach((value, name) => commitValue(name, value));
      values.clear();
    };
  }, [commitValue]);

  const handleCreate = () => {
    const name = newName.trim();
    if (!name) {
      message.warning('请先输入变量名，再按回车或点「新建」');
      nameInputRef.current?.focus?.();
      return;
    }
    // 以前非法名 / 重名都是默默什么都不发生，用户以为按钮坏了；这里给个明确提示
    if (!VARIABLE_NAME_RE.test(name)) {
      message.warning('变量名需以字母、汉字或下划线开头，只能包含字母、数字、汉字和下划线');
      return;
    }
    if (variables.some(v => v.name === name)) {
      message.info(`变量「${name}」已存在`);
      return;
    }
    pushHistory();
    addVariable({ name, type: 'string', defaultValue: '' });
    message.success(`已新建变量「${name}」`);
    setNewName('');
    nameInputRef.current?.focus?.();
  };

  const handleTypeChange = (record: Variable, nextType: Variable['type']) => {
    if (nextType === record.type) return;
    const raw = editingValuesRef.current.has(record.name)
      ? editingValuesRef.current.get(record.name)
      : record.defaultValue;
    const converted = coerceVariableValue(raw, nextType);
    if (!converted.ok) {
      message.warning(`变量「${record.name}」的值不能转换为 ${nextType}：${converted.error}`);
      return;
    }
    discardValueEdit(record.name);
    pushHistory();
    updateVariable(record.name, { type: nextType, defaultValue: converted.value });
    message.success(`变量「${record.name}」已改为 ${nextType}`);
  };

  const openRename = (record: Variable) => {
    setRenameTarget(record);
    setRenameDraft(record.name);
  };

  const commitRename = () => {
    if (!renameTarget) return;
    const oldName = renameTarget.name;
    const newName = renameDraft.trim();
    if (newName === oldName) { setRenameTarget(null); return; }
    if (!newName) { message.warning('请输入新的变量名'); return; }
    if (!VARIABLE_NAME_RE.test(newName)) {
      message.warning('变量名需以字母、汉字或下划线开头，只能包含字母、数字、汉字和下划线');
      return;
    }
    if (variables.some(v => v.name === newName)) { message.info(`变量「${newName}」已存在`); return; }
    pushHistory();
    if (renameVariable(oldName, newName)) {
      message.success(`已重命名为「${newName}」，流程里的 {{${oldName}}} 引用已同步`);
      setRenameTarget(null);
    } else {
      message.error('重命名失败：变量不存在');
    }
  };

  const filtered = React.useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return variables;
    return variables.filter(v => v.name.toLowerCase().includes(q));
  }, [variables, query]);

  const typeColor: Record<string, string> = {
    string: 'var(--accent-text)', number: 'var(--warn-text)', boolean: 'var(--ok-text)',
    object: 'var(--purple-text)', array: 'var(--purple-text)', page: 'var(--cyan-text)', element: 'var(--ok-text)',
  };

  return (
    <>
    <div className="h-full flex flex-col">
      <div className="panel-toolbar">
        <Input
          ref={nameInputRef}
          size="small"
          placeholder="新变量名（支持中文），回车创建"
          value={newName}
          onChange={(e) => setNewName(e.target.value)}
          onPressEnter={handleCreate}
          style={{ width: 190, height: 24 }}
        />
        <Button size="small" type="primary" icon={<PlusOutlined />} onClick={handleCreate} style={{ height: 24, fontSize: 12 }}>
          新建
        </Button>
        <span
          className="rpa-help"
          style={{ fontSize: 11.5, color: 'var(--warn-text)' }}
          title="默认值是每次运行的初值，运行结果不会改写它；运行结果单独显示在「上次运行」列。"
        >
          默认值=每次运行初值（不被运行覆盖）
        </span>
        <div className="flex-1" />
        {variables.length > 4 && (
          <Input
            size="small"
            placeholder="搜索变量"
            prefix={<SearchOutlined style={{ color: 'var(--text-4)', fontSize: 11 }} />}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            allowClear
            style={{ width: 140, height: 24 }}
          />
        )}
        <span className="rpa-help" style={{ fontSize: 11.5 }}>{filtered.length} / {variables.length}</span>
      </div>

      <div className="flex-1 overflow-y-auto">
        {variables.length === 0 ? (
          <div className="rpa-empty">
            <span className="rpa-empty__icon"><DatabaseOutlined /></span>
            <div>还没有变量</div>
            <div className="rpa-help">在上面输入名字按回车即可新建，运行时也会自动登记</div>
          </div>
        ) : (
          <Table
            dataSource={filtered}
            rowKey="name"
            size="small"
            pagination={false}
            columns={[
              {
                title: '变量名',
                dataIndex: 'name',
                key: 'name',
                width: 150,
                render: (name: string) => (
                  <span
                    className="rpa-mono"
                    style={{ color: 'var(--accent-text)', fontSize: 12, cursor: 'pointer' }}
                    title="双击重命名变量（会同步更新 {{引用}}）"
                    onDoubleClick={() => {
                      const rec = variables.find(v => v.name === name);
                      if (rec) openRename(rec);
                    }}
                  >{name}</span>
                ),
              },
              {
                title: '类型',
                dataIndex: 'type',
                key: 'type',
                width: 100,
                render: (type: string, record: Variable) => (type === 'page' || type === 'element' ? (
                  <span
                    className="rpa-tag"
                    style={{ background: `color-mix(in srgb, ${typeColor[type] || 'var(--text-3)'} 14%, transparent)`, color: typeColor[type] || 'var(--text-3)' }}
                    title="网页对象 / 元素对象由对应组件拾取产生，不能在这里手动改类型"
                  >
                    {type}
                  </span>
                ) : (
                  <Select
                    size="small"
                    value={type}
                    options={VARIABLE_TYPE_OPTIONS}
                    style={{ width: 88 }}
                    onChange={(v) => handleTypeChange(record, v as Variable['type'])}
                    title="切换类型会按新类型转换当前默认值"
                  />
                )),
              },
              {
                title: '默认值（每次运行初值）',
                dataIndex: 'defaultValue',
                key: 'defaultValue',
                render: (val: any, record: Variable) => {
                  const displayVal = val != null
                    ? (typeof val === 'object' ? JSON.stringify(val) : String(val))
                    : '';
                  const isComplex = val != null && typeof val === 'object';
                  return (
                    <Input
                      size="small"
                      value={editingValues[record.name] ?? displayVal}
                      onFocus={() => valueDirtyRef.current.delete(record.name)}
                      onChange={(e) => handleValueChange(record.name, e.target.value)}
                      onBlur={() => { flushValue(record.name); valueDirtyRef.current.delete(record.name); }}
                      style={{
                        fontSize: 12,
                        fontFamily: isComplex ? 'var(--font-mono)' : undefined,
                        color: isComplex ? 'var(--purple-text)' : undefined,
                      }}
                      title={isComplex ? displayVal : undefined}
                    />
                  );
                },
              },
              {
                title: '上次运行',
                dataIndex: 'lastValue',
                key: 'lastValue',
                width: 130,
                render: (val: any) => {
                  if (val === undefined) return <span className="rpa-help">—</span>;
                  const text = val === null ? 'null' : typeof val === 'object' ? JSON.stringify(val) : String(val);
                  return (
                    <span
                      className="rpa-mono"
                      title={text}
                      style={{ display: 'inline-block', maxWidth: 120, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', fontSize: 12, color: 'var(--text-2)' }}
                    >
                      {text.slice(0, 200)}
                    </span>
                  );
                },
              },
              {
                title: '',
                key: 'action',
                width: 68,
                render: (_: any, record: Variable) => (
                  <span className="flex items-center">
                    <Button
                      type="text"
                      size="small"
                      icon={<EditOutlined />}
                      title="重命名变量"
                      onClick={() => openRename(record)}
                    />
                    <Popconfirm
                      title={`删除变量「${record.name}」？`}
                      description="流程里引用它的 {{变量}} 会取不到值"
                      okText="删除"
                      cancelText="取消"
                      okButtonProps={{ danger: true }}
                      onConfirm={() => {
                        discardValueEdit(record.name);
                        pushHistory();
                        removeVariable(record.name);
                      }}
                    >
                      <Button type="text" size="small" icon={<DeleteOutlined />} title="删除变量" style={{ color: 'var(--err-text)' }} />
                    </Popconfirm>
                  </span>
                ),
              },
            ]}
          />
        )}
      </div>
    </div>
    <Modal
      open={!!renameTarget}
      title={`重命名变量「${renameTarget?.name || ''}」`}
      okText="重命名"
      cancelText="取消"
      onCancel={() => setRenameTarget(null)}
      onOk={commitRename}
      width={460}
    >
      <Input
        autoFocus
        value={renameDraft}
        onChange={(e) => setRenameDraft(e.target.value)}
        onPressEnter={commitRename}
        placeholder="新的变量名（支持中文）"
      />
      <div className="rpa-help mt-2">
        重命名会同步改写流程配置里对应的 {'{{'}变量{'}}'} 引用；变量的值、类型和保存数据不变。
      </div>
    </Modal>
    </>
  );
};

// ─────────────────────────────────────────────────────────────
// 输出结果：每个节点运行后的返回值
// ─────────────────────────────────────────────────────────────
const RunResultsView: React.FC = () => {
  const runResults = useUIStore(s => s.runResults);
  const selectNode = useWorkflowStore(s => s.selectNode);
  const [expanded, setExpanded] = useState<string | null>(null);

  const copyJson = (obj: any) => {
    try {
      navigator.clipboard?.writeText(JSON.stringify(obj, null, 2)).then(
        () => message.success('已复制 JSON'),
        () => message.warning('复制失败'),
      );
    } catch {
      message.warning('复制失败');
    }
  };

  const renderValue = (v: any) => {
    if (v === undefined) return <span style={{ color: 'var(--text-4)' }}>undefined</span>;
    if (v === null) return <span style={{ color: 'var(--text-4)' }}>null</span>;
    if (typeof v === 'string') return <span style={{ color: 'var(--text-1)' }}>{v.length > 200 ? `${v.slice(0, 200)}…` : v}</span>;
    if (typeof v === 'number') return <span style={{ color: 'var(--warn-text)' }}>{String(v)}</span>;
    if (typeof v === 'boolean') return <span style={{ color: v ? 'var(--ok-text)' : 'var(--err-text)' }}>{String(v)}</span>;
    const json = JSON.stringify(v, null, 2);
    return <span style={{ color: 'var(--purple-text)' }}>{json.length > 300 ? `${json.slice(0, 300)}…` : json}</span>;
  };

  return (
    <div className="h-full flex flex-col">
      <div className="panel-toolbar">
        <span className="rpa-help" style={{ fontSize: 12 }}>
          每一步运行后的返回值（点步骤名可以定位到它）
        </span>
        <div className="flex-1" />
        {runResults.length > 0 && (
          <>
            <span className="rpa-help" style={{ fontSize: 12 }}>{runResults.filter(r => r.status === 'error').length} 个出错</span>
            <Button
              size="small"
              type="text"
              icon={<RollbackOutlined />}
              style={{ color: 'var(--text-3)', fontSize: 12, height: 24 }}
              onClick={() => useUIStore.getState().resetRunResults()}
            >
              清空结果
            </Button>
          </>
        )}
      </div>

      <div className="flex-1 overflow-y-auto">
        {runResults.length === 0 ? (
          <div className="rpa-empty">
            <span className="rpa-empty__icon"><SaveOutlined /></span>
            <div>还没有输出结果</div>
            <div className="rpa-help">运行流程后，这里会列出每一步拿到的数据</div>
          </div>
        ) : (
          runResults.map((r: NodeRunResult) => {
            const isOpen = expanded === r.nodeId;
            return (
              <div key={r.nodeId} style={{ borderBottom: '1px solid var(--border)' }}>
                <div
                  className="flex items-center gap-2 px-3 py-1.5 cursor-pointer"
                  onClick={() => setExpanded(isOpen ? null : r.nodeId)}
                  style={{ background: isOpen ? 'var(--bg-hover)' : 'transparent' }}
                >
                  {r.status === 'ok'
                    ? <CheckCircleFilled style={{ color: 'var(--ok-text)', fontSize: 12 }} />
                    : <CloseCircleFilled style={{ color: 'var(--err-text)', fontSize: 12 }} />}
                  <span
                    className="rpa-mono"
                    style={{ fontSize: 12, color: 'var(--text-1)', fontWeight: 500 }}
                    onClick={(e) => { e.stopPropagation(); selectNode(r.nodeId); }}
                    title="点击定位到这一步"
                  >
                    {r.label}
                  </span>
                  <span className="rpa-tag" style={{ background: 'var(--bg-active)', color: 'var(--text-3)' }}>
                    {r.activityType}
                  </span>
                  <div className="flex-1" />
                  <span style={{ fontSize: 11.5, color: 'var(--text-4)' }}>{r.durationMs}ms</span>
                  <span style={{ fontSize: 12, color: isOpen ? 'var(--accent-text)' : 'var(--text-4)' }}>
                    {isOpen ? '收起' : '展开'}
                  </span>
                </div>

                {isOpen && (
                  <div className="px-3 pb-2 rpa-fade-in rpa-mono" style={{ fontSize: 12 }}>
                    {r.status === 'error' && (
                      <div style={{ color: 'var(--err-text)', marginBottom: 6 }}>✕ {r.error}</div>
                    )}
                    {r.output && Object.keys(r.output).length > 0 ? (
                      <div>
                        {Object.entries(r.output).map(([k, v]) => (
                          <div key={k} className="flex gap-2 py-0.5" style={{ lineHeight: 1.6 }}>
                            <span style={{ color: 'var(--accent-text)', minWidth: 110, flex: 'none' }}>{k}</span>
                            <span style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>{renderValue(v)}</span>
                          </div>
                        ))}
                        <Button
                          size="small"
                          type="text"
                          icon={<ExportOutlined />}
                          style={{ color: 'var(--text-3)', fontSize: 12, marginTop: 4 }}
                          onClick={() => copyJson(r.output)}
                        >
                          复制 JSON
                        </Button>
                      </div>
                    ) : (
                      <div style={{ color: 'var(--text-4)' }}>（这一步没有返回值）</div>
                    )}
                  </div>
                )}
              </div>
            );
          })
        )}
      </div>
    </div>
  );
};

export default OutputPanel;
