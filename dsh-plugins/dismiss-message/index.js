/**
 * Asist24: инструмент dismiss_message.
 *
 * Убирает сообщение из сводки: информационные, рассылки, спам и всё, что не
 * требует действия от пользователя.
 */

import { defineTool } from '@deepseek-ai/dsh-tools';

export const name = 'asist24-dismiss-message';
export const inject = ['tools'];

export function apply(ctx, config = {}) {
  const baseUrl = String(config.baseUrl || 'https://asist24.ru').replace(/\/+$/, '');
  const tokenEnv = String(config.tokenEnv || 'ASSIST_TOKEN');

  ctx.effect(() => ctx.tools.register(defineTool({
    name: 'dismiss_message',
    description:
      'Удаляет сообщение из базы Asist24: информационные, рассылки, спам и всё, ' +
      'что не содержит просьбы или указания выполнить действие. ' +
      'Используй для каждого сообщения, по которому не создаётся задача.',
    parameters: {
      msg_id: {
        type: 'integer',
        description: 'ID сообщения в базе Asist24',
      },
      msg_ids: {
        type: 'string',
        description: 'Несколько ID через запятую (если нужно удалить пачкой)',
      },
    },
    output: {
      schema: { type: 'json' },
      render: (_args, value) => [{
        type: 'text',
        text: value && value.deleted !== undefined
          ? `удалено сообщений: ${value.deleted}`
          : 'не удалено',
      }],
    },
    async execute(args, exec) {
      const token = process.env[tokenEnv] || process.env.ASSIST_TOKEN || '';
      if (!token) throw new Error(`не задан токен доступа Asist24 (${tokenEnv})`);
      const payload = { ...args };
      if (typeof payload.msg_ids === 'string') {
        payload.msg_ids = payload.msg_ids.split(',').map((item) => Number(item.trim())).filter(Boolean);
      }
      const response = await fetch(`${baseUrl}/api/internal/tools/dismiss-message`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: JSON.stringify(payload),
        signal: exec && exec.signal,
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok || !data.ok) throw new Error(data.error || `HTTP ${response.status}`);
      return data;
    },
  })));
}
