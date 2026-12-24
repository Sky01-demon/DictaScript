import React, { useMemo, useState } from 'react';
import { ElementInfo, TreeNode, shortBounds } from '../api';

const ICON: Record<string, { ico: string; color: string }> = {
  Window: { ico: '🪟', color: '#4d9cff' },
  Pane: { ico: '🗂', color: '#7386a0' },
  Document: { ico: '📄', color: '#7c9cff' },
  Button: { ico: '🔘', color: '#3ddc97' },
  Edit: { ico: '✏️', color: '#ffb454' },
  Text: { ico: '🔤', color: '#9db0c9' },
  CheckBox: { ico: '☑️', color: '#3ddc97' },
  RadioButton: { ico: '🔵', color: '#3ddc97' },
  ComboBox: { ico: '▾', color: '#b9a6ff' },
  List: { ico: '📋', color: '#3fc9d6' },
  ListItem: { ico: '▫️', color: '#3fc9d6' },
  Menu: { ico: '⋮', color: '#b9a6ff' },
  MenuItem: { ico: '▸', color: '#b9a6ff' },
  Hyperlink: { ico: '🔗', color: '#4d9cff' },
  Image: { ico: '🖼', color: '#b9a6ff' },
  Tab: { ico: '🗂', color: '#ffb454' },
  TabItem: { ico: '▸', color: '#ffb454' },
  Tree: { ico: '🌲', color: '#3fc9d6' },
  TreeItem: { ico: '▸', color: '#3fc9d6' },
  DataGrid: { ico: '▦', color: '#3fc9d6' },
  Table: { ico: '▦', color: '#3fc9d6' },
  Custom: { ico: '⚙️', color: '#7386a0' },
  Group: { ico: '🗃', color: '#7386a0' },
};

function iconFor(type: string) {
  return ICON[type] || { ico: '⚙️', color: '#7386a0' };
}

interface Props {
  node: TreeNode;
  selectedKey: string | null;
  expanded: Set<string>;
  onSelect: (node: TreeNode) => void;
  onToggle: (key: string) => void;
  depth?: number;
}

const ElementTree: React.FC<Props> = ({ node, selectedKey, expanded, onSelect, onToggle, depth = 0 }) => {
  const ic = iconFor(node.controlType);
  const hasChildren = node.children.length > 0;
  const open = expanded.has(node.key);
  const selected = selectedKey === node.key;
  const label = node.name || (node.controlType === 'Window' ? '(无标题窗口)' : `(${node.controlType})`);
  return (
    <div>
      <div
        className={`tree-row ${selected ? 'selected' : ''}`}
        style={{ paddingLeft: depth === 0 ? 6 : 2 }}
        onClick={() => onSelect(node)}
        title={`${node.controlType}${node.name ? ` · ${node.name}` : ''}${node.automationId ? ` · aid=${node.automationId}` : ''}`}
      >
        <span
          className="tree-caret"
          onClick={(e) => {
            e.stopPropagation();
            if (hasChildren) onToggle(node.key);
          }}
        >
          {hasChildren ? (open ? '▼' : '▶') : ''}
        </span>
        <span className="tree-ico" style={{ background: `${ic.color}20`, color: ic.color }}>{ic.ico}</span>
        <span className="tree-label">{label}</span>
        <span className="tree-type">{node.controlType}</span>
        {node.automationId && <span className="tree-aid">#{node.automationId}</span>}
        <span className="tree-bounds">{shortBounds(node.bounds)}</span>
      </div>
      {hasChildren && open && (
        <div className="tree-children">
          {node.children.map((c) => (
            <ElementTree
              key={c.key}
              node={c}
              selectedKey={selectedKey}
              expanded={expanded}
              onSelect={onSelect}
              onToggle={onToggle}
              depth={depth + 1}
            />
          ))}
        </div>
      )}
    </div>
  );
};

export default ElementTree;
