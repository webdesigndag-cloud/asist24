#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Автоконтекст: печатает шапку активных обращений (запрос к Asist24 API)."""
import json
import os
import urllib.request

BASE = os.environ.get("ASSIST_BASE", "https://asist24.ru").rstrip("/")
TOKEN = os.environ.get("ASSIST_TOKEN", "")


def main():
    try:
        request = urllib.request.Request(
            BASE + "/api/internal/tools/context-digest",
            data=b"{}",
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + TOKEN},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=60) as response:
            data = json.loads(response.read().decode("utf-8"))
        print(data.get("text") or "")
    except Exception as exc:  # noqa: BLE001
        # не роняем run.sh — просто без автоконтекста
        print("")


if __name__ == "__main__":
    main()
