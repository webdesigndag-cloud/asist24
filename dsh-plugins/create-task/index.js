/**
 * Asist24: инструмент create_task.
 *
 * Создаёт задачу в базе Asist24 — она сразу видна в PWA и Android-приложении.
 */

import { defineTool } from '@deepseek-ai/dsh-tools';

export const name = 'asist24-create-task';
export const inject = ['tools'];

export function apply(ctx, config = {}) {
  const baseUrl = String(config.baseUrl || 'https://asist24.ru').replace(/\/+$/, '');
  const tokenEnv = String(config.tokenEnv || 'ASSIST_TOKEN');

  ctx.effect(() => ctx.tools.register(defineTool({
    name: 'create_task',
    description:
      'Создаёт задачу в базе Asist24 (её видят PWA и Android). ' +
      'Идемпотентно по task_id/ref/msg_id: повтор не создаёт дубликат. ' +
      'Возвращает id задачи.',
    parameters: {
      text: {
        type: 'string',
        required: true,
        description: 'Формулировка задачи: глагол + объект',
      },
      date: {
        type: 'string',
        description: 'Плановый день YYYY-MM-DD',
      },
      time: {
        type: 'string',
        description: 'Время начала HH:MM (для календарных событий)',
      },
      priority: {
        type: 'string',
        enum: ['low', 'normal', 'high', 'critical'],
        description: 'Приоритет',
      },
      category: {
        type: 'string',
        description: 'Категория: work, personal, finance, health',
      },
      steps: {
        type: 'string',
        description: 'Этапы задачи по одному в строке (2–6 штук)',
      },
      msg_id: {
        type: 'integer',
        description: 'ID исходного сообщения в базе Asist24',
      },
      ref: {
        type: 'string',
        description: 'Свой ключ идемпотентности',
      },
      dialog_id: {
        type: 'integer',
        description: 'ID отвеченного диалога: после создания задачи он закроется',
      },
    },
    output: {
      schema: { type: 'json' },
      render: (_args, value) => [{
        type: 'text',
        text: value && value.task_id
          ? `задача #${value.task_id}${value.duplicate ? ' (уже была)' : ''}`
          : 'задача не создана',
      }],
    },
    async execute(args, exec) {
      const token = process.env[tokenEnv] || process.env.ASSIST_TOKEN || '';
      if (!token) throw new Error(`не задан токен доступа Asist24 (${tokenEnv})`);
      const response = await fetch(`${baseUrl}/api/internal/tools/create-task`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: JSON.stringify(args),
        signal: exec && exec.signal,
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok || !data.ok) throw new Error(data.error || `HTTP ${response.status}`);
      return data.task;
    },
  })));
}
