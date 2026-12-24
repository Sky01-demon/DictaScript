import React, { useRef, useEffect, useState, useMemo } from 'react';
import { Input, Select, Switch, InputNumber, Button, Tooltip, Empty, Tag, AutoComplete, message, Popconfirm } from 'antd';
import {
  DeleteOutlined,
  InfoCircleOutlined,
  AimOutlined,
  LinkOutlined,
  CopyOutlined,
  EditOutlined,
  PauseCircleOutlined,
  PlayCircleOutlined,
  SettingOutlined,
  CaretRightOutlined,
  CaretDownOutlined,
  BulbOutlined,
} from '@ant-design/icons';
import { useWorkflowStore } from '../../store/workflow-store';
import { useUIStore } from '../../store/ui-store';
import { allActivities, getActivityByType } from '../../activities';
import { ActivityDefinition, PropertySchema, RpaElement } from '../../types';
import { elementRefKey } from '../../engines/element-ref';
import { insertListLoop } from '../../utils/list-loop';
import { removeStepWithConfirm } from '../Layout/use-flow-commands';
import ElementPickerModal from '../ElementPicker/ElementPickerModal';
import DesktopPickerModal from '../DesktopElement/DesktopPickerModal';
import { buildDesktopElement, desktopElementUpdate } from '../../utils/desktop-element';
import { parseFormFields } from '../../engines/ui-dialogs';

const { TextArea } = Input;

/**
 * 开始节点不是组件库里的活动（getActivityByType('start') === undefined），
 * 但它可以像普通节点一样被点击。以前属性面板直接 activity!.properties 会让整页白屏；
 * 这里给它一份只读的展示定义，点击「开始」能稳定打开属性面板。
 */
const START_ACTIVITY: ActivityDefinition = {
  type: 'start',
  label: '开始',
  category: 'flow',
  icon: '▶',
  color: '#16a34a',
  description: '流程的起点。从这里开始执行；开始节点是固定入口，不能禁用或删除。',
  properties: [],
  outputs: [],
};

const DIALOG_FIELD_TYPE_OPTIONS = [
  { value: 'text', label: '文本' },
  { value: 'password', label: '密码' },
  { value: 'number', label: '数字' },
  { value: 'textarea', label: '多行文本' },
  { value: 'select', label: '下拉' },
  { value: 'checkbox', label: '勾选' },
];

interface DialogFormFieldRow {
  label: string;
  type: string;
  defaultValue: string;
  options: string;
  required: boolean;
}

const TRUE_TEXT = /^(是|true|1|y|yes|✓)$/i;

/** 把「自定义对话框」原来的管道分隔文本拆成可编辑行 */
function parseDialogFieldRows(raw: unknown): DialogFormFieldRow[] {
  const out: DialogFormFieldRow[] = [];
  for (const line of String(raw ?? '').split(/\r?\n/)) {
    const text = line.trim();
    if (!text || text.startsWith('#')) continue;
    const parts = text.split('|').map(s => s.trim());
    const type = (parts[1] || 'text').toLowerCase();
    out.push({
      label: parts[0] || '',
      type: DIALOG_FIELD_TYPE_OPTIONS.some(o => o.value === type) ? type : 'text',
      defaultValue: parts[2] || '',
      options: type === 'select' ? (parts[3] || '') : '',
      required: TRUE_TEXT.test((type === 'select' ? parts[4] : parts[3]) || ''),
    });
  }
  return out;
}

/** 可视化编辑完重新写回引擎原有的管道格式，不需要改执行器/旧流程兼容性 */
function serializeDialogFieldRows(rows: DialogFormFieldRow[]): string {
  return rows.map(r => {
    const label = String(r.label || '').replace(/\|/g, '／');
    const def = String(r.defaultValue || '').replace(/\|/g, '／');
    const options = String(r.options || '').replace(/\|/g, '／');
    if (r.type === 'select') return [label, r.type, def, options, r.required ? '是' : ''].join('|');
    return [label, r.type, def, r.required ? '是' : ''].join('|');
  }).join('\n');
}

/**
 * 「自定义对话框」的字段可视化编辑器：一行一个字段，不用再记「标签|类型|默认值|选项|必填」
 * 的竖线格式；仍然写回同一份 fields 文本，运行时/旧流程无需变化。
 */
const DialogFormFieldsEditor: React.FC<{
  value: unknown;
  onChange: (value: string) => void;
}> = ({ value, onChange }) => {
  const rows = parseDialogFieldRows(value);
  const parsed = parseFormFields(value);
  const commit = (next: DialogFormFieldRow[]) => onChange(serializeDialogFieldRows(next));
  const patch = (index: number, changes: Partial<DialogFormFieldRow>) =>
    commit(rows.map((r, i) => (i === index ? { ...r, ...changes } : r)));
  const addField = () => {
    const used = new Set(rows.map(r => r.label));
    let n = rows.length + 1;
    let label = `字段${n}`;
    while (used.has(label)) label = `字段${++n}`;
    commit([...rows, { label, type: 'text', defaultValue: '', options: '', required: false }]);
  };
  const move = (index: number, delta: number) => {
    const to = index + delta;
    if (to < 0 || to >= rows.length) return;
    const next = [...rows];
    const [item] = next.splice(index, 1);
    next.splice(to, 0, item);
    commit(next);
  };

  return (
    <div className="dialog-fields-editor">
      <div className="rpa-help" style={{ marginBottom: 6 }}>
        一行一个字段；填标签、类型和默认值即可。字段标签会成为变量：{`{{formResult.字段标签}}`}。
      </div>
      {rows.length === 0 && (
        <div className="rpa-help" style={{ padding: '6px 0' }}>还没有字段，点下面的「添加字段」开始。</div>
      )}
      {rows.map((r, i) => (
        <div key={i} className="dialog-field-row" style={{ marginBottom: 6 }}>
          <div style={{ display: 'flex', gap: 4, alignItems: 'center' }}>
            <Input
              size="small"
              value={r.label}
              placeholder="字段标签"
              style={{ flex: '1 1 95px', minWidth: 70 }}
              onChange={(e) => patch(i, { label: e.target.value })}
            />
            <Select
              size="small"
              value={r.type}
              style={{ width: 88, flex: '0 0 auto' }}
              options={DIALOG_FIELD_TYPE_OPTIONS}
              onChange={(type) => patch(i, { type: String(type) })}
            />
            <Button
              type="text"
              size="small"
              title="上移"
              disabled={i === 0}
              onClick={() => move(i, -1)}
            >↑</Button>
            <Button
              type="text"
              size="small"
              title="下移"
              disabled={i === rows.length - 1}
              onClick={() => move(i, 1)}
            >↓</Button>
            <Button
              type="text"
              size="small"
              danger
              icon={<DeleteOutlined />}
              title="删除字段"
              onClick={() => commit(rows.filter((_, j) => j !== i))}
            />
          </div>
          <div style={{ display: 'flex', gap: 4, alignItems: 'center', marginTop: 4 }}>
            {r.type === 'select' ? (
              <>
                <Input
                  size="small"
                  value={r.defaultValue}
                  placeholder="默认选项"
                  style={{ flex: '1 1 80px', minWidth: 60 }}
                  onChange={(e) => patch(i, { defaultValue: e.target.value })}
                />
                <Input
                  size="small"
                  value={r.options}
                  placeholder="选项，用逗号分隔：苹果,橘子,香蕉"
                  style={{ flex: '1.6 1 130px', minWidth: 100 }}
                  onChange={(e) => patch(i, { options: e.target.value })}
                />
              </>
            ) : r.type === 'checkbox' ? (
              <Select
                size="small"
                value={TRUE_TEXT.test(r.defaultValue) ? '是' : '否'}
                style={{ width: 74 }}
                options={[{ value: '是', label: '默认勾选' }, { value: '否', label: '默认不勾' }]}
                onChange={(v) => patch(i, { defaultValue: v === '是' ? '是' : '否' })}
              />
            ) : (
              <Input
                size="small"
                value={r.defaultValue}
                placeholder={r.type === 'password' ? '默认值（可留空）' : '默认值（可留空）'}
                style={{ flex: '1 1 140px', minWidth: 100 }}
                onChange={(e) => patch(i, { defaultValue: e.target.value })}
              />
            )}
            <span className="rpa-help" style={{ whiteSpace: 'nowrap' }}>必填</span>
            <Switch size="small" checked={r.required} onChange={(v) => patch(i, { required: !!v })} />
          </div>
        </div>
      ))}
      <Button type="dashed" size="small" onClick={addField} style={{ width: '100%' }}>＋ 添加字段</Button>
      {parsed.errors.length > 0 && (
        <div style={{ color: 'var(--err-text)', fontSize: 11, marginTop: 5 }}>
          {parsed.errors.slice(0, 3).join('；')}
        </div>
      )}
    </div>
  );
};

/**
 * 引擎会把每个组件的输出也存成变量（名字形如 browser_getPage_page），这些是**自动生成的**，
 * 不是用户起的对象变量。它们不该出现在「页面/存为变量」候选项里（真机上会把下拉列表撑成一串噪声）。
 */
function isAutoGeneratedVar(name: string): boolean {
  return allActivities.some(a => name.startsWith(`${a.type.replace(/\./g, '_')}_`));
}

/** 「高级设置」默认收起：绝大多数时候用户只改基本设置 */
const DEFAULT_OPEN_GROUPS = ['基本设置'];

const PropertiesPanel: React.FC = () => {
  const selectedNodeId = useWorkflowStore(s => s.selectedNodeId);
  const nodes = useWorkflowStore(s => s.nodes);
  const updateNodeData = useWorkflowStore(s => s.updateNodeData);
  const removeNode = useWorkflowStore(s => s.removeNode);
  const pushHistory = useWorkflowStore(s => s.pushHistory);
  const variables = useWorkflowStore(s => s.variables);
  const addVariable = useWorkflowStore(s => s.addVariable);
  const elements = useWorkflowStore(s => s.elements);
  const addElement = useWorkflowStore(s => s.addElement);
  const updateElement = useWorkflowStore(s => s.updateElement);
  const duplicateNode = useWorkflowStore(s => s.duplicateNode);
  const duplicateStep = useWorkflowStore(s => s.duplicateStep);
  const toggleNodeDisabled = useWorkflowStore(s => s.toggleNodeDisabled);
  const renameNode = useWorkflowStore(s => s.renameNode);
  const selectNode = useWorkflowStore(s => s.selectNode);
  const addLog = useUIStore(s => s.addLog);
  // 清单模式下的删除 / 副本要自动接好上下游连线，和画布上的语义不同
  const isList = useUIStore(s => s.editMode) === 'list';

  /**
   * 可供「页面」字段选用的网页对象变量名：
   *  - 已登记的 page 类型变量；
   *  - 流程里「获取网页对象」节点声明的变量名（老流程没有登记也能选到）。
   */
  const pageVarNames = React.useMemo(() => {
    const names = new Set<string>();
    // 只收用户自己起的网页对象变量（排除 engine 自动生成的输出变量）
    variables.filter(v => v.type === 'page' && !isAutoGeneratedVar(v.name)).forEach(v => names.add(v.name));
    nodes.forEach(n => {
      const d: any = n.data || {};
      if (d.activityType !== 'browser.getPage') return;
      const nm = String(d.config?.variableName || '').trim();
      if (/^[A-Za-z_][A-Za-z0-9_]*$/.test(nm)) names.add(nm);
    });
    return Array.from(names);
  }, [variables, nodes]);

  // 哪个元素字段正在拾取 / 哪些字段切到了「手写选择器」
  const [pickingProp, setPickingProp] = useState<string | null>(null);
  // 桌面元素（UIA）拾取弹窗：记录正在编辑的字段与要更新的已有元素
  const [desktopPicking, setDesktopPicking] = useState<{ prop: string; existing: RpaElement | null } | null>(null);
  const [customMode, setCustomMode] = useState<Record<string, boolean>>({});
  // 收起的属性分组
  const [collapsedGroups, setCollapsedGroups] = useState<string[]>(['高级设置', '其他']);
  const [renaming, setRenaming] = useState(false);
  const [labelDraft, setLabelDraft] = useState('');

  // One undo step per (node, property) edit session instead of per keystroke
  const editHistoryKeyRef = useRef<string | null>(null);
  useEffect(() => {
    editHistoryKeyRef.current = null;
    setRenaming(false);
  }, [selectedNodeId]);

  const selectedNode = nodes.find(n => n.id === selectedNodeId);

  /** 文本属性输入不再用「修改后才压快照」的写法：这样 undo 会先回到刚改完的同一状态。
   *  每个 (节点, 字段) 第一次改动前压一次快照，连续输入只留一步，第一次 Ctrl+Z 就能撤销。 */
  const historyTimersRef = useRef(new Map<string, ReturnType<typeof setTimeout>>());
  /** 「存为变量」字段的登记防抖定时器（按 activityType 一把） */
  const variableNameTimersRef = useRef(new Map<string, ReturnType<typeof setTimeout>>());

  // 切换节点/组件卸载：把没到点的撤销快照立刻落盘，避免末段输入无法撤销
  useEffect(() => () => {
    historyTimersRef.current.forEach((t) => clearTimeout(t));
    historyTimersRef.current.clear();
  }, [selectedNodeId]);
  // 组件卸载：把「存为变量」登记定时器一并清掉
  useEffect(() => {
    const timers = variableNameTimersRef.current;
    return () => { timers.forEach((t) => clearTimeout(t)); timers.clear(); };
  }, []);

  if (!selectedNode) {
    return (
      <div className="flex flex-col h-full">
        <div className="rpa-empty">
          <span className="rpa-empty__icon"><SettingOutlined /></span>
          <div style={{ color: 'var(--text-2)', fontSize: 13 }}>选中一个步骤，在这里设置参数</div>
          <div className="rpa-help">
            右键可以重命名、复制、禁用
            <br />
            按 <span className="rpa-kbd">F2</span> 也能改名
          </div>
        </div>
      </div>
    );
  }

  const activityType = (selectedNode.data as any).activityType;
  const config = (selectedNode.data as any).config || {};
  const nodeLabel = (selectedNode.data as any).label || '';
  const isDisabled = (selectedNode.data as any).disabled === true;
  const isStart = selectedNode.id === 'start' || activityType === 'start';
  const unknownType = String(activityType || '(空)');
  const activity: ActivityDefinition = getActivityByType(activityType) || (isStart ? START_ACTIVITY : {
    type: activityType || 'unknown',
    label: `未知组件（${unknownType}）`,
    category: 'system',
    icon: '❓',
    color: '#768196',
    description: `流程引用了未注册的组件类型「${unknownType}」。它的参数无法编辑；请安装来源版本或检查导入的流程文件。`,
    properties: [],
    outputs: [],
  });

  /**
   * 更新节点配置。
   *
   * 关键坑：config 是本次渲染从 store 读到的**快照**，连续调用两次时第二次仍基于旧快照，
   * 会把第一次的写入覆盖掉（如「拾取」需同时填 selector + selectorType，结果只剩后者）。
   * 因此这里接受「单个属性」或「多个属性对象」，一次提交合并结果。
   */
  const handleConfigChange = (propNameOrPatch: string | Record<string, any>, value?: any) => {
    const patch = typeof propNameOrPatch === 'string'
      ? { [propNameOrPatch]: value }
      : propNameOrPatch;
    // 非文本写入（拾取/下拉/开关/按钮插入变量）立即生效，先把还没到点的文本撤销快照冲掉，保持历史顺序正确
    historyTimersRef.current.forEach((t) => clearTimeout(t));
    historyTimersRef.current.clear();
    const sessionKey = `${selectedNode.id}:${Object.keys(patch).join(',')}`;
    if (editHistoryKeyRef.current !== sessionKey) {
      editHistoryKeyRef.current = sessionKey;
      pushHistory();
    }
    // 从 store 取最新 config 再合并：防止闭包里的旧快照把别的字段覆盖掉
    const latest: any = (useWorkflowStore.getState().nodes.find(n => n.id === selectedNode.id)?.data as any)?.config || {};
    updateNodeData(selectedNode.id, {
      config: { ...latest, ...patch },
    });
  };

  /**
   * 文本类输入的防抖写入：值立刻进 store（输入框受控、显示无延迟，不会丢字），
   * 但撤销快照（pushHistory，代价是序列化整个流程）每字段 300ms 防抖 —— 连打一串字只留一步。
   */
  const flushHistoryTimers = () => {
    historyTimersRef.current.forEach((t) => clearTimeout(t));
    historyTimersRef.current.clear();
    // 一次聚焦输入结束 = 一次编辑会话；之后再改同一字段应重新压快照。
    // 否则 undo 后再编辑会复用旧 key，不压新快照，Ctrl+Y 还能回到 undo 前的旧状态。
    editHistoryKeyRef.current = null;
  };

  const handleTextChange = (propName: string, val: string) => {
    const sessionKey = `${selectedNode.id}:${propName}`;
    if (editHistoryKeyRef.current !== sessionKey) {
      editHistoryKeyRef.current = sessionKey;
      pushHistory();
    }
    const latest: any = (useWorkflowStore.getState().nodes.find(n => n.id === selectedNode.id)?.data as any)?.config || {};
    updateNodeData(selectedNode.id, { config: { ...latest, [propName]: val } });
  };

  const commitRename = () => {
    const next = labelDraft.trim();
    if (next && next !== nodeLabel) {
      pushHistory();
      renameNode(selectedNode.id, next);
    }
    setRenaming(false);
  };

  /**
   * 「元素对象」字段（影刀式）：
   *  - 默认指向元素库里的一个**元素对象引用**（elementId）——重拾一次，所有引用它的组件同时生效；
   *  - 也可切到「手写选择器」直接写 CSS/XPath，或写 {{元素变量}}（「获取元素对象」产出的元素对象）；
   *  - 写入时一次提交 elementId + selector，避免旧快照互相覆盖。
   */
  const renderElementField = (prop: PropertySchema) => {
    const refKey = elementRefKey(prop.name);
    const refId: string | undefined = config[refKey];
    const refEl: RpaElement | undefined = refId ? elements.find(e => e.id === refId) : undefined;
    const rawValue: string = config[prop.name] ?? '';
    const isVariable = typeof rawValue === 'string' && /^\s*\{\{/.test(rawValue);
    const showCustom = customMode[prop.name] === true || isVariable || (!refId && !!rawValue);
    const typeProp = activity!.properties.find(p => p.name === `${prop.name}Type`) || activity!.properties.find(p => p.name === 'selectorType');

    const applyElement = (el: RpaElement) => {
      const patch: Record<string, any> = { [refKey]: el.id, [prop.name]: el.selector };
      if (typeProp) patch[typeProp.name] = el.selectorType;
      handleConfigChange(patch);
    };

    return (
      <div>
        <Select
          size="small"
          style={{ width: '100%' }}
          value={refId}
          allowClear
          placeholder="选择元素对象（元素库，可被多个组件引用）"
          options={elements.map(el => ({
            label: (
              <span className="flex items-center gap-2">
                <span style={{ flex: 1, overflow: 'hidden', textOverflow: 'ellipsis' }}>{el.name}</span>
                <span style={{ fontSize: 10, color: 'var(--text-4)', fontFamily: 'var(--font-mono)' }}>
                  {el.selector.length > 22 ? `${el.selector.slice(0, 22)}…` : el.selector}
                </span>
              </span>
            ),
            value: el.id,
          }))}
          notFoundContent={<span style={{ color: 'var(--text-3)', fontSize: 12 }}>元素库为空，点「🎯 拾取」保存一个元素对象</span>}
          onChange={(id: any) => {
            const el = id ? elements.find(e => e.id === id) : undefined;
            if (el) applyElement(el);
            else handleConfigChange({ [refKey]: undefined });
          }}
        />
        {refEl && (
          <div className="flex items-center gap-1.5 mt-1.5 flex-wrap">
            <Tag
              color="green"
              style={{ marginInlineEnd: 0, maxWidth: 220, overflow: 'hidden', textOverflow: 'ellipsis' }}
              icon={<LinkOutlined />}
            >
              {refEl.name}
            </Tag>
            {refEl.similar && (
              <Tag color="purple" style={{ marginInlineEnd: 0 }}>相似元素组 {refEl.similarCount ? `· ${refEl.similarCount} 个` : ''}</Tag>
            )}
            <div className="flex-1" />
            {refEl.similar && (
              <Tooltip title="影刀式列表循环：在它前面插入 For 循环（次数=该元素在页面上的实际数量），本节点「取第几个」自动写成 {{i + 1}}，逐个操作列表项">
                <Button
                  size="small"
                  type="link"
                  className="p-0"
                  style={{ fontSize: 11, color: 'var(--warn-text)' }}
                  onClick={() => {
                    const r = insertListLoop(selectedNode.id, prop.name);
                    if (r.ok) message.success(`已插入列表循环：循环次数 ${r.countExpr}，本节点「取第几个」= {{${r.variable} + 1}}`);
                    else message.warning(r.reason || '插入列表循环失败');
                  }}
                >
                  插入列表循环
                </Button>
              </Tooltip>
            )}
            <Tooltip title="重拾并更新这个元素对象：所有引用它的组件都会跟着变">
              <Button size="small" type="link" className="p-0" style={{ fontSize: 11, color: 'var(--ok-text)' }} onClick={() => setPickingProp(prop.name)}>
                重拾
              </Button>
            </Tooltip>
            <Tooltip title="解除引用，改为本节点自己写选择器">
              <Button size="small" type="link" className="p-0" style={{ fontSize: 11, color: 'var(--err-text)' }} onClick={() => { setCustomMode(m => ({ ...m, [prop.name]: true })); handleConfigChange({ [refKey]: undefined }); }}>
                解除
              </Button>
            </Tooltip>
          </div>
        )}
        {refEl && (
          <div className="rpa-mono mt-1 truncate" style={{ fontSize: 10.5, color: 'var(--text-4)' }} title={refEl.selector}>
            {refEl.selector}
          </div>
        )}
        {refId && !refEl && (
          <div className="text-xs mt-1" style={{ color: 'var(--err-text)' }}>
            ⚠️ 引用的元素对象已不在元素库（可能被删除），请重新选择或拾取
          </div>
        )}
        <div className="flex gap-1.5 mt-1.5 items-center">
          <Button
            size="small"
            icon={<AimOutlined />}
            style={{ color: 'var(--accent-text)', borderColor: 'color-mix(in srgb, var(--accent) 45%, transparent)', background: 'var(--accent-soft)' }}
            onClick={() => setPickingProp(prop.name)}
          >
            {refEl ? '重拾元素' : '拾取元素'}
          </Button>
          <Button
            size="small"
            type="text"
            className="p-0"
            style={{ fontSize: 11, color: 'var(--text-3)' }}
            onClick={() => setCustomMode(m => ({ ...m, [prop.name]: !showCustom }))}
          >
            {showCustom ? '收起自定义选择器' : '自定义选择器 / 变量'}
          </Button>
        </div>
        {showCustom && (
          <div className="flex gap-1 mt-1.5">
            <Input
              size="small"
              value={rawValue}
              placeholder={prop.placeholder || '#id 或 //div，也可写 {{元素变量}}'}
              onChange={(e) => handleTextChange(prop.name, e.target.value)}
              style={{ flex: 1, fontFamily: 'var(--font-mono)', fontSize: 11.5 }}
            />
            {typeProp?.type === 'select' && (
              <Select
                size="small"
                style={{ width: 84 }}
                value={config[typeProp.name] || typeProp.defaultValue || 'css'}
                options={[...(typeProp.options || [])]}
                onChange={(v) => handleConfigChange(typeProp.name, v)}
              />
            )}
          </div>
        )}
        <ElementPickerModal
          open={pickingProp === prop.name}
          targetElement={refEl || null}
          onClose={() => setPickingProp(null)}
          onFill={(selector, selectorType, el) => {
            const patch: Record<string, any> = { [prop.name]: selector };
            if (typeProp) patch[typeProp.name] = selectorType;
            if (el) patch[refKey] = el.id;      // 拾取即引用元素对象
            else patch[refKey] = undefined;     // 仅填入选择器
            handleConfigChange(patch);
            setCustomMode(m => ({ ...m, [prop.name]: !el }));
          }}
        />
      </div>
    );
  };

  /**
   * 桌面元素字段（type: desktopElement）：
   *  - 引用元素库里 kind=desktop 的元素对象（elementId）；
   *  - 「拾取桌面元素」= 倒计时抓取鼠标下的 UIA 控件并保存到元素库；
   *  - 已有的桌面元素可「重拾」更新，所有引用它的组件同时生效。
   */
  const renderDesktopElementField = (prop: PropertySchema) => {
    const refKey = elementRefKey(prop.name); // element → elementId
    const refId: string | undefined = config[refKey];
    const refEl = refId ? elements.find(e => e.id === refId) : undefined;
    const desktopEls = elements.filter(e => e.kind === 'desktop' && !!e.desktop);

    const applyElementRef = (el: RpaElement) => {
      handleConfigChange({ [refKey]: el.id });
    };

    return (
      <div>
        <Select
          size="small"
          style={{ width: '100%' }}
          value={refId}
          allowClear
          placeholder="选择桌面元素（元素库，可被多个组件引用）"
          options={desktopEls.map(el => ({
            label: (
              <span className="flex items-center gap-2">
                <span style={{ flex: 1, overflow: 'hidden', textOverflow: 'ellipsis' }}>{el.name}</span>
                <span style={{ fontSize: 10, color: 'var(--text-4)', fontFamily: 'var(--font-mono)' }}>
                  {el.desktopInfo?.controlType || '桌面元素'}
                </span>
              </span>
            ),
            value: el.id,
          }))}
          notFoundContent={<span style={{ color: 'var(--text-3)', fontSize: 12 }}>还没有桌面元素，点下面「拾取桌面元素」抓一个</span>}
          onChange={(id: any) => {
            if (id) {
              const el = elements.find(e => e.id === id);
              if (el) applyElementRef(el);
            } else {
              handleConfigChange({ [refKey]: undefined });
            }
          }}
        />
        {refEl && (
          <div className="flex items-center gap-1.5 mt-1.5 flex-wrap">
            <Tag color="green" style={{ marginInlineEnd: 0, maxWidth: 220, overflow: 'hidden', textOverflow: 'ellipsis' }} icon={<LinkOutlined />}>
              {refEl.name}
            </Tag>
            {refEl.desktopInfo?.controlType && <Tag style={{ marginInlineEnd: 0 }}>{refEl.desktopInfo.controlType}</Tag>}
            {refEl.desktopInfo?.windowTitle && (
              <Tag style={{ marginInlineEnd: 0, maxWidth: 180, overflow: 'hidden', textOverflow: 'ellipsis' }} title={refEl.desktopInfo.windowTitle}>
                🪟 {refEl.desktopInfo.windowTitle}
              </Tag>
            )}
            <div className="flex-1" />
            <Tooltip title="重拾并更新这个桌面元素：所有引用它的组件都会跟着变">
              <Button size="small" type="link" className="p-0" style={{ fontSize: 11, color: 'var(--ok-text)' }} onClick={() => setDesktopPicking({ prop: prop.name, existing: refEl })}>
                重拾
              </Button>
            </Tooltip>
            <Tooltip title="解除引用，改为本节点自己内联描述符（一般用不到）">
              <Button size="small" type="link" className="p-0" style={{ fontSize: 11, color: 'var(--err-text)' }} onClick={() => handleConfigChange({ [refKey]: undefined })}>
                解除
              </Button>
            </Tooltip>
          </div>
        )}
        {refEl && (
          <div className="rpa-mono mt-1 truncate" style={{ fontSize: 10.5, color: 'var(--text-4)' }} title={refEl.selector}>
            {refEl.selector}
          </div>
        )}
        {refId && !refEl && (
          <div className="text-xs mt-1" style={{ color: 'var(--err-text)' }}>
            ⚠️ 引用的桌面元素已不在元素库（可能被删除），请重新选择或拾取
          </div>
        )}
        <div className="flex gap-1.5 mt-1.5 items-center flex-wrap">
          <Button
            size="small"
            icon={<AimOutlined />}
            style={{ color: 'var(--accent-text)', borderColor: 'color-mix(in srgb, var(--accent) 45%, transparent)', background: 'var(--accent-soft)' }}
            onClick={() => setDesktopPicking({ prop: prop.name, existing: null })}
          >
            {refEl ? '重新拾取' : '拾取桌面元素'}
          </Button>
          <span className="rpa-help">抓取鼠标下的 UIA 控件；抓取时本窗口会暂时最小化</span>
        </div>
        <DesktopPickerModal
          open={desktopPicking?.prop === prop.name}
          existing={desktopPicking?.existing || null}
          onClose={() => setDesktopPicking(null)}
          onSave={({ name, result, existingId }) => {
            if (existingId) {
              const patch = desktopElementUpdate(result, name);
              updateElement(existingId, patch);
              const merged = { ...(elements.find(e => e.id === existingId) as RpaElement), ...patch, id: existingId, name } as RpaElement;
              applyElementRef(merged);
            } else {
              const el = buildDesktopElement(name, result);
              addElement(el);
              applyElementRef(el);
            }
            setDesktopPicking(null);
          }}
        />
      </div>
    );
  };

  // Group properties
  const groupedProps: Record<string, PropertySchema[]> = {};
  activity!.properties.forEach(p => {
    const group = p.group || '其他';
    if (!groupedProps[group]) groupedProps[group] = [];
    groupedProps[group].push(p);
  });

  /** 变量插入按钮：把 {{变量名}} 插进当前字段，免得用户背变量名 */
  const renderVarChips = (prop: PropertySchema, includeExpression = true) => {
    const names = variables
      .filter(v => !isAutoGeneratedVar(v.name))
      .map(v => v.name);
    if (names.length === 0) return null;
    return (
      <div className="flex flex-wrap gap-1 mt-1.5">
        {names.slice(0, 12).map(name => (
          <button
            key={name}
            className="px-1.5 h-[18px] rounded"
            style={{
              background: 'var(--accent-soft)',
              border: '1px solid color-mix(in srgb, var(--accent) 30%, transparent)',
              color: 'var(--accent-text)',
              fontSize: 10,
              fontFamily: 'var(--font-mono)',
            }}
            onClick={() => handleConfigChange(prop.name, `{{${name}}}`)}
            title={includeExpression ? `插入 {{${name}}}` : name}
          >
            {name}
          </button>
        ))}
        {names.length > 12 && <span className="rpa-help">+{names.length - 12}</span>}
      </div>
    );
  };

  const renderPropertyField = (prop: PropertySchema) => {
    const value = config[prop.name] ?? prop.defaultValue ?? '';

    /**
     * 「存为变量」（获取网页对象 / 获取元素对象）：
     * 改名时顺手把变量登记成网页/元素对象类型 —— 这样其它组件的「页面」字段
     * 才能在下拉里选到它（影刀同款：对象变量要能跨组件传递）。
     */
    if (prop.name === 'variableName' && (activityType === 'browser.getPage' || activityType === 'browser.getElement')) {
      const objType = activityType === 'browser.getPage' ? 'page' : 'element';
      const label = objType === 'page' ? '网页对象' : '元素对象';
      const registerObjVariable = (raw: string) => {
        const name = String(raw || '').trim();
        if (name && /^[A-Za-z_][A-Za-z0-9_]*$/.test(name) && !useWorkflowStore.getState().variables.some(x => x.name === name)) {
          addVariable({ name, type: objType, description: `${label}（${activityType === 'browser.getPage' ? '获取网页对象' : '获取元素对象'}）` });
        }
      };
      const onChangeName = (v: string) => {
        handleTextChange(prop.name, v);
        clearTimeout(variableNameTimersRef.current.get(activityType));
        variableNameTimersRef.current.set(activityType, setTimeout(() => registerObjVariable(v), 300));
      };
      return (
        <div>
          <AutoComplete
            size="small"
            value={String(value ?? '')}
            options={variables.filter(v => v.type === objType && !isAutoGeneratedVar(v.name)).map(v => ({ value: v.name }))}
            placeholder={prop.placeholder || (objType === 'page' ? 'page' : 'element')}
            onChange={onChangeName}
            onBlur={(e: any) => onChangeName(e?.target?.value ?? String(value ?? ''))}
            style={{ width: '100%' }}
          />
          <div className="rpa-help mt-1">
            后续组件的「页面」字段可直接选这个{label}变量传递
          </div>
        </div>
      );
    }

    if (activityType === 'dialog.form' && prop.name === 'fields') {
      return (
        <DialogFormFieldsEditor
          value={value}
          onChange={(next) => handleTextChange(prop.name, next)}
        />
      );
    }

    switch (prop.type) {
      case 'string':
        return (
          <Input
            size="small"
            value={value}
            placeholder={prop.placeholder}
            onChange={(e) => handleTextChange(prop.name, e.target.value)}
            onBlur={flushHistoryTimers}
          />
        );

      case 'number':
        return (
          <InputNumber
            size="small"
            value={value}
            placeholder={prop.placeholder}
            onChange={(val) => handleConfigChange(prop.name, val)}
            style={{ width: '100%' }}
          />
        );

      case 'boolean':
        return (
          <div className="flex items-center gap-2">
            <Switch
              size="small"
              checked={!!value}
              onChange={(checked) => handleConfigChange(prop.name, checked)}
            />
            <span className="rpa-help">{value ? '已开启' : '已关闭'}</span>
          </div>
        );

      case 'textarea':
        // SQL / 邮件正文 / 多行路径这类字段：单行输入框放不下，用多行文本框（高度跟着内容长）
        return (
          <Input.TextArea
            size="small"
            value={value}
            placeholder={prop.placeholder}
            autoSize={{ minRows: 3, maxRows: 10 }}
            onChange={(e) => handleTextChange(prop.name, e.target.value)}
            onBlur={flushHistoryTimers}
            style={{ fontFamily: prop.name === 'sql' ? 'var(--font-mono)' : undefined, fontSize: 12 }}
          />
        );

      case 'select':
        return (
          <Select
            size="small"
            value={value}
            onChange={(val) => handleConfigChange(prop.name, val)}
            options={[...(prop.options || [])]}
            style={{ width: '100%' }}
          />
        );

      case 'expression':
      case 'variable':
        return (
          <div>
            <Input
              size="small"
              value={value}
              placeholder={prop.placeholder || '{{变量名}}'}
              onChange={(e) => handleTextChange(prop.name, e.target.value)}
              onBlur={flushHistoryTimers}
              style={{ fontFamily: 'var(--font-mono)', fontSize: 11.5 }}
            />
            {renderVarChips(prop)}
          </div>
        );

      case 'element':
      case 'selector': // 历史类型：行为与 element 相同
        return renderElementField(prop);

      case 'desktopElement':
        return renderDesktopElementField(prop);

      // 「网页对象」字段（影刀式）：默认用当前网页对象，或选一个网页对象变量传递
      case 'page': {
        const raw = typeof value === 'string' ? value : '';
        const trimmed = raw.trim();
        const isVar = /^\{\{/.test(trimmed);
        const known = trimmed === '' || pageVarNames.some(n => `{{${n}}}` === trimmed);
        const shownNames = pageVarNames.slice(0, 2).map(n => `{{${n}}}`).join(' / ') + (pageVarNames.length > 2 ? ' 等' : '');
        const autoLabel = pageVarNames.length > 0
          ? `自动：本次流程获取的网页对象 ${shownNames} → 当前网页对象`
          : '自动：当前网页对象（打开/拾取/切换的页面）';
        const options = [
          { label: autoLabel, value: '' },
          ...pageVarNames.map(n => ({ label: `网页对象变量 {{${n}}}`, value: `{{${n}}}` })),
          ...(isVar && !known ? [{ label: `自定义：${trimmed}`, value: trimmed }] : []),
        ];
        return (
          <div>
            <Select
              size="small"
              style={{ width: '100%' }}
              value={known ? trimmed : (isVar ? trimmed : undefined)}
              options={options}
              placeholder="当前网页对象（自动）"
              onChange={(v) => handleConfigChange(prop.name, v)}
            />
            {pageVarNames.length === 0 && (
              <div className="rpa-help mt-1">
                还没有网页对象变量：先用「获取网页对象」节点并在「存为变量」里起个名字（如 page）
              </div>
            )}
          </div>
        );
      }

      case 'code':
        return (
          <TextArea
            rows={3}
            value={value}
            placeholder={prop.placeholder}
            onChange={(e) => handleTextChange(prop.name, e.target.value)}
            onBlur={flushHistoryTimers}
            style={{ fontFamily: 'var(--font-mono)', fontSize: 11.5 }}
          />
        );

      default:
        return (
          <Input
            size="small"
            value={value}
            onChange={(e) => handleTextChange(prop.name, e.target.value)}
            onBlur={flushHistoryTimers}
          />
        );
    }
  };

  const groups = Object.entries(groupedProps);

  return (
    <div className="flex flex-col h-full">
      {/* 头部：图标 + 名字（点了能改）+ 这一步的常用操作 */}
      <div className="prop-head" style={{ '--c': activity!.color } as React.CSSProperties}>
        <span className="prop-head__icon tint">
          {activity!.icon}
        </span>
        <div className="flex-1 min-w-0">
          {renaming ? (
            <Input
              size="small"
              autoFocus
              value={labelDraft}
              onChange={(e) => setLabelDraft(e.target.value)}
              onBlur={commitRename}
              onPressEnter={commitRename}
              placeholder="步骤名称"
            />
          ) : (
            <Tooltip title="点击重命名这一步（F2）">
              <div
                className="prop-head__name"
                onClick={() => { setLabelDraft(nodeLabel); setRenaming(true); }}
              >
                {nodeLabel || '未命名步骤'}
              </div>
            </Tooltip>
          )}
          <div className="prop-head__type">
            {activity!.label}
            {isDisabled && <span style={{ color: 'var(--warn-text)' }}> · 已禁用</span>}
          </div>
        </div>
        <Tooltip title="重命名 (F2)">
          <Button type="text" size="small" icon={<EditOutlined />} style={{ color: 'var(--text-3)' }} onClick={() => { setLabelDraft(nodeLabel); setRenaming(true); }} />
        </Tooltip>
        {!isStart && (
          <>
            <Tooltip title={isDisabled ? '启用这一步' : '禁用：运行时跳过这一步'}>
              <Button
                type="text"
                size="small"
                icon={isDisabled ? <PlayCircleOutlined /> : <PauseCircleOutlined />}
                style={{ color: isDisabled ? 'var(--warn-text)' : 'var(--text-3)' }}
                onClick={() => toggleNodeDisabled(selectedNode.id)}
              />
            </Tooltip>
            <Tooltip title={isList ? '创建副本（插在这一步后面）' : '创建副本'}>
              <Button type="text" size="small" icon={<CopyOutlined />} style={{ color: 'var(--text-3)' }} onClick={() => { if (isList) duplicateStep(selectedNode.id); else duplicateNode(selectedNode.id); }} />
            </Tooltip>
            <Popconfirm
              title="删除这一步？"
              description={isList ? '上下游会自动接上（可以撤销）' : '与它相连的连线会一起删掉（可撤销）'}
              okText="删除"
              okButtonProps={{ danger: true }}
              cancelText="取消"
              onConfirm={() => {
                if (isList) removeStepWithConfirm(selectedNode.id);
                else { removeNode(selectedNode.id); selectNode(null); }
              }}
            >
              <Tooltip title="删除">
                <Button type="text" size="small" icon={<DeleteOutlined />} style={{ color: 'var(--err-text)' }} />
              </Tooltip>
            </Popconfirm>
          </>
        )}
      </div>

      {/* 这一步是干什么的 */}
      <div className="prop-desc">
        <BulbOutlined style={{ color: 'var(--warn-text)', marginRight: 6 }} />
        {activity!.description}
      </div>

      {/* 属性 */}
      <div className="flex-1 overflow-y-auto" style={{ paddingTop: 4 }}>
        {groups.length === 0 && (
          <div className="rpa-empty" style={{ height: 140 }}>
            <div>这个组件没有需要填的参数</div>
            <div className="rpa-help">直接放进流程就能用</div>
          </div>
        )}

        {groups.map(([group, props]) => {
          const open = !collapsedGroups.includes(group);
          return (
            <div key={group} className="prop-group">
              <div
                className="prop-group__head"
                onClick={() => setCollapsedGroups(prev => open ? [...prev, group] : prev.filter(g => g !== group))}
              >
                {open ? <CaretDownOutlined style={{ fontSize: 9, color: 'var(--text-4)' }} /> : <CaretRightOutlined style={{ fontSize: 9, color: 'var(--text-4)' }} />}
                <span className="rpa-section-title">{group}</span>
                <span className="rpa-count">{props.length}</span>
              </div>
              {open && props.map(prop => (
                <div key={prop.name} className="prop-field">
                  <div className="flex items-center gap-1.5 mb-1.5">
                    <label className="rpa-label">{prop.label}</label>
                    {prop.required && <span style={{ color: 'var(--err-text)', fontSize: 12 }}>*</span>}
                    {prop.description && (
                      <Tooltip title={prop.description}>
                        <InfoCircleOutlined style={{ color: 'var(--text-4)', fontSize: 11 }} />
                      </Tooltip>
                    )}
                  </div>
                  {renderPropertyField(prop)}
                  {prop.description && (
                    <div className="rpa-help mt-1">{prop.description}</div>
                  )}
                </div>
              ))}
            </div>
          );
        })}

        {/* 组件输出：告诉用户这个组件跑完会产出哪些变量，接下游时不用翻文档 */}
        {activity!.outputs.length > 0 && (
          <div className="prop-group">
            <div className="prop-group__head" style={{ cursor: 'default' }}>
              <span className="rpa-section-title">组件输出</span>
            </div>
            <div className="prop-field">
              <div className="flex flex-wrap gap-1">
                {activity!.outputs.map(o => (
                  <Tooltip key={o.name} title={`运行后可读取：{{${activityType.replace(/\./g, '_')}_${o.name}}}`}>
                    <span className="rpa-tag" style={{ background: 'color-mix(in srgb, var(--ok) 12%, transparent)', color: 'var(--ok-text)' }}>
                      {o.label}
                    </span>
                  </Tooltip>
                ))}
              </div>
            </div>
          </div>
        )}

        <div className="prop-foot rpa-mono">ID: {selectedNode.id}</div>
      </div>
    </div>
  );
};

export default PropertiesPanel;
