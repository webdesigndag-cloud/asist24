#!/usr/bin/env bash
set -uo pipefail
export PATH=/opt/node24/bin:/opt/dsh/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
export DSH_HOME=/opt/dsh-home
set -a
. /opt/asist24-agent/env
set +a
cd /opt/dsh-workspace

# Почта проверяется реже чатов: раз в MAIL_INTERVAL секунд (по умолчанию 30 минут).
# Остальные запуски — только Telegram и WhatsApp.
MAIL_INTERVAL=${MAIL_INTERVAL:-1800}
STAMP=/opt/asist24-agent/last_mail_check
now=$(date +%s)
last=0
[ -f "$STAMP" ] && last=$(cat "$STAMP" 2>/dev/null || echo 0)
last=${last:-0}

prompt_file=/opt/asist24-agent/prompt-chats.txt
mode="только чаты"
mailflag="chats"
if [ $((now - last)) -ge "$MAIL_INTERVAL" ]; then
  prompt_file=/opt/asist24-agent/prompt.txt
  mode="почта + чаты"
  mailflag="mail"
  echo "$now" > "$STAMP"
fi

# Дешёвая предпроверка без LLM: забрать новое из источников и посмотреть,
# есть ли неразобранные сообщения или отвеченные диалоги.
if ! python3 /opt/asist24-agent/precheck.py "$mailflag"; then
  echo "===== $(date -Is) пропуск: нечего обрабатывать ($mode) ====="
  exit 0
fi

echo "===== $(date -Is) запуск агента ($mode) ====="
flock -n /tmp/asist24-agent.lock timeout 540 \
  dsh --profile asist24 "$(cat "$prompt_file")" 2>&1 | tail -40
echo "===== $(date -Is) завершено ====="
