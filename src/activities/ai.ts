import { ActivityDefinition } from '../types';

/**
 * AI 组件（OpenAI 兼容接口，由 Python 后端代理调用；Key 只保存在本机或环境变量里）。
 * 仅在 Free-RPA Next 中可用（Electron 版组件库隐藏 AI 分组）。
 */
export const aiActivities: ActivityDefinition[] = [
  {
    type: 'ai.chat',
    label: 'AI 对话 / 文本处理',
    category: 'ai',
    icon: '✨',
    color: '#c41d7f',
    description: '把提示词交给 AI（OpenAI 兼容接口），结果写入变量；可用于文本摘要、分类、改写、生成内容等',
    properties: [
      { name: 'prompt', label: '提示词', type: 'textarea', required: true, placeholder: '例如：把下面的客户反馈归为「好评/差评/咨询」三类，只输出类别：{{反馈}}', group: '基本设置' },
      { name: 'system', label: '系统提示词', type: 'textarea', defaultValue: '你是 DictaScript 的自动化助手。回答简洁、可执行；需要输出机器可读结果时只输出结果本身。', group: '基本设置' },
      { name: 'resultVariable', label: '结果存入变量', type: 'string', defaultValue: 'ai结果', required: true, placeholder: 'ai结果', group: '基本设置' },
      { name: 'temperature', label: '温度', type: 'number', defaultValue: 0.2, description: '0 最稳定，越高越发散', group: '高级设置' },
      { name: 'maxTokens', label: '最大输出 tokens', type: 'number', defaultValue: 0, description: '0 = 不限制（由模型/服务端决定）', group: '高级设置' },
      { name: 'timeoutSec', label: '超时（秒）', type: 'number', defaultValue: 120, group: '高级设置' },
    ],
    outputs: [
      { name: 'content', label: 'AI 返回内容', type: 'string' },
      { name: 'model', label: '实际使用的模型', type: 'string' },
    ],
  },
];
