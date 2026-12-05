#!/usr/bin/env bash
# Перенос проверенных изменений из dev в main и пересборка прода.
set -euo pipefail

PROD_DIR="/opt/assistant-src"
cd "$PROD_DIR"

echo "=== состояние dev ==="
git fetch origin
git log --oneline -5 origin/dev

echo "=== merge origin/dev -> main ==="
git checkout main
git pull --ff-only origin main
git merge --no-edit origin/dev

echo "=== push main ==="
git push origin main

echo "=== пересборка прода ==="
cd "$PROD_DIR/deploy"
docker compose up -d --build

echo "=== проверка ==="
sleep 5
curl -s -o /dev/null -w "prod health: %{http_code}\n" https://asist24.ru/api/health
git -C "$PROD_DIR" log --oneline -3
