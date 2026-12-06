/**
 * Asist24: инструмент fetch_emails для DSH.
 *
 * Забирает письма из Яндекс.Почты через Asist24, сохраняет их в базу и
 * возвращает список новых. Анализ не выполняет — это делает агент.
 */

import { defineTool } from '@deepseek-ai/dsh-tools';

export const name = 'asist24-fetch-emails';
export const inject = ['tools'];

export function apply(ctx, config = {}) {
  const baseUrl = String(config.baseUrl || 'https://asist24.ru').replace(/\/+$/, '');
  const tokenEnv = String(config.tokenEnv || 'ASSIST_TOKEN');

  ctx.effect(() => ctx.tools.register(defineTool({
    name: 'fetch_emails',
    description:
      'Забирает новые письма из Яндекс.Почты через Asist24 и сохраняет их в базу. ' +
      'Возвращает список новых писем (тема, отправитель, дата, вложения). ' +
      'Анализ не выполняет — задачи по письмам создаёт агент отдельно.',
    parameters: {
      sender: {
        type: 'string',
        description: 'Фильтр по отправителю (адрес почты); по умолчанию из настроек Asist24',
      },
      folders: {
        type: 'string',
        description: 'Папки через запятую, например "INBOX,Спам"; по умолчанию INBOX',
      },
      limit: {
        type: 'integer',
        description: 'Сколько последних писем забрать, 1–100 (по умолчанию 10)',
      },
      since: {
        type: 'string',
        description: 'Только письма начиная с даты YYYY-MM-DD',
      },
    },
    output: {
      schema: { type: 'json' },
      render: (_args, value) => {
        if (!value || !Array.isArray(value.letters)) {
          return [{ type: 'text', text: 'Письма не получены' }];
        }
        const lines = [
          `получено: ${value.fetched}, новых: ${value.new}`,
          ...value.letters.map((letter) =>
            `- ${letter.date} | ${letter.sender} | ${letter.subject}` +
            (letter.attachments && letter.attachments.length
              ? ` | вложения: ${letter.attachments.join(', ')}`
              : '')),
        ];
        return [{ type: 'text', text: lines.join('\n') }];
      },
    },
    async execute(args, exec) {
      const token = process.env[tokenEnv] || process.env.ASSIST_TOKEN || '';
      if (!token) throw new Error(`не задан токен доступа Asist24 (${tokenEnv})`);

      const response = await fetch(`${baseUrl}/api/internal/tools/fetch-emails`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify(args),
        signal: exec && exec.signal,
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok || !data.ok) {
        throw new Error(data.error || `HTTP ${response.status}`);
      }
      return data;
    },
  })));
}
