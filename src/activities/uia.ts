import { ActivityDefinition } from '../types';

/**
 * 桌面元素（UIA）与窗口控制组件。
 *
 * 这些组件只在 Free-RPA Next（Tauri 2 + Python 后端）里可用；Electron 版组件库里会隐藏它们。
 * 元素字段（type: 'desktopElement'）引用元素库里的桌面元素对象（elementId），
 * 也可以把 UIA 描述符直接内联写在 config.element 上（供 AI 生成流程/导入使用）。
 */
export const uiaActivities: ActivityDefinition[] = [
  {
    type: 'uia.click',
    label: '点击桌面元素',
    category: 'uia',
    icon: '🎯',
    color: '#2f9e44',
    description: '通过 UIA 定位桌面控件并点击（按钮类优先 Invoke，失败/其他控件走真实鼠标）',
    properties: [
      { name: 'element', label: '桌面元素', type: 'desktopElement', required: true, group: '基本设置', description: '从元素库选择，或点「拾取桌面元素」抓取' },
      { name: 'mode', label: '点击方式', type: 'select', defaultValue: 'auto', options: [
        { label: '自动（优先 Invoke，再鼠标）', value: 'auto' },
        { label: '仅 Invoke / UIA 模式', value: 'invoke' },
        { label: '仅真实鼠标点击', value: 'mouse' },
      ], group: '基本设置' },
      { name: 'button', label: '鼠标按键', type: 'select', defaultValue: 'left', options: [
        { label: '左键', value: 'left' },
        { label: '右键', value: 'right' },
        { label: '中键', value: 'middle' },
      ], group: '高级设置' },
      { name: 'clickCount', label: '点击次数', type: 'number', defaultValue: 1, description: '2 即为双击', group: '高级设置' },
      { name: 'activate', label: '点击前激活窗口', type: 'boolean', defaultValue: true, group: '高级设置' },
    ],
    outputs: [
      { name: 'success', label: '是否成功', type: 'boolean' },
      { name: 'method', label: '实际方式（invoke/mouse）', type: 'string' },
      { name: 'x', label: '实际点击 X', type: 'number' },
      { name: 'y', label: '实际点击 Y', type: 'number' },
    ],
  },
  {
    type: 'uia.setValue',
    label: '桌面元素输入文本',
    category: 'uia',
    icon: '✏️',
    color: '#2f9e44',
    description: '向桌面输入框写入文本：优先 ValuePattern，只读/不支持时自动用聚焦 + Unicode 输入',
    properties: [
      { name: 'element', label: '桌面元素', type: 'desktopElement', required: true, group: '基本设置' },
      { name: 'text', label: '要写入的文本', type: 'string', required: true, placeholder: '支持中文与 {{变量}}', group: '基本设置' },
      { name: 'mode', label: '写入方式', type: 'select', defaultValue: 'auto', options: [
        { label: '自动（ValuePattern 优先）', value: 'auto' },
        { label: '仅 ValuePattern', value: 'value' },
        { label: '仅键盘输入', value: 'keys' },
      ], group: '基本设置' },
      { name: 'clear', label: '先清空（键盘输入时）', type: 'boolean', defaultValue: true, group: '高级设置' },
      { name: 'activate', label: '输入前激活窗口', type: 'boolean', defaultValue: true, group: '高级设置' },
      { name: 'resultVariable', label: '结果存入变量', type: 'string', placeholder: '留空=不写变量', group: '高级设置', description: '写入后的实际内容（读回值）' },
    ],
    outputs: [
      { name: 'success', label: '是否成功', type: 'boolean' },
      { name: 'method', label: '实际方式（value/keys）', type: 'string' },
      { name: 'readback', label: '读回值', type: 'string' },
    ],
  },
  {
    type: 'uia.getText',
    label: '读取桌面元素文本',
    category: 'uia',
    icon: '📖',
    color: '#2f9e44',
    description: '读取桌面元素的文本（ValuePattern → TextPattern → Name 自动回退）',
    properties: [
      { name: 'element', label: '桌面元素', type: 'desktopElement', required: true, group: '基本设置' },
      { name: 'mode', label: '读取方式', type: 'select', defaultValue: 'auto', options: [
        { label: '自动', value: 'auto' },
        { label: 'ValuePattern', value: 'value' },
        { label: 'TextPattern', value: 'text' },
        { label: 'Name', value: 'name' },
      ], group: '基本设置' },
      { name: 'maxLength', label: '最大长度', type: 'number', defaultValue: 20000, group: '高级设置' },
      { name: 'resultVariable', label: '结果存入变量', type: 'string', defaultValue: '元素文本', required: true, placeholder: '元素文本', group: '基本设置' },
    ],
    outputs: [
      { name: 'text', label: '文本内容', type: 'string' },
      { name: 'source', label: '来源（value/text/name）', type: 'string' },
    ],
  },
  {
    type: 'uia.wait',
    label: '等待桌面元素',
    category: 'uia',
    icon: '⏳',
    color: '#2f9e44',
    description: '等待桌面元素出现/可见/消失；超时可选择报错或继续',
    properties: [
      { name: 'element', label: '桌面元素', type: 'desktopElement', required: true, group: '基本设置' },
      { name: 'state', label: '等待状态', type: 'select', defaultValue: 'exists', options: [
        { label: '出现（存在）', value: 'exists' },
        { label: '可见', value: 'visible' },
        { label: '消失', value: 'absent' },
      ], group: '基本设置' },
      { name: 'timeoutSec', label: '超时（秒）', type: 'number', defaultValue: 5, group: '基本设置' },
      { name: 'intervalMs', label: '轮询间隔（毫秒）', type: 'number', defaultValue: 250, group: '高级设置' },
      { name: 'failOnTimeout', label: '超时则报错中止', type: 'boolean', defaultValue: true, group: '高级设置' },
      { name: 'resultVariable', label: '结果存入变量', type: 'string', placeholder: '留空=不写变量', group: '高级设置', description: '写入布尔值：是否等到' },
    ],
    outputs: [
      { name: 'found', label: '是否等到', type: 'boolean' },
      { name: 'elapsedMs', label: '耗时（毫秒）', type: 'number' },
    ],
  },
  {
    type: 'uia.exists',
    label: '判断桌面元素是否存在',
    category: 'uia',
    icon: '❓',
    color: '#2f9e44',
    description: '立即判断桌面元素是否存在/可见（不等待），布尔结果可写变量供条件判断',
    properties: [
      { name: 'element', label: '桌面元素', type: 'desktopElement', required: true, group: '基本设置' },
      { name: 'state', label: '判断状态', type: 'select', defaultValue: 'exists', options: [
        { label: '存在', value: 'exists' },
        { label: '可见', value: 'visible' },
        { label: '不存在', value: 'absent' },
      ], group: '基本设置' },
      { name: 'resultVariable', label: '结果存入变量', type: 'string', defaultValue: '元素存在', required: true, placeholder: '元素存在', group: '基本设置' },
    ],
    outputs: [
      { name: 'matched', label: '是否满足条件', type: 'boolean' },
      { name: 'exists', label: '元素是否存在', type: 'boolean' },
      { name: 'visible', label: '元素是否可见', type: 'boolean' },
    ],
  },
  {
    type: 'uia.pattern',
    label: '桌面元素 UIA 模式',
    category: 'uia',
    icon: '⚙️',
    color: '#2f9e44',
    description: '执行 Invoke / Toggle / 勾选 / 选中 / 展开 / 收起 / 滚动到可见等 UIA 控件模式',
    properties: [
      { name: 'element', label: '桌面元素', type: 'desktopElement', required: true, group: '基本设置' },
      { name: 'action', label: '模式动作', type: 'select', defaultValue: 'invoke', options: [
        { label: 'Invoke（按钮点击）', value: 'invoke' },
        { label: 'Toggle（切换）', value: 'toggle' },
        { label: '勾选', value: 'check' },
        { label: '取消勾选', value: 'uncheck' },
        { label: '选中项', value: 'select' },
        { label: '展开', value: 'expand' },
        { label: '收起', value: 'collapse' },
        { label: '滚动到可见', value: 'scroll_into_view' },
      ], group: '基本设置' },
      { name: 'activate', label: '执行前激活窗口', type: 'boolean', defaultValue: true, group: '高级设置' },
    ],
    outputs: [
      { name: 'success', label: '是否成功', type: 'boolean' },
      { name: 'action', label: '执行的动作', type: 'string' },
      { name: 'state', label: '动作后的状态', type: 'string' },
    ],
  },
  {
    type: 'uia.getAttribute',
    label: '读取桌面元素属性',
    category: 'uia',
    icon: '🧾',
    color: '#2f9e44',
    description: '读取桌面元素的完整 UIA 属性：类型 / 名称 / AutomationId / 支持的模式 / 当前值 / 边界',
    properties: [
      { name: 'element', label: '桌面元素', type: 'desktopElement', required: true, group: '基本设置' },
      { name: 'resultVariable', label: '结果存入变量', type: 'string', defaultValue: '元素属性', required: true, group: '基本设置' },
    ],
    outputs: [
      { name: 'attribute', label: '属性对象', type: 'object' },
      { name: 'name', label: '元素名称', type: 'string' },
    ],
  },
  {
    type: 'window.control',
    label: '窗口控制（按标题/句柄/进程）',
    category: 'uia',
    icon: '🪟',
    color: '#2f9e44',
    description: '按窗口标题/句柄/进程名/当前前台窗口执行 激活 / 最小化 / 最大化 / 恢复 / 关闭 / 移动缩放',
    properties: [
      { name: 'target', label: '定位方式', type: 'select', defaultValue: 'title', options: [
        { label: '按标题包含匹配', value: 'title' },
        { label: '按进程名查找（推荐用于刚启动的程序，如 notepad.exe）', value: 'process' },
        { label: '当前前台窗口', value: 'active' },
        { label: '按窗口句柄（hwnd）', value: 'hwnd' },
      ], group: '基本设置' },
      { name: 'windowTitle', label: '窗口标题包含', type: 'string', placeholder: '如 记事本；留空则在「当前前台窗口」方式下报错', group: '基本设置' },
      { name: 'processName', label: '进程名（目标程序）', type: 'string', placeholder: '如 notepad.exe（仅「按进程名」方式使用）', description: '按进程名找窗口，不依赖中英文窗口标题；配合 windowTitle 可进一步筛选', group: '基本设置' },
      { name: 'hwnd', label: '窗口句柄', type: 'expression', placeholder: '填数字或 {{变量}}；仅「按句柄」方式使用', group: '高级设置' },
      { name: 'action', label: '窗口动作', type: 'select', defaultValue: 'activate', options: [
        { label: '激活到前台', value: 'activate' },
        { label: '最小化', value: 'minimize' },
        { label: '最大化', value: 'maximize' },
        { label: '恢复', value: 'restore' },
        { label: '关闭', value: 'close' },
        { label: '移动/缩放', value: 'moveResize' },
      ], group: '基本设置' },
      { name: 'x', label: 'X', type: 'number', defaultValue: 0, description: '仅「移动/缩放」使用', group: '高级设置' },
      { name: 'y', label: 'Y', type: 'number', defaultValue: 0, description: '仅「移动/缩放」使用', group: '高级设置' },
      { name: 'width', label: '宽', type: 'number', defaultValue: 0, description: '仅「移动/缩放」使用', group: '高级设置' },
      { name: 'height', label: '高', type: 'number', defaultValue: 0, description: '仅「移动/缩放」使用', group: '高级设置' },
      { name: 'resultVariable', label: '句柄存入变量', type: 'string', placeholder: '留空=不写变量', group: '高级设置', description: '写入目标窗口 hwnd，可交给后续窗口组件' },
    ],
    outputs: [
      { name: 'success', label: '是否成功', type: 'boolean' },
      { name: 'hwnd', label: '窗口句柄', type: 'number' },
      { name: 'title', label: '窗口标题', type: 'string' },
    ],
  },
];
