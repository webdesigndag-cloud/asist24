#!/usr/bin/env bash
# Установка ассистента на Ubuntu 22.04/24.04 (Docker + Caddy + HTTPS).
# Запуск:  sudo bash install.sh
set -euo pipefail

cd "$(dirname "$0")"

log() { printf "\n\033[1;36m%s\033[0m\n" "$*"; }

if [ "$(id -u)" -ne 0 ]; then
  echo "Запустите от root: sudo bash install.sh" >&2
  exit 1
fi

log "1/5 Проверяю Docker"
if ! command -v docker >/dev/null 2>&1; then
  apt-get update -y
  apt-get install -y ca-certificates curl
  curl -fsSL https://get.docker.com | sh
fi
docker --version
docker compose version >/dev/null

log "2/5 Настройки"
if [ ! -f .env ]; then
  read -rp "Домен (например assistant.вашдомен.ru): " DOMAIN_INPUT
  TOKEN="$(openssl rand -base64 24 | tr -d '/+=' | cut -c1-32)"
  {
    echo "DOMAIN=${DOMAIN_INPUT}"
    echo "ASSIST_TOKEN=${TOKEN}"
    echo "TZ=Europe/Moscow"
    echo "LETSENCRYPT_EMAIL="
    echo "LLM_PROVIDER=deepseek"
    echo "DEEPSEEK_API_KEY="
    echo "ANTHROPIC_API_KEY="
    echo "GEMINI_API_KEY="
  } > .env
  chmod 600 .env
  echo "Создан .env, токен доступа: ${TOKEN}"
else
  echo ".env уже существует — использую его"
fi

mkdir -p data inbox
chown -R 1000:1000 data inbox 2>/dev/null || true

log "3/5 Брандмауэр"
if command -v ufw >/dev/null 2>&1; then
  ufw allow 22/tcp  >/dev/null 2>&1 || true
  ufw allow 80/tcp  >/dev/null 2>&1 || true
  ufw allow 443/tcp >/dev/null 2>&1 || true
  ufw --force enable >/dev/null 2>&1 || true
  echo "ufw: 22, 80, 443 открыты; 8765 наружу не открывается"
fi

log "4/5 Сборка и запуск"
docker compose up -d --build

log "5/5 Проверка"
sleep 8
docker compose ps
. ./.env
echo
echo "Приложение: https://${DOMAIN}"
echo "Токен:      ${ASSIST_TOKEN}"
echo
echo "Сертификат Let's Encrypt выдаётся при первом обращении по домену."
echo "Логи:   docker compose logs -f caddy"
echo "Статус: docker compose ps"
echo
echo "Если домен ещё не указывает на этот сервер — сначала A-запись, потом откройте https://${DOMAIN}"
