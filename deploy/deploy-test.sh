#!/usr/bin/env bash
# Пересборка тестового стенда из ветки dev (порт 8080).
set -euo pipefail

DEV_DIR="/opt/asist24-dev"
cd "$DEV_DIR"

echo "=== ветка: $(git rev-parse --abbrev-ref HEAD) ==="
git pull --ff-only origin dev

mkdir -p deploy/test-data deploy/test-inbox

cd "$DEV_DIR"
COMPOSE_PROJECT_NAME=asisttest \
  docker compose -f deploy/docker-compose.test.yml up -d --build

echo "=== проверка ==="
sleep 5
COMPOSE_PROJECT_NAME=asisttest docker compose -f deploy/docker-compose.test.yml ps
curl -s -o /dev/null -w "test health: %{http_code}\n" http://127.0.0.1:8080/api/health
