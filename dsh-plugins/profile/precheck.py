#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""precheck.py — дешёвая проверка «есть ли что обрабатывать» без вызова LLM.

Вызывает внутренние эндпоинты Asist24, которые только забирают новые сообщения
из мостов/почты в базу и считают неразобранные/отвеченные диалоги.
Код выхода: 0 — агенту есть что делать, 3 — можно пропустить.
При ошибке проверки — 0 (лучше лишний запуск, чем потерянное сообщение).
"""
import json
import os
import sys
import urllib.request

BASE = os.environ.get("ASSIST_BASE", "https://asist24.ru").rstrip("/")
TOKEN = os.environ.get("ASSIST_TOKEN", "")


def call(path, payload):
    request = urllib.request.Request(
        BASE + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": "Bearer " + TOKEN, "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=90) as response:
        return json.loads(response.read().decode("utf-8"))


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "chats"
    result = {"mode": mode, "tg": 0, "wa": 0, "mail": 0, "pending": 0, "answered": 0}
    try:
        result["tg"] = int(call("/api/internal/tools/fetch-telegram-messages", {}).get("new") or 0)
        result["wa"] = int(call("/api/internal/tools/fetch-whatsapp-messages", {}).get("new") or 0)
        if mode == "mail":
            result["mail"] = int(call("/api/internal/tools/fetch-emails", {"limit": 5}).get("new") or 0)
        result["pending"] = int(call("/api/internal/tools/pending-messages", {"limit": 1}).get("pending_total") or 0)
        result["answered"] = int(call("/api/internal/tools/get-dialogs", {"status": "answered", "limit": 1}).get("count") or 0)
        try:
            retry = call("/api/internal/tools/retry-escalations", {})
            result["escalations_resolved"] = len(((retry.get("result") or {}).get("resolved")) or [])
        except Exception as exc:  # noqa: BLE001
            result["escalations_error"] = str(exc)[:200]
        try:
            pr = call("/api/internal/tools/proactive-tick", {})
            result["proactive"] = pr.get("result") or {}
        except Exception as exc:  # noqa: BLE001
            result["proactive_error"] = str(exc)[:200]
        try:
            st = call("/api/internal/tools/check-ticket-statuses", {})
            result["ticket_statuses_changed"] = (st.get("result") or {}).get("changed", 0)
        except Exception as exc:  # noqa: BLE001
            result["ticket_statuses_error"] = str(exc)[:200]
        try:
            hs = call("/api/internal/tools/sync-itsm-history", {})
            result["history_sync"] = hs.get("result") or {}
        except Exception as exc:  # noqa: BLE001
            result["history_sync_error"] = str(exc)[:200]
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"error": str(exc), "action": "run"}, ensure_ascii=False))
        return 0

    total = result["tg"] + result["wa"] + result["mail"] + result["pending"] + result["answered"]
    result["action"] = "run" if total > 0 else "skip"
    print(json.dumps(result, ensure_ascii=False))
    return 0 if total > 0 else 3


if __name__ == "__main__":
    sys.exit(main())
