/**
 * Asist24: инструмент send_clarification для DSH.
 *
 * Отправляет уточняющий вопрос в Telegram или WhatsApp и открывает диалог.
 * Ответ сопоставляется на сервере при следующем чтении сообщений.
 */

import { defineTool } from '@deepseek-ai/dsh-tools';

export const name = 'asist24-send-clarification';
export const inject = ['tools'];

export function apply(ctx, config = {}) {
  const baseUrl = String(config.baseUrl || 'https://asist24.ru').replace(/\/+$/, '');
  const tokenEnv = String(config.tokenEnv || 'ASSIST_TOKEN');

  ctx.effect(() => ctx.tools.register(defineTool({
    name: 'send_clarification',
    description:
      'Отправляет уточняющий вопрос в Telegram или WhatsApp и открывает диалог. ' +
      'Используй, когда для задачи не хватает данных (срок, ответственный, объём работ). ' +
      'Ответ придёт как обычное сообщение в тот же чат; сервер закроет диалог и вернёт ответ ' +
      'в списке сообщений. Возвращает id диалога.',
    parameters: {
      messenger: {
        type: 'string',
        enum: ['telegram', 'whatsapp'],
        required: true,
        description: 'Канал: telegram или whatsapp',
      },
      chat_id: {
        type: 'string',
        required: true,
        description: 'ID чата: для Telegram число, для WhatsApp jid (79991234567@s.whatsapp.net)',
      },
      question: {
        type: 'string',
        required: true,
        description: 'Текст вопроса, конкретный и короткий',
      },
      original_message_id: {
        type: 'integer',
        description: 'ID исходного сообщения в базе Asist24',
      },
    },
    output: {
      schema: { type: 'json' },
      render: (_args, value) => [{
        type: 'text',
        text: value && value.dialog_id
          ? `диалог #${value.dialog_id} открыт (${value.messenger}), ждём ответ`
          : 'вопрос не отправлен',
      }],
    },
    async execute(args, exec) {
      const token = process.env[tokenEnv] || process.env.ASSIST_TOKEN || '';
      if (!token) throw new Error(`не задан токен доступа Asist24 (${tokenEnv})`);
      const response = await fetch(`${baseUrl}/api/internal/tools/send-clarification`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: JSON.stringify(args),
        signal: exec && exec.signal,
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok || !data.ok) throw new Error(data.error || `HTTP ${response.status}`);
      return data.dialog;
    },
  })));

  ctx.effect(() => ctx.tools.register(defineTool({
    name: 'get_dialogs',
    description:
      'Возвращает уточняющие диалоги: ожидающие ответа (pending) или уже отвеченные ' +
      '(answered) с текстом ответа. Используй перед созданием задач по заявкам на ' +
      'ремонт и картриджи: задачу можно создавать только после ответа.',
    parameters: {
      status: {
        type: 'string',
        enum: ['pending', 'answered'],
        description: 'Какие диалоги нужны; пусто — все последние',
      },
      limit: {
        type: 'integer',
        description: 'Сколько диалогов вернуть, по умолчанию 20',
      },
    },
    output: {
      schema: { type: 'json' },
      render: (_args, value) => {
        if (!value || !Array.isArray(value.dialogs)) {
          return [{ type: 'text', text: 'диалогов нет' }];
        }
        if (!value.dialogs.length) return [{ type: 'text', text: 'диалогов нет' }];
        const lines = value.dialogs.map((item) =>
          `#${item.dialog_id} [${item.status}] ${item.messenger}/${item.chat_id}: ` +
          `${item.question}` + (item.answer ? ` → ответ: ${item.answer}` : ''));
        return [{ type: 'text', text: lines.join('\n') }];
      },
    },
    async execute(args, exec) {
      const token = process.env[tokenEnv] || process.env.ASSIST_TOKEN || '';
      if (!token) throw new Error(`не задан токен доступа Asist24 (${tokenEnv})`);
      const response = await fetch(`${baseUrl}/api/internal/tools/get-dialogs`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: JSON.stringify(args),
        signal: exec && exec.signal,
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok || !data.ok) throw new Error(data.error || `HTTP ${response.status}`);
      return data;
    },
  })));
}
