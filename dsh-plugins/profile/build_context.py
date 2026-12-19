#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Автоконтекст: печатает шапку активных обращений (запрос к Asist24 API)
+ непрочитанные сообщения координации (coordination_pending.json от precheck.watch)."""
import json
import os
import urllib.request

BASE = os.environ.get("ASSIST_BASE", "https://asist24.ru").rstrip("/")
TOKEN = os.environ.get("ASSIST_TOKEN", "")
COORD_PENDING = "/opt/asist24-agent/coordination_pending.json"


def coordination_text():
    try:
        with open(COORD_PENDING, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:  # noqa: BLE001
        return ""
    items = data.get("items") or []
    if not items:
        return ""
    lines = ["⚠ НОВОЕ В КООРДИНАЦИИ (GitHub PR #3 / ветка feature/procurement-api; прочитай и, если нужен ответ — reply_coordination):"]
    for it in items[-10:]:
        if it.get("type") == "comment":
            lines.append(f"--- комментарий #{it.get('id')} · {it.get('created_at') or ''} · {it.get('author') or ''} · {it.get('url') or ''}")
            lines.append(str(it.get("body") or "")[:4000])
        else:
            lines.append(f"--- коммит {it.get('short') or str(it.get('sha') or '')[:7]} · {it.get('message') or ''} · {it.get('url') or ''}")
            files = it.get("files") or []
            if files:
                lines.append("файлы: " + ", ".join(str(f) for f in files[:30]))
    return "\n".join(lines)


def main():
    text = ""
    try:
        request = urllib.request.Request(
            BASE + "/api/internal/tools/context-digest",
            data=b"{}",
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + TOKEN},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=60) as response:
            data = json.loads(response.read().decode("utf-8"))
        text = data.get("text") or ""
    except Exception:  # noqa: BLE001
        text = ""
    coord = coordination_text()
    if coord:
        print(coord + "\n\n" + text)
    else:
        print(text)


if __name__ == "__main__":
    main()
