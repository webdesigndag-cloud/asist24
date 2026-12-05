# Процесс разработки и выкладки

## Ветки

| Ветка | Смысл | Где развёрнута |
|---|---|---|
| `main` | продакшен, только проверенный код | `/opt/assistant-src` → https://asist24.ru |
| `dev` | разработка, всё новое коммитим сюда | `/opt/asist24-dev` → http://167.17.182.252:8080 |

Оба стенда собираются из своих рабочих копий: прод — из `main`, тест — из `dev`.
Данные раздельные (`deploy/data` и `deploy/test-data`), поэтому тесты не ломают
реальную почту и задачи.

## Ежедневный цикл

```bash
# 1. Работаем в тестовой копии
cd /opt/asist24-dev
git pull origin dev
# ... правки ...
git add -A && git commit -m "что изменил"
git push origin dev

# 2. Пересобрать тестовый стенд и проверить
bash deploy/deploy-test.sh
# открыть http://167.17.182.252:8080 (токен — deploy/.env)

# 3. Если всё ок — переносим в прод
cd /opt/assistant-src
bash deploy/promote.sh          # merge dev -> main, push, пересборка прода

# 4. Проверить прод
curl -s -o /dev/null -w '%{http_code}\n' https://asist24.ru/api/health
```

## Правки с локальной машины (D:\Asist24)

```powershell
cd D:\Asist24
git pull
git checkout dev
# ... правки ...
git add -A; git commit -m "сообщение"; git push
```

Дальше — шаги 2–4 на сервере (или попросить агента).

## Если нужно откатить прод

```bash
cd /opt/assistant-src
git log --oneline -5
git revert <commit>            # новый коммит-отмена, безопасно
bash deploy/deploy-prod.sh
```

Жёсткий откат к тегу/коммиту — только осознанно:
`git reset --hard <commit> && bash deploy/deploy-prod.sh` (история перепишется,
нужен `push --force`).

## Правила

1. В `main` не коммитим напрямую — только merge из `dev` (hotfix допустим, но
   с последующим переносом в `dev`).
2. Секреты (`deploy/.env`, `deploy/data/config.json`, ключи) в git не попадают —
   они в `.gitignore`.
3. Перед merge тестовый стенд должен открываться и отдавать `/api/health` = 200.
4. Схема БД меняется только с обратной совместимостью (SQLite `CREATE TABLE IF
   NOT EXISTS`), иначе прод потеряет данные при откате.
5. APK пересобирается после изменений в `android/`: `python android/build.py`,
   затем файл попадает в прод-каталог `android/out/Assistant.apk` (в git не
   хранится, это артефакт).

## Автодеплой (по желанию)

Можно повесить webhook: GitHub → push в `main` → `curl` на сервер → скрипт
`deploy/deploy-prod.sh`. Не настроено: сначала нужен доступ к репозиторию.

## GitHub с сервера

Провайдер блокирует исходящий порт 22, поэтому доступ к GitHub идёт по SSH
через 443. Настройка в `/root/.ssh/config`:

```
Host github.com
  HostName ssh.github.com
  Port 443
  User git
  IdentityFile /root/.ssh/github_deploy
  IdentitiesOnly yes
```

Ключ `github_deploy` добавлен в репозиторий как deploy key с правом записи.
