import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  ElementDescriptor,
  ElementInfo,
  PyError,
  TreeNode,
  TreeResult,
  WindowInfo,
  errText,
  pyInvoke,
  shortBounds,
} from '../api';
import ElementTree from '../components/ElementTree';

interface ActionResult {
  label: string;
  data?: any;
  error?: string;
}

const UiaTab: React.FC = () => {
  const [windows, setWindows] = useState<WindowInfo[]>([]);
  const [winLoading, setWinLoading] = useState(false);
  const [search, setSearch] = useState('');
  const [selectedHwnd, setSelectedHwnd] = useState<number | null>(null);
  const [depth, setDepth] = useState(4);
  const [tree, setTree] = useState<TreeResult | null>(null);
  const [treeLoading, setTreeLoading] = useState(false);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [selectedNode, setSelectedNode] = useState<TreeNode | null>(null);
  const [attrInfo, setAttrInfo] = useState<ElementInfo | null>(null);
  const [inputText, setInputText] = useState('');
  const [patternAction, setPatternAction] = useState('invoke');
  const [pointX, setPointX] = useState('');
  const [pointY, setPointY] = useState('');
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<ActionResult | null>(null);

  const loadWindows = useCallback(async () => {
    setWinLoading(true);
    try {
      const r = await pyInvoke<{ windows: WindowInfo[]; active: WindowInfo | null }>('window.list', {
        visibleOnly: true,
        titleOnly: false,
        minWidth: 80,
        minHeight: 40,
      });
      const list = r.windows || [];
      setWindows(list);
      setSelectedHwnd((prev) => {
        if (prev && list.some((w) => w.hwnd === prev)) return prev;
        const active = list.find((w) => w.active && w.title);
        const first = list.find((w) => w.title && w.bounds.width > 150);
        return (active || first || list[0])?.hwnd ?? null;
      });
    } catch (e) {
      setResult({ label: '加载窗口列表', error: errText(e) });
    } finally {
      setWinLoading(false);
    }
  }, []);

  useEffect(() => {
    loadWindows();
  }, [loadWindows]);

  const loadTree = useCallback(async (hwnd: number, d: number) => {
    setTreeLoading(true);
    setSelectedNode(null);
    setAttrInfo(null);
    try {
      const r = await pyInvoke<TreeResult>('uia.tree', { hwnd, maxDepth: d, maxChildren: 60, maxNodes: 900 });
      setTree(r);
      const next = new Set<string>([r.root.key]);
      // 默认展开根节点和一级里子节点不多的节点，避免一进来全折叠或全展开导致很慢
      const walk = (n: TreeNode, level: number) => {
        if (level <= 1 && n.childCount > 0 && n.children.length <= 12) next.add(n.key);
        if (level < 1) n.children.forEach((c) => walk(c, level + 1));
      };
      walk(r.root, 0);
      setExpanded(next);
    } catch (e) {
      setTree(null);
      setResult({ label: '加载元素树', error: errText(e) });
    } finally {
      setTreeLoading(false);
    }
  }, []);

  useEffect(() => {
    if (selectedHwnd != null) loadTree(selectedHwnd, depth);
  }, [selectedHwnd, depth, loadTree]);

  const filteredWindows = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return windows;
    return windows.filter(
      (w) =>
        (w.title || '').toLowerCase().includes(q) ||
        (w.processName || '').toLowerCase().includes(q) ||
        (w.className || '').toLowerCase().includes(q),
    );
  }, [windows, search]);

  const descriptorOf = (node: TreeNode): ElementDescriptor | null => {
    if (!tree) return null;
    return { window: tree.window, path: node.path };
  };

  const runAction = async (label: string, fn: () => Promise<any>) => {
    setBusy(true);
    setResult(null);
    try {
      const data = await fn();
      setResult({ label, data });
      return data;
    } catch (e) {
      setResult({ label, error: errText(e) });
      return null;
    } finally {
      setBusy(false);
    }
  };

  const selectNode = async (node: TreeNode) => {
    setSelectedNode(node);
    setAttrInfo(null);
    const desc = descriptorOf(node);
    if (!desc) return;
    try {
      const info = await pyInvoke<ElementInfo>('uia.getAttribute', { element: desc });
      setAttrInfo(info);
    } catch {
      /* 读属性失败不影响选中 */
    }
  };

  const withSelected = (fn: (desc: ElementDescriptor, node: TreeNode) => Promise<any>) => {
    if (!selectedNode || !tree) {
      setResult({ label: '操作', error: '先在元素树里点选一个元素' });
      return;
    }
    const desc = descriptorOf(selectedNode);
    if (!desc) return;
    return fn(desc, selectedNode);
  };

  const doReadText = () =>
    withSelected((desc) => runAction('读取文本', () => pyInvoke('uia.getText', { element: desc })));
  const doClick = () =>
    withSelected((desc) => runAction('点击元素', () => pyInvoke('uia.click', { element: desc, mode: 'auto' })));
  const doFocus = () =>
    withSelected((desc) => runAction('聚焦元素', () => pyInvoke('uia.focus', { element: desc })));
  const doAttr = () =>
    withSelected((desc) =>
      runAction('读取属性', async () => {
        const info = await pyInvoke<ElementInfo>('uia.getAttribute', { element: desc });
        setAttrInfo(info);
        return info;
      }),
    );
  const doWait = () =>
    withSelected((desc) => runAction('等待元素', () => pyInvoke('uia.wait', { element: desc, timeoutSec: 3, state: 'exists' })));
  const doScreenshot = () =>
    withSelected((desc) => runAction('元素截图', () => pyInvoke('uia.screenshot', { element: desc })));
  const doSetValue = () =>
    withSelected((desc) => runAction('写入文本', () => pyInvoke('uia.setValue', { element: desc, text: inputText, mode: 'auto', clear: true })));
  const doPattern = () =>
    withSelected((desc) => runAction(`UIA 模式: ${patternAction}`, () => pyInvoke('uia.pattern', { element: desc, action: patternAction })));

  const doAtPoint = async () => {
    const x = Number(pointX);
    const y = Number(pointY);
    if (!Number.isFinite(x) || !Number.isFinite(y)) {
      setResult({ label: '按坐标取元素', error: '请填写有效的 X / Y 坐标（屏幕物理像素）' });
      return;
    }
    await runAction('按坐标取元素', () => pyInvoke('uia.atPoint', { x: Math.round(x), y: Math.round(y) }));
  };

  const selectedDesc = selectedNode && tree ? { window: tree.window, path: selectedNode.path } : null;

  return (
    <div className="uia-grid fade-in">
      {/* 左侧窗口列表 */}
      <div className="uia-side">
        <div className="card grow">
          <div className="card-head">
            <h2>窗口</h2>
            <span className="chip">{windows.length}</span>
            <div className="spacer" />
            <button className="btn small icon" onClick={loadWindows} disabled={winLoading} title="刷新窗口列表">
              {winLoading ? <span className="spin" /> : '⟳'}
            </button>
          </div>
          <div className="win-search">
            <input
              className="input"
              style={{ width: '100%' }}
              placeholder="搜索标题 / 进程 / 类名…"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </div>
          <div className="win-list">
            {filteredWindows.length === 0 ? (
              <div className="empty">
                <div className="big">🪟</div>
                <div>{winLoading ? '正在读取窗口…' : '没有匹配的窗口'}</div>
              </div>
            ) : (
              filteredWindows.map((w) => (
                <div
                  key={w.hwnd}
                  className={`win-item ${selectedHwnd === w.hwnd ? 'active' : ''}`}
                  onClick={() => setSelectedHwnd(w.hwnd)}
                >
                  <div className="row1">
                    <span className="title">{w.title || `(无标题 · ${w.className || 'window'})`}</span>
                    {w.active && <span className="chip green">前台</span>}
                  </div>
                  <div className="proc">{w.processName || '未知进程'} · {shortBounds(w.bounds)}</div>
                </div>
              ))
            )}
          </div>
        </div>
        <div className="card">
          <div className="card-body">
            <div className="hint" style={{ lineHeight: 1.8 }}>
              <b style={{ color: 'var(--text-2)' }}>怎么用</b><br />
              1. 左侧选一个窗口，右侧会读取它的元素树；<br />
              2. 点树里的节点，再点「读取文本 / 点击 / 写入」；<br />
              3. WebView2 / Chrome 窗口的树层级较深，把「层数」调到 4~5；<br />
              4. 自绘/游戏窗口可能没有 UIA 树，请改用图像识别或坐标点击。
            </div>
          </div>
        </div>
      </div>

      {/* 右侧元素树 + 操作 */}
      <div className="uia-main">
        <div className="card grow">
          <div className="card-head">
            <h2>元素树</h2>
            {tree && <span className="chip mono">{tree.nodeCount} 节点{tree.truncated ? ' · 已截断' : ''}</span>}
            <div className="spacer" />
            <span className="hint">层数</span>
            <select className="select" style={{ height: 26 }} value={depth} onChange={(e) => setDepth(Number(e.target.value))}>
              {[2, 3, 4, 5, 6].map((d) => (
                <option key={d} value={d}>{d}</option>
              ))}
            </select>
            <button
              className="btn small icon"
              title="重新读取元素树"
              disabled={selectedHwnd == null || treeLoading}
              onClick={() => selectedHwnd != null && loadTree(selectedHwnd, depth)}
            >
              {treeLoading ? <span className="spin" /> : '⟳'}
            </button>
          </div>

          <div className="sel-info">
            {selectedNode ? (
              <>
                <span className="chip blue">{selectedNode.controlType}</span>
                <span style={{ color: 'var(--text)', fontSize: 12 }}>{selectedNode.name || '(无名称)'}</span>
                {selectedNode.automationId && <span className="chip mono">aid={selectedNode.automationId}</span>}
                <span className="chip mono">{shortBounds(selectedNode.bounds)}</span>
                {attrInfo?.patterns?.map((p) => (
                  <span key={p} className="chip purple">{p}</span>
                ))}
                {attrInfo?.value != null && attrInfo.value !== '' && (
                  <span className="chip orange" title={String(attrInfo.value)}>值: {String(attrInfo.value).slice(0, 28)}</span>
                )}
              </>
            ) : (
              <span className="hint">{treeLoading ? '正在读取元素树…' : '在上面的树里点选一个元素，即可读取/点击/输入'}</span>
            )}
          </div>

          <div className="tree-wrap">
            {treeLoading ? (
              <div className="empty"><span className="spin" /><div>正在读取元素树（Chromium 窗口可能需要 1~2 秒）…</div></div>
            ) : !tree ? (
              <div className="empty">
                <div className="big">🎯</div>
                <div>{selectedHwnd == null ? '先在左侧选一个窗口' : '这个窗口没有可用的 UIA 元素树'}</div>
                <div className="hint">自绘/游戏类窗口请改用坐标或图像识别</div>
              </div>
            ) : (
              <ElementTree
                node={tree.root}
                selectedKey={selectedNode?.key ?? null}
                expanded={expanded}
                onSelect={selectNode}
                onToggle={(key) =>
                  setExpanded((prev) => {
                    const next = new Set(prev);
                    if (next.has(key)) next.delete(key);
                    else next.add(key);
                    return next;
                  })
                }
              />
            )}
          </div>

          <div className="action-panel">
            <div className="action-row">
              <button className="btn small good" onClick={doReadText} disabled={busy || !selectedNode}>读取文本</button>
              <button className="btn small primary" onClick={doClick} disabled={busy || !selectedNode}>点击</button>
              <button className="btn small" onClick={doFocus} disabled={busy || !selectedNode}>聚焦</button>
              <button className="btn small" onClick={doWait} disabled={busy || !selectedNode}>等待存在</button>
              <button className="btn small" onClick={doAttr} disabled={busy || !selectedNode}>读取属性</button>
              <button className="btn small" onClick={doScreenshot} disabled={busy || !selectedNode}>元素截图</button>
            </div>
            <div className="action-row">
              <input
                className="input text"
                placeholder="要写入的文本（中文/emoji 均可）"
                value={inputText}
                onChange={(e) => setInputText(e.target.value)}
              />
              <button className="btn small primary" onClick={doSetValue} disabled={busy || !selectedNode}>写入文本</button>
              <select className="select" style={{ height: 28 }} value={patternAction} onChange={(e) => setPatternAction(e.target.value)}>
                <option value="invoke">Invoke（按钮点击）</option>
                <option value="toggle">Toggle（切换）</option>
                <option value="check">勾选</option>
                <option value="uncheck">取消勾选</option>
                <option value="select">选中项</option>
                <option value="expand">展开</option>
                <option value="collapse">收起</option>
                <option value="scroll_into_view">滚动到可见</option>
              </select>
              <button className="btn small" onClick={doPattern} disabled={busy || !selectedNode}>执行 UIA 模式</button>
            </div>
            <div className="action-row">
              <span className="hint" style={{ marginRight: 2 }}>按坐标取元素：</span>
              <input className="input mono" style={{ width: 76 }} placeholder="X" value={pointX} onChange={(e) => setPointX(e.target.value)} />
              <input className="input mono" style={{ width: 76 }} placeholder="Y" value={pointY} onChange={(e) => setPointY(e.target.value)} />
              <button className="btn small" onClick={doAtPoint} disabled={busy}>取元素</button>
              <span className="hint" style={{ marginLeft: 4 }}>（屏幕物理像素；可先看窗口里的元素坐标）</span>
            </div>
          </div>

          <div className="result-panel">
            {busy && (
              <div className="result-head"><span className="spin" /><span className="label">执行中…</span></div>
            )}
            {!busy && result && (
              <>
                <div className="result-head">
                  <span className="label">{result.label}</span>
                  {result.error && <span className="chip red">失败</span>}
                  {!result.error && <span className="chip green">成功</span>}
                </div>
                {result.error ? (
                  <pre className="result-pre err">{result.error}</pre>
                ) : (
                  <>
                    {result.data && typeof result.data.text === 'string' && (
                      <pre className="result-pre" style={{ marginBottom: 8, color: '#dbeaff' }}>{result.data.text || '(空文本)'}</pre>
                    )}
                    <pre className="result-pre">{JSON.stringify(result.data, null, 2)}</pre>
                  </>
                )}
              </>
            )}
            {!busy && !result && (
              <div className="hint">操作结果会显示在这里（同时保留可复用的元素路径描述符，方便后续做成流程组件）。</div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};

export default UiaTab;
