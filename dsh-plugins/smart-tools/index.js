/**
 * Asist24: умные инструменты.
 *  - search_registry: поиск по всем справочникам ITSM (отделы, кабинеты, принтеры, картриджи).
 *  - get_chat_context: карточка обращения — сообщения, вопросы/ответы, задачи, эскалации.
 */
import fs from 'node:fs';
import { defineTool } from '@deepseek-ai/dsh-tools';

export const name = 'asist24-smart-tools';
export const inject = ['tools'];

export function apply(ctx, config = {}) {
  const baseUrl = String(config.baseUrl || 'https://asist24.ru').replace(/\/+$/, '');
  const tokenEnv = String(config.tokenEnv || 'ASSIST_TOKEN');

  async function call(path, args, signal) {
    const token = process.env[tokenEnv] || process.env.ASSIST_TOKEN || '';
    if (!token) throw new Error(`не задан токен доступа Asist24 (${tokenEnv})`);
    const response = await fetch(`${baseUrl}/api/internal/tools/${path}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
      body: JSON.stringify(args || {}),
      signal,
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || !data.ok) throw new Error(data.error || `HTTP ${response.status}`);
    return data;
  }

  ctx.effect(() => ctx.tools.register(defineTool({
    name: 'search_registry',
    description:
      'Ищет по всем справочникам ITSM сразу: отделы (с адресом), кабинеты отделов, принтеры ' +
      '(с совместимыми картриджами) и модели картриджей (с остатком). Вызывай ПЕРЕД тем, как ' +
      'спрашивать человека об отделе, кабинете, модели принтера/картриджа: ответ может уже быть ' +
      'в справочнике. Примеры: «бухгалтерия» → кабинет «Бухгалтерия» отдела «Офис»; ' +
      '«Дахадаева» → отделы по этому адресу; «P1102» → принтеры HP LaserJet P1102.',
    parameters: {
      query: { type: 'string', description: 'Слово или фраза для поиска (отдел, кабинет, модель, адрес)' },
      limit: { type: 'integer', description: 'Сколько результатов вернуть (по умолчанию 15)' },
    },
    output: {
      schema: { type: 'json' },
      render: (_args, value) => {
        if (!value || !value.results || !value.results.length) {
          return [{ type: 'text', text: `По запросу «${_args.query}» в справочниках ничего не найдено.` }];
        }
        const lines = [`Найдено ${value.count} по запросу «${value.query}»:`];
        for (const r of value.results.slice(0, 20)) {
          if (r.type === 'department') {
            lines.push(`- [отдел id ${r.id}] ${r.name}${r.organizationName ? ' · ' + r.organizationName : ''}; адрес: ${r.floor || '—'}; принтеров в реестре: ${r.printers}`);
          } else if (r.type === 'room') {
            lines.push(`- [кабинет] «${r.name}» — отдел «${r.departmentName}»${r.organizationName ? ' · ' + r.organizationName : ''} (departmentId ${r.departmentId}); ${r.floor || ''}`);
          } else if (r.type === 'printer') {
            lines.push(`- [принтер id ${r.id}] ${r.name}; отдел: ${r.departmentName}; кабинет: ${r.room}; расходники: ${(r.supplies || []).join(', ') || '—'}`);
          } else if (r.type === 'equipment') {
            lines.push(`- [техника id ${r.id}] ${r.name}; ${r.categoryName || ''}; каб. ${r.room || '—'}; отдел: ${r.departmentName || r.departmentId}; инв. ${r.inventoryNumber || '—'}${r.hasOpenRepair ? '; есть открытый ремонт' : ''}`);
          } else if (r.type === 'cartridge') {
            lines.push(`- [картридж id ${r.id}] ${r.name}; на складе: ${r.inStock}; ${r.color || ''} ${r.consumableType || ''}`);
          }
        }
        return [{ type: 'text', text: lines.join('\n') }];
      },
    },
    async execute(args, exec) {
      return await call('search-registry', { query: args.query, limit: args.limit }, exec && exec.signal);
    },
  })));

  ctx.effect(() => ctx.tools.register(defineTool({
    name: 'get_chat_context',
    description:
      'Карточка обращения по чату: последние сообщения переписки, все вопросы/ответы (диалоги), ' +
      'связанные задачи и эскалации. Вызывай ПЕРЕД уточняющим вопросом или созданием заявки, ' +
      'чтобы понять контекст: что уже спрашивали, что человек уже ответил, какой номер задачи. ' +
      'Передай chat_id (или msg_id).',
    parameters: {
      chat_id: { type: 'string', description: 'chat_id чата (например 88622439100435@lid)' },
      msg_id: { type: 'integer', description: 'ID сообщения из этого чата (если нет chat_id)' },
      messenger: { type: 'string', enum: ['whatsapp', 'telegram'], description: 'Мессенджер (обычно определяется сам)' },
      name: { type: 'string', description: 'Имя собеседника (для telegram, где chat_id не хранится в subject)' },
      limit: { type: 'integer', description: 'Сколько последних сообщений/диалогов вернуть' },
      days: { type: 'integer', description: 'Глубина контекста: сколько последних дней переписки смотреть (например 2)' },
    },
    output: {
      schema: { type: 'json' },
      render: (_args, value) => {
        const lines = [`Чат ${value.messenger} ${value.chat_id}${value.person ? ' — ' + value.person : ''}`];
        if (value.dialogs && value.dialogs.length) {
          lines.push('Диалоги (свежие сверху):');
          for (const d of value.dialogs.slice(0, 8)) {
            lines.push(`#${d.id} [${d.status}] Вопрос: ${d.question} | Ответ: ${d.answer || '—'}`);
          }
        }
        if (value.messages && value.messages.length) {
          lines.push('Последние сообщения (свежие сверху):');
          for (const m of value.messages.slice(0, 15)) {
            lines.push(`- ${m.ts}: ${m.body}`);
          }
        }
        if (value.tasks && value.tasks.length) {
          lines.push('Задачи: ' + value.tasks.map((t) => `#${t.id} ${t.text}${t.done ? ' (готово)' : ''}${t.planned_date ? ' — ' + t.planned_date : ''}`).join('; '));
        }
        if (value.escalations && value.escalations.length) {
          lines.push('Эскалации: ' + value.escalations.map((e) => `#${e.id} [${e.status}] ${e.reason}`).join('; '));
        }
        if (value.tickets && value.tickets.length) {
          lines.push('Заявки: ' + value.tickets.map((t) => `${t.number} [${t.last_status_name || 'новая'}]${t.closed ? ' (закрыта)' : ''}`).join('; '));
        }
        return [{ type: 'text', text: lines.join('\n') }];
      },
    },
    async execute(args, exec) {
      return await call('chat-context', args, exec && exec.signal);
    },
  })));

  ctx.effect(() => ctx.tools.register(defineTool({
    name: 'remember',
    description:
      'Запомнить устойчивый факт (соответствие «кабинет → отдел», как люди называют вещи). ' +
      'НЕ записывай сюда «сотрудник X работает в отделе Y»: люди обращаются по разным отделам, их переводят.',
    parameters: {
      key: { type: 'string', description: 'Ключ факта, например «кабинет Бухгалтерия»' },
      value: { type: 'string', description: 'Значение, например «отдел Офис, Дахадаева 66, 2 этаж»' },
    },
    output: {
      schema: { type: 'json' },
      render: (_args, value) => [{ type: 'text', text: `Запомнил: ${value.key} → ${value.value}` }],
    },
    async execute(args, exec) {
      return await call('remember', { key: args.key, value: args.value }, exec && exec.signal);
    },
  })));

  ctx.effect(() => ctx.tools.register(defineTool({
    name: 'recall',
    description: 'Найти сохранённые факты памяти (по ключу или значению).',
    parameters: {
      query: { type: 'string', description: 'Что искать (пусто — последние факты)' },
    },
    output: {
      schema: { type: 'json' },
      render: (_args, value) => [{
        type: 'text',
        text: (value.items && value.items.length)
          ? value.items.map((i) => `${i.key} → ${i.value}`).join('\n')
          : 'В памяти ничего не найдено.',
      }],
    },
    async execute(args, exec) {
      return await call('recall', args, exec && exec.signal);
    },
  })));

  ctx.effect(() => ctx.tools.register(defineTool({
    name: 'move_equipment',
    description:
      'Перемещает единицу техники в другой отдел/кабинет: создаёт акт перемещения в ITSM ' +
      '(АКТ-ПЕР-…) и меняет отдел/кабинет в карточке. Вызывай после того, как уточнил: ' +
      'что перемещаем (модель + кабинет/отдел или equipment_id), КУДА (отдел и кабинет назначения), причину. ' +
      'Возвращает act_number. Идемпотентности нет — не вызывай повторно.',
    parameters: {
      equipment_id: { type: 'integer', description: 'ID техники из search_registry (если известен)' },
      model: { type: 'string', description: 'Модель техники (например HP LaserJet P1102)' },
      department: { type: 'string', description: 'Отдел, где техника сейчас (для поиска)' },
      room: { type: 'string', description: 'Кабинет, где техника сейчас (для поиска)' },
      to_department: { type: 'string', description: 'Отдел назначения (название из реестра)' },
      to_room: { type: 'string', description: 'Кабинет назначения' },
      comment: { type: 'string', description: 'Причина/комментарий к перемещению' },
    },
    output: {
      schema: { type: 'json' },
      render: (_args, value) => [{
        type: 'text',
        text: value && value.act_number
          ? `Перемещено: ${value.model || ''} — ${value.from_department || ''} (${value.from_room || ''}) → ${value.to_department || ''} (${value.to_room || ''}). Акт ${value.act_number}.`
          : 'Перемещение не выполнено.',
      }],
    },
    async execute(args, exec) {
      const data = await call('move-equipment', args, exec && exec.signal);
      return data.result;
    },
  })));

  ctx.effect(() => ctx.tools.register(defineTool({
    name: 'search_itsm_history',
    description:
      'Ищет по истории ITSM: заявки на картриджи, ремонт, закупки, техника, события перемещений. ' +
      'Используй для вопросов «что было с этим принтером», «кто жаловался на похожее», ' +
      '«какие были перемещения», «что за заявка CR-…». Возвращает номер, дату, статус, сниппет, ссылку. ' +
      'Ссылайся на номер и дату из результата.',
    parameters: {
      query: { type: 'string', description: 'Слова для поиска (модель, кабинет, номер заявки, симптом)' },
      kind: { type: 'string', description: 'Фильтр: cartridge | repair | procurement | equipment | event (необязательно)' },
      limit: { type: 'integer', description: 'Сколько результатов вернуть (по умолчанию 5)' },
    },
    output: {
      schema: { type: 'json' },
      render: (_args, value) => {
        if (!value || !value.results || !value.results.length) {
          return [{ type: 'text', text: `По истории ITSM «${_args.query}» ничего не найдено.` }];
        }
        const lines = [`Найдено ${value.count} по истории ITSM «${value.query}»:`];
        for (const r of value.results.slice(0, 10)) {
          lines.push(`- [${r.kind}] ${r.number || '—'} · ${r.title || ''} · ${r.date || '—'} · ${r.status || '—'}\n  ${r.snippet || ''}${r.url ? `\n  ${r.url}` : ''}`);
        }
        return [{ type: 'text', text: lines.join('\n') }];
      },
    },
    async execute(args, exec) {
      return await call('search-itsm-history', { query: args.query, kind: args.kind, limit: args.limit }, exec && exec.signal);
    },
  })));

  ctx.effect(() => ctx.tools.register(defineTool({
    name: 'web_price_search',
    description:
      'Поиск цен в магазинах DNS, Яндекс Маркет, Авито, Ozon, Wildberries. Вызывай ТОЛЬКО при явном вопросе ' +
      'о цене («сколько стоит», «цена», «почём», «сколько будет стоить», «по какой цене») — не при простом ' +
      'упоминании предмета. Возвращает заголовки, ссылки и цены. Указывай источник и оговорку, что цена ориентировочная.',
    parameters: {
      query: { type: 'string', description: 'Поисковый запрос, например «картридж CE285A цена»' },
      limit: { type: 'integer', description: 'Сколько результатов вернуть (по умолчанию 5, максимум 10)' },
    },
    output: {
      schema: { type: 'json' },
      render: (_args, value) => {
        if (!value || !value.results || !value.results.length) {
          return [{ type: 'text', text: `В интернете по запросу «${_args.query}» ничего не найдено.${value && value.error ? ` (${value.error})` : ''}` }];
        }
        const b = value.best;
        if (b) {
          return [{ type: 'text', text: `Лучшая цена: ${b.price != null ? b.price + ' ₽' : '—'} — ${b.title} [${b.store || '—'}]\n  ${b.url}\nЦена ориентировочная, может отличаться.` }];
        }
        const lines = [`Найдено ${value.count} в интернете по запросу «${value.query}»:`];
        for (const r of value.results.slice(0, 10)) {
          lines.push(`- [${r.store || '—'}] ${r.title}\n  ${r.snippet}\n  ${r.url}`);
        }
        return [{ type: 'text', text: lines.join('\n') }];
      },
    },
    async execute(args, exec) {
      return await call('web-search', { query: args.query, limit: args.limit }, exec && exec.signal);
    },
  })));

  ctx.effect(() => ctx.tools.register(defineTool({
    name: 'reply_coordination',
    description:
      'Отправить комментарий-ответ в координационный канал Asist24 ↔ proga (PR #3 репозитория Dispetcher ' +
      'на feature/procurement-api). Используй, когда в блоке «⚠ НОВОЕ В КООРДИНАЦИИ» есть вопрос/сообщение, ' +
      'на которое нужно ответить proga-агенту. Метка автора добавляется автоматически.',
    parameters: {
      text: { type: 'string', description: 'Текст ответа (в формате Markdown, без метки автора)' },
    },
    output: {
      schema: { type: 'json' },
      render: (_args, value) => [{ type: 'text', text: value && value.url ? `Ответ отправлен: ${value.url}` : 'Ответ не отправлен.' }],
    },
    async execute(args, exec) {
      const text = String(args.text || '').trim();
      if (!text) throw new Error('пустой текст ответа');
      let token = '';
      try {
        token = fs.readFileSync('/opt/asist24-agent/github_token', 'utf8').trim();
      } catch (err) {
        throw new Error('нет GitHub-токена на сервере: ' + err.message);
      }
      const response = await fetch('https://api.github.com/repos/webdesigndag-cloud/Dispetcher/issues/3/comments', {
        method: 'POST',
        headers: {
          Authorization: `Bearer ${token}`,
          Accept: 'application/vnd.github+json',
          'Content-Type': 'application/json',
          'User-Agent': 'asist24-agent',
        },
        body: JSON.stringify({ body: text + '\n\n<!-- author: asist24 -->' }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.message || `GitHub HTTP ${response.status}`);
      return { ok: true, id: data.id, url: data.html_url };
    },
  })));
}
