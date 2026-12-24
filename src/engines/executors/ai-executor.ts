/**
 * AI 组件执行器：调用 Free-RPA Next 的 Python 后端（OpenAI 兼容接口）。
 * Key 由用户在「AI 助手 / 模型配置」里本地设置，或环境变量提供；执行器不接触 Key 本身。
 */
import { getNextApi } from '../../utils/runtime';
import { ExecutionContext } from './activity-router';

type RegisterFn = (type: string, fn: (ctx: ExecutionContext) => Promise<any>) => void;

export function registerAiExecutors(register: RegisterFn) {
  register('ai.chat', async (ctx) => {
    const cfg = ctx.config || {};
    const prompt = String(cfg.prompt ?? '').trim();
    const system = String(cfg.system ?? '');
    const resultVariable = String(cfg.resultVariable || '').trim();
    const temperature = Number(cfg.temperature ?? 0.2);
    const maxTokens = Math.max(0, Number(cfg.maxTokens) || 0);
    const timeoutSec = Math.max(5, Number(cfg.timeoutSec) || 120);
    if (!prompt) throw new Error('AI 对话缺少提示词（prompt）');
    const api = getNextApi();
    ctx.log('info', `✨ 调用 AI（提示词 ${prompt.length} 字符）…`);
    const res = await api.ai.chat({
      prompt,
      system,
      temperature: Number.isFinite(temperature) ? temperature : 0.2,
      maxTokens: maxTokens > 0 ? maxTokens : undefined,
      timeoutSec,
    });
    const content = res?.content == null ? '' : String(res.content);
    const model = String(res?.model || '');
    if (resultVariable) ctx.setVariable(resultVariable, content);
    ctx.log('success', `✅ AI 已返回 ${content.length} 字符（${model || '未知模型'}，${res?.elapsedMs || 0}ms）${resultVariable ? `，已存入 {{${resultVariable}}}` : ''}`);
    return { content, model };
  });
}
