/**
 * Asist24: инструмент create_dispatch_ticket.
 *
 * Отправляет заявку на ремонт техники или замену картриджа во внешний
 * диспетчер (адрес и токен задаются в настройках Asist24).
 */

import { defineTool } from '@deepseek-ai/dsh-tools';

export const name = 'asist24-create-dispatch-ticket';
export const inject = ['tools'];

export function apply(ctx, config = {}) {
  const baseUrl = String(config.baseUrl || 'https://asist24.ru').replace(/\/+$/, '');
  const tokenEnv = String(config.tokenEnv || 'ASSIST_TOKEN');

  ctx.effect(() => ctx.tools.register(defineTool({
    name: 'create_dispatch_ticket',
    description:
      'Создаёт заявку на ремонт техники или замену картриджа во внешнем диспетчере ' +
      'заявок. Идемпотентно по ref/msg_id/task_id: повтор не создаёт дубликат. ' +
      'Используй для заявок на ремонт компьютеров, принтеров, МФУ и картриджей.',
    parameters: {
      type: {
        type: 'string',
        enum: ['cartridge', 'repair', 'other'],
        description: 'Тип заявки: картридж или ремонт',
      },
      title: { type: 'string', description: 'Кратко: что сломано (для ремонта)' },
      model: {
        type: 'string',
        description: 'Модель картриджа (например CF283A) или модели техники — для выбора из реестра',
      },
      printer: { type: 'string', description: 'Модель принтера/МФУ из реестра, если известна' },
      description: { type: 'string', description: 'Детали: симптомы, кабинет, что нужно' },
      conversation: {
        type: 'string',
        description: 'Переписка по заявке (последние сообщения диалога) — уйдёт в описание',
      },
      location: { type: 'string', description: 'Кабинет/офис' },
      department: { type: 'string', description: 'Название отдела из реестра диспетчера' },
      priority: {
        type: 'string',
        enum: ['low', 'normal', 'high', 'critical'],
        description: 'Приоритет',
      },
      task_id: { type: 'integer', description: 'ID задачи в базе Asist24' },
      msg_id: { type: 'integer', description: 'ID исходного сообщения (для файлов)' },
      ref: { type: 'string', description: 'Свой ключ идемпотентности' },
    },
    output: {
      schema: { type: 'json' },
      render: (_args, value) => [{
        type: 'text',
        text: value && value.ticket_id
          ? `заявка ${value.ticket_id}${value.duplicate ? ' (уже была)' : ''}`
          : (value ? 'заявка создана' : 'заявка не создана'),
      }],
    },
    async execute(args, exec) {
      const token = process.env[tokenEnv] || process.env.ASSIST_TOKEN || '';
      if (!token) throw new Error(`не задан токен доступа Asist24 (${tokenEnv})`);
      const response = await fetch(`${baseUrl}/api/internal/tools/create-dispatch-ticket`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: JSON.stringify(args),
        signal: exec && exec.signal,
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok || !data.ok) throw new Error(data.error || `HTTP ${response.status}`);
      return data.ticket;
    },
  })));
}
