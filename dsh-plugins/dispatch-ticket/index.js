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
      'Создаёт заявку на ремонт техники, установку оборудования или замену картриджа во внешнем диспетчере ' +
      'заявок (ITSM). Идемпотентно по ref/msg_id/task_id: повтор не создаёт дубликат. ' +
      'Для картриджа сервер сам проверяет остаток на складе и, если его нет, заказывает ' +
      'закупку на 3 шт. В ответе: stock (остаток), purchase.number (номер закупки), ' +
      'purchase_error. Используй для заявок на ремонт компьютеров, принтеров, МФУ и картриджей.',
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
      equipment_id: { type: 'integer', description: 'ID устройства из search_registry: для ремонта — выбранная неисправная единица; для картриджа — принтер/МФУ; для установки не передавай' },
      printer: { type: 'string', description: 'Модель принтера/МФУ из реестра, если известна' },
      printer_id: { type: 'integer', description: 'ID принтера/МФУ из search_registry (для type=cartridge, если несколько одинаковых или выбран явно)' },
      description: { type: 'string', description: 'Детали: симптомы, кабинет, что нужно' },
      conversation: {
        type: 'string',
        description: 'Переписка по заявке (последние сообщения диалога) — уйдёт в описание',
      },
      inventory_number: { type: 'string', description: 'Инвентарный номер устанавливаемой техники — только если пользователь сам его прислал. НЕ спрашивай (пользователь добавит сам при установке)' },
      serial_number: { type: 'string', description: 'Серийный номер устанавливаемой техники — только если пользователь сам его прислал. НЕ спрашивай' },
      equipment_category: {
        type: 'integer',
        description: 'Категория техники (ProcurementCategory): 0 Принтер/МФУ/Сканер, 1 Системный блок, 2 Монитор, 3 Сетевое оборудование, 4 Партия картриджей, 5 Комплектующие и ЗИП, 6 Прочее, 7 Ноутбук, 8 Хозяйственные товары, 9 Мобильный телефон, 10 Моноблок, 11 Кассовые аппараты, 12 Эквайринги, 13 ИБП',
      },
      request_type: {
        type: 'integer',
        description: 'Для type=repair: 0 ремонт (по умолчанию), 1 замена, 2 плановое обслуживание, 3 установка оборудования',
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
      chat_id: { type: 'string', description: 'chat_id чата (например 88622439100435@lid) — для ответа в чат и эскалаций' },
      messenger: { type: 'string', enum: ['telegram', 'whatsapp'], description: 'Мессенджер, из которого пришла заявка' },
      ref: { type: 'string', description: 'Свой ключ идемпотентности' },
    },
    output: {
      schema: { type: 'json' },
      render: (_args, value) => {
        if (!value) return [{ type: 'text', text: 'заявка не создана' }];
        if (!value.ticket_id) return [{ type: 'text', text: 'заявка создана' }];
        let text = `заявка ${value.ticket_id}${value.duplicate ? ' (уже была)' : ''}`;
        if (value.stock !== undefined) {
          text += `; остаток картриджа на складе: ${value.stock}`;
        }
        if (value.purchase && value.purchase.number) {
          text += `; НА СКЛАДЕ НЕТ — создана закупка ${value.purchase.number} на ${value.purchase.quantity} шт.`;
        } else if (value.purchase_error) {
          text += `; закупка не создана: ${value.purchase_error}`;
        }
        return [{ type: 'text', text }];
      },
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
