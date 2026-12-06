/**
 * Asist24: инструмент create_calendar_event для DSH.
 *
 * Создаёт событие в Яндекс.Календаре через HTTP-обёртку Asist24.
 * Идемпотентность обеспечивает сервер (task_id / ref).
 */

import { defineTool } from '@deepseek-ai/dsh-tools';

export const name = 'asist24-create-calendar-event';
export const inject = ['tools'];

export function apply(ctx, config = {}) {
  const baseUrl = String(config.baseUrl || 'https://asist24.ru').replace(/\/+$/, '');
  const tokenEnv = String(config.tokenEnv || 'ASSIST_TOKEN');

  ctx.effect(() => ctx.tools.register(defineTool({
    name: 'create_calendar_event',
    description:
      'Создаёт событие в Яндекс.Календаре через Asist24. ' +
      'Идемпотентно: повторный вызов с тем же task_id или ref возвращает существующий UID. ' +
      'Возвращает uid события и href календаря.',
    parameters: {
      summary: {
        type: 'string',
        required: true,
        description: 'Название события: что и с кем, до 120 символов',
      },
      start: {
        type: 'string',
        required: true,
        description: 'Начало в формате ISO: YYYY-MM-DDTHH:MM (локальное время Москвы)',
      },
      duration_min: {
        type: 'integer',
        description: 'Длительность в минутах, по умолчанию 60',
      },
      description: {
        type: 'string',
        description: 'Описание: контекст письма, этапы, ссылки',
      },
      calendar_href: {
        type: 'string',
        description: 'Путь календаря; если не указан — календарь из настроек Asist24',
      },
      task_id: {
        type: 'integer',
        description: 'ID задачи в базе Asist24 — для идемпотентности и связи',
      },
      ref: {
        type: 'string',
        description: 'Собственный ключ идемпотентности',
      },
    },
    output: {
      schema: { type: 'json' },
      render: (_args, value) => [{
        type: 'text',
        text: value && value.uid
          ? `${value.uid}${value.duplicate ? ' (уже существовало)' : ''}`
          : 'Событие не создано',
      }],
    },
    async execute(args, exec) {
      const token = process.env[tokenEnv] || process.env.ASSIST_TOKEN || '';
      if (!token) throw new Error(`не задан токен доступа Asist24 (${tokenEnv})`);

      const response = await fetch(`${baseUrl}/api/internal/tools/create-calendar-event`, {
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
      return data.event;
    },
  })));
}
