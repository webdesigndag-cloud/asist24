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
echo "$now" > /opt/asist24-agent/last_heartbeat   # пульс для watchdog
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

# Дневной лимит запусков LLM (защита от перерасхода)
LLM_DAILY_LIMIT=${LLM_DAILY_LIMIT:-300}
today_utc=$(date -u +%F)
runs_today=$(grep -c "^===== ${today_utc}T.*запуск агента" /var/log/asist24-agent.log 2>/dev/null || true)
runs_today=${runs_today:-0}
if [ "$runs_today" -ge "$LLM_DAILY_LIMIT" ]; then
  echo "===== $(date -Is) дневной лимит запусков LLM ($runs_today/$LLM_DAILY_LIMIT) — пропуск ====="
  if [ ! -f "/opt/asist24-agent/budget_notified_$today_utc" ]; then
    touch "/opt/asist24-agent/budget_notified_$today_utc"
    python3 /opt/asist24-agent/notify_owner.py "Asist24: исчерпан дневной лимит запусков LLM ($runs_today/$LLM_DAILY_LIMIT). Новые сообщения не обрабатываются до завтра." >/dev/null || true
  fi
  exit 0
fi

# Автоконтекст: короткая шапка активных обращений в каждый промт
ctx_file=/tmp/asist24-context.txt
python3 /opt/asist24-agent/build_context.py > "$ctx_file" 2>/dev/null || true
full_prompt=/tmp/asist24-prompt-full.txt
cat "$prompt_file" > "$full_prompt"
if [ -s "$ctx_file" ]; then
  { echo; echo "---"; cat "$ctx_file"; } >> "$full_prompt"
fi

# Роутинг моделей: чаты (уточнения, ITSM) → deepseek-v4-pro; почтовые прогоны → flash (по умолчанию)
model_args=()
if [ "$mailflag" = "chats" ] && [ -f /opt/asist24-agent/model-pro.patch.yml ]; then
  model_args=(--patch /opt/asist24-agent/model-pro.patch.yml)
fi

echo "===== $(date -Is) запуск агента ($mode)${model_args:+ [pro]} ====="
flock -n /tmp/asist24-agent.lock timeout 540 \
  dsh --profile asist24 "${model_args[@]}" "$(cat "$full_prompt")" 2>&1 | tail -40
rc=${PIPESTATUS[0]:-0}
rclast=$rc
if [ "$rc" -ne 0 ] && [ ${#model_args[@]} -gt 0 ]; then
  echo "===== $(date -Is) повтор с flash после ошибки ($rc) ====="
  flock -n /tmp/asist24-agent.lock timeout 540 \
    dsh --profile asist24 "$(cat "$full_prompt")" 2>&1 | tail -40
  rclast=${PIPESTATUS[0]:-0}
fi
if [ "$rclast" -eq 0 ] && [ -f /opt/asist24-agent/coordination_pending.json ]; then
  rm -f /opt/asist24-agent/coordination_pending.json
  echo "coordination: pending cleared"
fi
echo "===== $(date -Is) завершено ====="
