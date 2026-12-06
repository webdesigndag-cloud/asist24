/**
 * Asist24: инструменты WhatsApp для DSH.
 *
 * fetch_whatsapp_messages — забирает новые сообщения из моста Baileys.
 * send_whatsapp_message   — отправляет сообщение через мост.
 */

import { defineTool } from '@deepseek-ai/dsh-tools';

export const name = 'asist24-whatsapp-tools';
export const inject = ['tools'];

export function apply(ctx, config = {}) {
  const baseUrl = String(config.baseUrl || 'https://asist24.ru').replace(/\/+$/, '');
  const tokenEnv = String(config.tokenEnv || 'ASSIST_TOKEN');

  async function post(path, payload, exec) {
    const token = process.env[tokenEnv] || process.env.ASSIST_TOKEN || '';
    if (!token) throw new Error(`не задан токен доступа Asist24 (${tokenEnv})`);
    const response = await fetch(baseUrl + path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
      body: JSON.stringify(payload),
      signal: exec && exec.signal,
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || !data.ok) throw new Error(data.error || `HTTP ${response.status}`);
    return data;
  }

  ctx.effect(() => ctx.tools.register(defineTool({
    name: 'fetch_whatsapp_messages',
    description:
      'Забирает новые сообщения WhatsApp из моста Asist24 и сохраняет их в базу. ' +
      'Возвращает список новых сообщений (чат, отправитель, текст, время). ' +
      'Анализ не выполняет — задачи создаёт агент.',
    parameters: {
      since: {
        type: 'integer',
        description: 'Позиция в буфере моста; по умолчанию — сохранённая в настройках',
      },
    },
    output: {
      schema: { type: 'json' },
      render: (_args, value) => {
        if (!value || !Array.isArray(value.messages)) {
          return [{ type: 'text', text: 'Сообщения не получены' }];
        }
        const lines = [`новых: ${value.new}`];
        for (const item of value.messages.slice(0, 15)) {
          lines.push(`- ${item.date} | ${item.chat} | ${item.sender}: ${item.text}`);
        }
        return [{ type: 'text', text: lines.join('\n') }];
      },
    },
    async execute(args, exec) {
      return post('/api/internal/tools/fetch-whatsapp-messages', args, exec);
    },
  })));

  ctx.effect(() => ctx.tools.register(defineTool({
    name: 'send_whatsapp_message',
    description:
      'Отправляет сообщение в WhatsApp через мост Asist24 от имени подключённого номера. ' +
      'chat_id — это jid: 79991234567@s.whatsapp.net для личного чата или ...@g.us для группы.',
    parameters: {
      chat_id: { type: 'string', required: true, description: 'JID чата WhatsApp' },
      text: { type: 'string', required: true, description: 'Текст сообщения' },
    },
    output: {
      schema: { type: 'json' },
      render: (_args, value) => [{
        type: 'text',
        text: value && value.message_id
          ? `отправлено, id ${value.message_id}`
          : 'не отправлено',
      }],
    },
    async execute(args, exec) {
      const data = await post('/api/internal/tools/send-whatsapp-message', args, exec);
      return data.result;
    },
  })));
}
