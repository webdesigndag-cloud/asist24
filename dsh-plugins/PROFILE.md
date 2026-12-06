# Профиль DSH `asist24`

Готовый профиль агента: базовые бандлы DSH + семь инструментов Asist24 и
персона «персональный ассистент».

## Состав бандлов

| Бандл | Что даёт |
|---|---|
| `@deepseek-ai/dsh-base`, `@deepseek-ai/dsh-headless` | ядро агента и запуск `dsh --profile asist24` |
| `@asist24/dsh-tool-create-tracker-issue` | `create_tracker_issue` |
| `@asist24/dsh-tool-create-calendar-event` | `create_calendar_event` |
| `@asist24/dsh-tool-fetch-emails` | `fetch_emails` |
| `@asist24/dsh-tools-telegram` | `fetch_telegram_messages`, `send_telegram_message` |
| `@asist24/dsh-tools-whatsapp` | `fetch_whatsapp_messages`, `send_whatsapp_message` |
| `@asist24/dsh-tool-send-clarification` | `send_clarification` |
| `@asist24/dsh-tool-analyze-heuristic` | `analyze_heuristic` |

## Сборка профиля с нуля

```bash
export PATH=/opt/node24/bin:/opt/dsh/bin:$PATH
export DSH_HOME=/opt/dsh-home

# 1. шаблон из headless
dsh --profile asist24 --from-default-profile headless

# 2. плагины (каталоги из этого репозитория, скопированные на сервер)
for name in create-tracker-issue create-calendar-event fetch-emails \
            telegram-tools whatsapp-tools send-clarification analyze-heuristic; do
  dsh plugin --profile asist24 add "/opt/asist24-plugins/$name"
done

# 3. персона — скопировать cordis.patch.yml из этого каталога
cp cordis.patch.yml /opt/dsh-home/profiles/asist24/cordis.patch.yml
```

## Запуск

```bash
export DSH_HOME=/opt/dsh-home
export DEEPSEEK_API_KEY=...     # ключ DeepSeek
export ASSIST_TOKEN=...         # токен доступа Asist24
dsh --profile asist24 "забери новые письма и создай задачи"
```

## Проверка

```bash
dsh --profile asist24 --dump-config | grep -c 'asist24-'   # 7
```

## Замечания

- Зависимость `@deepseek-ai/dsh-tools` нужно ставить внутрь каталога каждого
  плагина (`npm install` там), иначе при link-установке она не резолвится.
- Схема вывода инструментов использует `schema: { type: 'json' }`:
  DSL не поддерживает `required` внутри object-схемы.
