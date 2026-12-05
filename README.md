# Asist24 — ассистент по почте, WhatsApp и задачам

Мобильное приложение (Android APK + PWA) и сервер, который читает письма из
Яндекс.Почты по IMAP, разбирает их (эвристика или DeepSeek) и превращает просьбы
в чек-лист дел. Работает на VPS, доступно через HTTPS.

- Прод: https://asist24.ru
- Сервер: `/opt/assistant-src` (ветка `main`)
- Тестовая среда: `/opt/asist24-dev` (ветка `dev`), http://167.17.182.252:8080

## Структура

```
assistant/      сервер приложения (stdlib), PWA, анализатор, импорт WhatsApp
android/        нативное приложение: Java + build.py (aapt2 → javac → d8 → apksigner)
deploy/         Docker, Caddy (HTTPS), установка на VPS
mail_fetch.py   модуль чтения IMAP (используется сервером)
tools/          локальный Android SDK (в репозиторий не входит)
```

## Ветки

| Ветка | Назначение | Куда разворачивается |
|---|---|---|
| `main` | продакшен, только проверенное | https://asist24.ru |
| `dev` | вся разработка и эксперименты | http://167.17.182.252:8080 |

Порядок работы: правки → коммит в `dev` → тест на тестовом стенде → merge в `main`
→ пересборка прода. Подробно — в `deploy/WORKFLOW.md`.

## Быстрый старт локально

```powershell
python assistant/app.py --demo          # http://127.0.0.1:8765
python android/build.py                 # собрать APK
```

## Развёртывание

```bash
cd /opt/assistant-src/deploy
docker compose up -d --build
```

Подробности: `deploy/README.md`, `deploy/BUYING.md`, `deploy/STATUS.md`.

## Безопасность

Пароль приложения Яндекса и токен доступа хранятся только на сервере в
`deploy/.env` и `deploy/data/config.json` (оба в `.gitignore`). SSH — по ключу,
вход по паролю отключён.
