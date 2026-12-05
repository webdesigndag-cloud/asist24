#!/usr/bin/env bash
# Пересборка продакшена из ветки main.
set -euo pipefail

PROD_DIR="/opt/assistant-src"
cd "$PROD_DIR"

echo "=== ветка: $(git rev-parse --abbrev-ref HEAD) ==="
git fetch origin
git checkout main
git pull --ff-only origin main

echo "=== пересборка контейнеров ==="
cd "$PROD_DIR/deploy"
docker compose up -d --build

echo "=== проверка ==="
sleep 5
docker compose ps
curl -s -o /dev/null -w "health: %{http_code}\n" https://asist24.ru/api/health
