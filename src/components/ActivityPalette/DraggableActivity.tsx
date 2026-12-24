import React from 'react';
import { Tooltip } from 'antd';
import { PlusOutlined } from '@ant-design/icons';
import { ActivityDefinition } from '../../types';
import { useUIStore } from '../../store/ui-store';

interface Props {
  activity: ActivityDefinition;
}

/** 拖拽时用它分辨「这是组件库里的组件」 */
export const ACTIVITY_MIME = 'application/rpa-activity';

/**
 * 组件面板里的一行：拖到画布 / 清单即创建节点；双击或点 + 加到流程末尾。
 * 图标底色取自组件自己的颜色，一眼能认出属于哪个分组。
 */
const DraggableActivity: React.FC<Props> = ({ activity }) => {
  const requestQuickAdd = useUIStore(s => s.requestQuickAdd);
  // 拖动期间把说明气泡关掉：拖走之后鼠标不会再经过 mouseleave，气泡会一直挂在原地
  const [dragging, setDragging] = React.useState(false);

  // 与清单步骤一样：真实 WebView2 鼠标下 HTML5 draggable 可能在 dragstart 后不再派发
  // dragover；pointer events 正常。用 pointer 拖拽把「加到哪里」交给清单处理。
  const onPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    if ((e.target as HTMLElement).closest('button')) return;
    e.preventDefault();
    e.stopPropagation();
    const sx = e.clientX, sy = e.clientY;
    const itemEl = e.currentTarget as HTMLElement;
    const pointerId = e.pointerId;
    let active = false;
    const cleanup = () => {
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', up);
      window.removeEventListener('pointercancel', cancel);
      window.removeEventListener('keydown', onKey);
      try { itemEl.releasePointerCapture?.(pointerId); } catch { /* ignore */ }
      setDragging(false);
    };
    const move = (ev: PointerEvent) => {
      if (!active) {
        if (Math.hypot(ev.clientX - sx, ev.clientY - sy) < 4) return;
        active = true;
        try { itemEl.setPointerCapture?.(pointerId); } catch { /* ignore */ }
        setDragging(true);
        window.dispatchEvent(new CustomEvent('rpa-activity-pointer-drag', {
          detail: { type: activity.type, label: activity.label, icon: activity.icon, x: ev.clientX, y: ev.clientY },
        }));
      }
      window.dispatchEvent(new CustomEvent('rpa-activity-pointer-move', { detail: { x: ev.clientX, y: ev.clientY } }));
      ev.preventDefault();
    };
    const up = (ev: PointerEvent) => {
      cleanup();
      if (active) {
        window.dispatchEvent(new CustomEvent('rpa-activity-pointer-up', { detail: { x: ev.clientX, y: ev.clientY } }));
      }
    };
    const cancel = () => {
      if (active) window.dispatchEvent(new CustomEvent('rpa-activity-pointer-cancel'));
      cleanup();
    };
    const onKey = (ev: KeyboardEvent) => {
      if (ev.key !== 'Escape' || !active) return;
      ev.preventDefault();
      cancel();
    };
    window.addEventListener('pointermove', move, { passive: false });
    window.addEventListener('pointerup', up);
    window.addEventListener('pointercancel', cancel);
    window.addEventListener('keydown', onKey);
  };

  const onDragStart = (event: React.DragEvent<HTMLDivElement>) => {
    event.dataTransfer.setData(ACTIVITY_MIME, JSON.stringify({
      type: activity.type,
      label: activity.label,
      category: activity.category,
      icon: activity.icon,
      color: activity.color,
    }));
    event.dataTransfer.effectAllowed = 'move';
    setDragging(true);
  };

  return (
    <Tooltip title={activity.description} mouseEnterDelay={0.6} placement="right" open={dragging ? false : undefined} key={activity.type}>
      <div
        onPointerDown={onPointerDown}
        onDoubleClick={() => requestQuickAdd(activity.type)}
        className={`palette-item ${dragging ? 'is-dragging' : ''}`}
      >
        <span className="palette-item__icon tint" style={{ '--c': activity.color } as React.CSSProperties}>
          {activity.icon}
        </span>
        {/* 类名 text-xs 被 e2e 脚本用来读组件名，别去掉 */}
        <div className="palette-item__name text-xs">{activity.label}</div>
        <Tooltip title="加到流程末尾" mouseEnterDelay={0.8}>
          <button
            className="icon-btn palette-item__add"
            aria-label={`添加「${activity.label}」到流程末尾`}
            onClick={(e) => { e.stopPropagation(); requestQuickAdd(activity.type); }}
          >
            <PlusOutlined />
          </button>
        </Tooltip>
      </div>
    </Tooltip>
  );
};

export default DraggableActivity;
