/**
 * Asist24: инструмент analyze_heuristic.
 *
 * Резервный анализ сообщения без LLM: тема, приоритет, дедлайн, действия,
 * этапы. Используется, когда LLM недоступна или вернула ошибку.
 */

import { defineTool } from '@deepseek-ai/dsh-tools';

export const name = 'asist24-analyze-heuristic';
export const inject = ['tools'];

export function apply(ctx, config = {}) {
  const baseUrl = String(config.baseUrl || 'https://asist24.ru').replace(/\/+$/, '');
  const tokenEnv = String(config.tokenEnv || 'ASSIST_TOKEN');

  ctx.effect(() => ctx.tools.register(defineTool({
    name: 'analyze_heuristic',
    description:
      'Разбирает текст сообщения без LLM (эвристика Asist24): тема, тип ' +
      '(task/fyi/event/spam), приоритет, дедлайн, действия, этапы, категория. ' +
      'Используй как резерв, когда LLM-анализ недоступен или вернул ошибку.',
    parameters: {
      text: { type: 'string', required: true, description: 'Текст письма или сообщения' },
      subject: { type: 'string', description: 'Тема письма' },
      sender: { type: 'string', description: 'Отправитель' },
      chat: { type: 'boolean', description: 'Это чат (Telegram/WhatsApp), а не письмо' },
      attachment_text: { type: 'string', description: 'Текст вложений, если извлечён' },
    },
    output: {
      schema: { type: 'json' },
      render: (_args, value) => {
        if (!value) return [{ type: 'text', text: 'анализ не выполнен' }];
        const steps = Array.isArray(value.steps) ? value.steps.length : 0;
        return [{
          type: 'text',
          text: `kind=${value.kind} priority=${value.priority} ` +
            `deadline=${value.deadline || '—'} steps=${steps} ` +
            `title=${value.task_title || '—'}`,
        }];
      },
    },
    async execute(args, exec) {
      const token = process.env[tokenEnv] || process.env.ASSIST_TOKEN || '';
      if (!token) throw new Error(`не задан токен доступа Asist24 (${tokenEnv})`);
      const response = await fetch(`${baseUrl}/api/internal/tools/analyze-heuristic`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: JSON.stringify(args),
        signal: exec && exec.signal,
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok || !data.ok) throw new Error(data.error || `HTTP ${response.status}`);
      return data.analysis;
    },
  })));
}
