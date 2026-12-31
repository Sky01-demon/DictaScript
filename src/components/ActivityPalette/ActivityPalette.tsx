import React, { useMemo, useState } from 'react';
import { Input } from 'antd';
import { SearchOutlined, CloseCircleFilled } from '@ant-design/icons';
import {
  categories, getActivitiesByCategory, NEXT_ONLY_CATEGORIES, NEXT_P2_CATEGORIES, isNextAvailableActivity,
} from '../../activities';
import DraggableActivity from './DraggableActivity';
import { useUIStore } from '../../store/ui-store';
import { isTauriRuntime } from '../../utils/runtime';

/** 分组名前面的表情符号单独拿出来画成彩色圆点，文字部分才是标题 */
const EMOJI_PREFIX = /^(\p{Extended_Pictographic}(?:\uFE0F|\u200D\p{Extended_Pictographic})*)\s*/u;

/**
 * 组件库：按分组列出全部组件。拖到画布 / 清单里添加，双击或点 + 加到流程末尾。
 */
const ActivityPalette: React.FC = () => {
  const searchQuery = useUIStore(s => s.searchQuery);
  const setSearchQuery = useUIStore(s => s.setSearchQuery);
  const editMode = useUIStore(s => s.editMode);
  // 默认只展开常用的几类，其余收起 —— 分组全展开时用户要滚很久才能找到东西。
  // Next 版里桌面元素 / AI 是新增重点，默认展开；浏览器/邮件等 P2 功能仍保留但不在首屏。
  const tauri = isTauriRuntime();
  const visibleCategories = useMemo(
    () => categories.filter(c => (tauri ? !NEXT_P2_CATEGORIES.includes(c.key) : !NEXT_ONLY_CATEGORIES.includes(c.key))),
    [tauri],
  );
  const visibleActivityCount = useMemo(
    () => visibleCategories.reduce((n, c) => n + getActivitiesByCategory(c.key).filter(a => !tauri || isNextAvailableActivity(a)).length, 0),
    [visibleCategories, tauri],
  );
  const [expandedCategories, setExpandedCategories] = useState<string[]>(
    tauri ? ['browser', 'uia', 'ai', 'flow', 'data'] : ['browser', 'flow', 'data'],
  );

  const toggleCategory = (key: string) => {
    setExpandedCategories(prev =>
      prev.includes(key) ? prev.filter(k => k !== key) : [...prev, key]
    );
  };

  const query = searchQuery.trim().toLowerCase();

  const groups = useMemo(() => {
    return visibleCategories
      .map(category => {
        const all = getActivitiesByCategory(category.key).filter(a => !tauri || isNextAvailableActivity(a));
        const activities = query
          ? all.filter(a =>
              a.label.toLowerCase().includes(query) ||
              a.description.toLowerCase().includes(query) ||
              a.type.toLowerCase().includes(query))
          : all;
        return { category, activities, total: all.length };
      })
      .filter(g => !query || g.activities.length > 0);
  }, [query, visibleCategories, tauri]);

  const hitCount = query ? groups.reduce((n, g) => n + g.activities.length, 0) : 0;

  return (
    <div className="flex flex-col h-full">
      {/* 搜索 */}
      <div className="palette-search">
        <Input
          size="small"
          placeholder={`搜索 ${visibleActivityCount} 个组件…`}
          prefix={<SearchOutlined style={{ color: 'var(--text-4)', fontSize: 12 }} />}
          suffix={query ? (
            <CloseCircleFilled
              style={{ color: 'var(--text-4)', fontSize: 11, cursor: 'pointer' }}
              onClick={() => setSearchQuery('')}
            />
          ) : null}
          value={searchQuery}
          onChange={(e) => setSearchQuery(e.target.value)}
          allowClear={false}
        />
        {query && (
          <div className="rpa-help mt-1.5">
            {hitCount > 0 ? `找到 ${hitCount} 个组件` : '没有匹配的组件，换个关键词试试'}
          </div>
        )}
      </div>

      {/* 组件列表 */}
      <div className="palette-list">
        {groups.map(({ category, activities, total }) => {
          // 搜索时强制展开有命中的分组
          const open = query ? true : expandedCategories.includes(category.key);
          return (
            <div key={category.key}>
              <div
                className="palette-category"
                onClick={() => !query && toggleCategory(category.key)}
                style={{ cursor: query ? 'default' : 'pointer', '--c': category.color } as React.CSSProperties}
              >
                <span className={`palette-caret ${open ? 'palette-caret--open' : ''}`}>▶</span>
                <span className="palette-category__dot" />
                <span className="flex-1 truncate">{category.label.replace(EMOJI_PREFIX, '')}</span>
                <span className="rpa-count" title={activities.length !== total ? `共 ${total} 个` : undefined}>
                  {activities.length}
                </span>
              </div>

              {open && activities.map(activity => (
                <DraggableActivity key={activity.type} activity={activity} />
              ))}
            </div>
          );
        })}
      </div>

      <div className="side-foot rpa-help">
        {tauri
          ? (
            <>
              全部 {visibleActivityCount} 个组件已迁移到 Next；<br />
              外部 Edge/Chrome 登录态拾取<br />
              可用（无需插件）
            </>
          )
          : (editMode === 'list' ? '拖到清单里想插的位置，或双击加到末尾' : '拖到画布上，会自动接在流程末尾')}
      </div>
    </div>
  );
};

export default ActivityPalette;
