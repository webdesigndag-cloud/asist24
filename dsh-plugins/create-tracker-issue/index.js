/**
 * Asist24: инструмент create_tracker_issue для DSH.
 *
 * Создаёт задачу в Яндекс.Трекере через HTTP-обёртку Asist24.
 * Идемпотентность обеспечивает сервер (task_id / ref), плагин лишь передаёт аргументы.
 */

import { defineTool } from '@deepseek-ai/dsh-tools';

export const name = 'asist24-create-tracker-issue';
export const inject = ['tools'];

export function apply(ctx, config = {}) {
  const baseUrl = String(config.baseUrl || 'https://asist24.ru').replace(/\/+$/, '');
  const tokenEnv = String(config.tokenEnv || 'ASSIST_TOKEN');

  ctx.effect(() => ctx.tools.register(defineTool({
    name: 'create_tracker_issue',
    description:
      'Создаёт задачу в Яндекс.Трекере через Asist24. ' +
      'Идемпотентно: повторный вызов с тем же task_id или ref возвращает существующий ключ ' +
      'и не создаёт дубликат. Прикрепляет файлы исходного письма (по msg_id) и ставит ' +
      'исполнителя. Возвращает ключ (например TRACKER-12) и ссылку.',
    parameters: {
      summary: {
        type: 'string',
        required: true,
        description: 'Название задачи: глагол + объект, до 120 символов',
      },
      queue: {
        type: 'string',
        description: 'Ключ очереди Трекера; если не указан — очередь из настроек Asist24',
      },
      description: {
        type: 'string',
        description: 'Описание задачи: контекст письма и этапы (по одному в строке)',
      },
      deadline: {
        type: 'string',
        description: 'Срок в формате YYYY-MM-DD',
      },
      priority: {
        type: 'string',
        enum: ['low', 'normal', 'high', 'critical'],
        description: 'Приоритет задачи',
      },
      task_id: {
        type: 'integer',
        description: 'ID задачи в базе Asist24 — для идемпотентности и связи',
      },
      ref: {
        type: 'string',
        description: 'Собственный ключ идемпотентности, если task_id неизвестен',
      },
      assignee: {
        type: 'string',
        description: 'Логин исполнителя в Трекере; по умолчанию — владелец аккаунта',
      },
    },
    output: {
      schema: { type: 'json' },
      render: (_args, value) => [{
        type: 'text',
        text: value && value.key
          ? `${value.key}${value.duplicate ? ' (уже существовала)' : ''} ${value.url || ''}`.trim()
          : 'Задача не создана',
      }],
    },
    async execute(args, exec) {
      const token = process.env[tokenEnv] || process.env.ASSIST_TOKEN || '';
      if (!token) throw new Error(`не задан токен доступа Asist24 (${tokenEnv})`);

      const response = await fetch(`${baseUrl}/api/internal/tools/create-tracker-issue`, {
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
      return data.issue;
    },
  })));
}
