#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Watchdog Asist24: если heartbeat агента старше 15 минут — пишет владельцу в Telegram (не чаще раза в час)."""
import json
import time
import urllib.request

HB = "/opt/asist24-agent/last_heartbeat"
ALERT = "/opt/asist24-agent/watchdog_last_alert"


def read_int(path):
    try:
        return int(open(path).read().strip())
    except Exception:  # noqa: BLE001
        return 0


now = int(time.time())
last = read_int(HB)
if now - last < 900:
    raise SystemExit(0)
if now - read_int(ALERT) < 3600:
    raise SystemExit(0)
open(ALERT, "w").write(str(now))

token = ""
for line in open("/opt/asist24-agent/env", encoding="utf-8"):
    if line.startswith("ASSIST_TOKEN="):
        token = line.split("=", 1)[1].strip()

text = ("Asist24: таймер агента не запускался более 15 минут (heartbeat %d сек назад). "
        "Проверьте: systemctl status asist24-agent.timer" % (now - last))
request = urllib.request.Request(
    "https://asist24.ru/api/internal/tools/notify-owner",
    data=json.dumps({"text": text}).encode("utf-8"),
    headers={"Content-Type": "application/json", "Authorization": "Bearer " + token},
    method="POST",
)
try:
    print(urllib.request.urlopen(request, timeout=30).read().decode()[:200])
except Exception as exc:  # noqa: BLE001
    print("watchdog notify failed:", exc)
