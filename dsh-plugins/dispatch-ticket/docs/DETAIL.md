# Заявка в диспетчер

Инструмент `create_dispatch_ticket` отправляет заявку на ремонт техники или
замену картриджа во внешний диспетчер заявок.

## Что нужно настроить

В настройках Asist24 (раздел «Диспетчер заявок»):

- `dispatcher_enabled` — включить синхронизацию;
- `dispatcher_url` — адрес диспетчера (после переноса — новый домен);
- `dispatcher_path` — путь создания заявки, по умолчанию `/api/tickets`;
- `dispatcher_method` — `POST` (по умолчанию) или `PUT`;
- `dispatcher_token`, `dispatcher_auth_header` (`Authorization`),
  `dispatcher_auth_scheme` (`Bearer`);
- `dispatcher_health_path` — путь проверки связи, по умолчанию `/health`;
- `dispatcher_field_map` — JSON-маппинг имён полей, если у диспетчера другие
  названия: `{"title": "subject", "location": "room"}`.

## Какие поля уходят

`external_id`, `title`, `description`, `type` (`repair` | `cartridge` | `other`),
`priority`, `due_date`, `location`, `contact`, `source`.

## Идемпотентность

Повтор с тем же `ref`/`msg_id`/`task_id` не создаёт вторую заявку: возвращается
ранее сохранённый номер с `duplicate: true`.

## Ограничения

- Адрес и токен задаются после переноса диспетчера — до этого инструмент
  вернёт «синхронизация с диспетчером выключена».
- Формат ответа диспетчера не стандартизирован: номер заявки берётся из `id`,
  `number`, `ticket_id` или `key`; если их нет, заявка считается созданной при
  HTTP 2xx.
