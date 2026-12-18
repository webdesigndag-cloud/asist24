#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Отправка уведомления владельцу через Asist24 API (аргумент — текст)."""
import json
import sys
import urllib.request

text = " ".join(sys.argv[1:]) if len(sys.argv) > 1 else sys.stdin.read()
if not text.strip():
    raise SystemExit(0)
token = ""
for line in open("/opt/asist24-agent/env", encoding="utf-8"):
    if line.startswith("ASSIST_TOKEN="):
        token = line.split("=", 1)[1].strip()
request = urllib.request.Request(
    "https://asist24.ru/api/internal/tools/notify-owner",
    data=json.dumps({"text": text.strip()[:3000]}).encode("utf-8"),
    headers={"Content-Type": "application/json", "Authorization": "Bearer " + token},
    method="POST",
)
try:
    print(urllib.request.urlopen(request, timeout=30).read().decode()[:200])
except Exception as exc:  # noqa: BLE001
    print("notify_owner failed:", exc)
