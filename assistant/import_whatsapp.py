#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""import_whatsapp.py — импорт экспортированных чатов WhatsApp в базу ассистента.

Как получить файл: в WhatsApp на телефоне откройте чат → ⋮ → «Ещё» →
«Экспорт чата» → «Без файлов» → отправьте себе и положите .txt в папку
assistant/inbox/whatsapp/. Затем выполните:

    python import_whatsapp.py

Каждый чат превращается в одну запись «сообщение» (последние 40 реплик),
разбирается анализатором и порождает задачи. Повторный импорт того же чата
не дублирует записи.
"""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
ROOT = BASE.parent
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(ROOT))

import app as server  # noqa: E402
from analyze import analyze_message  # noqa: E402

INBOX = BASE / "inbox" / "whatsapp"

LINE_RE = re.compile(
    r"^\[?(?P<d>\d{1,2})[./](?P<m>\d{1,2})[./](?P<y>\d{2,4}),?\s+"
    r"(?P<hh>\d{1,2}):(?P<mm>\d{2})(?::\d{2})?\]?\s*[-–—]\s*"
    r"(?P<who>[^:]{1,60}):\s*(?P<text>.*)$"
)

SYSTEM_RE = re.compile(
    r"(изображение опущено|видео опущено|стикер опущен|документ опущен|"
    r"аудиозвонок|присоединил|изменил|удалил сообщение|"
    r"image omitted|video omitted|sticker omitted|document omitted|"
    r"call ended|joined using this group|изменил тему|изменил группу)", re.I)

MEDIA_HINT = {
    "изображение опущено": "[фото]",
    "видео опущено": "[видео]",
    "стикер опущен": "[стикер]",
    "документ опущен": "[документ]",
    "аудиозвонок": "[звонок]",
}


def parse_export(text: str) -> list[dict]:
    entries: list[dict] = []
    current = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        match = LINE_RE.match(line)
        if match:
            year = int(match.group("y"))
            if year < 100:
                year += 2000
            try:
                moment = datetime(year, int(match.group("m")), int(match.group("d")),
                                  int(match.group("hh")), int(match.group("mm")))
            except ValueError:
                continue
            current = {
                "ts": moment,
                "who": match.group("who").strip(),
                "text": match.group("text").strip(),
            }
            entries.append(current)
        elif current is not None:
            current["text"] += " " + line
    return entries


def chat_body(entries: list[dict], limit: int = 40) -> str:
    lines = []
    for entry in entries[-limit:]:
        text = entry["text"]
        if not text:
            continue
        for marker, replacement in MEDIA_HINT.items():
            if marker in text.lower():
                text = replacement
                break
        if SYSTEM_RE.search(text) and text.startswith("["):
            continue
        lines.append(f"{entry['who']}: {text}")
    return "\n".join(lines)


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    files = sorted(INBOX.glob("*.txt")) if INBOX.exists() else []
    if not files:
        print(f"Положите экспортированные чаты (.txt) в {INBOX} и повторите.")
        return

    server.init_db()
    conn = server.db()
    total = 0

    for path in files:
        chat = path.stem
        raw = path.read_text(encoding="utf-8-sig", errors="replace")
        entries = [e for e in parse_export(raw)
                   if e["text"] and not SYSTEM_RE.search(e["text"])]
        if not entries:
            print(f"  {path.name}: ничего не распознано")
            continue

        body = chat_body(entries, limit=40)
        if not body.strip():
            print(f"  {path.name}: пустой чат")
            continue

        last = entries[-1]
        ext_id = f"wa:{chat}:{last['ts'].isoformat()[:16]}"
        cur = conn.execute(
            """INSERT OR IGNORE INTO messages
               (source, ext_id, ts, sender, sender_name, subject, body, folder,
                attachments, analyzed, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,0,?)""",
            ("whatsapp", ext_id, last["ts"].isoformat(timespec="seconds"),
             last["who"], last["who"], f"WhatsApp: {chat}", body, "whatsapp",
             "", server.now_iso()),
        )
        if cur.rowcount:
            total += 1
            print(f"  {path.name}: добавлен чат «{chat}» ({len(entries)} реплик)")

    conn.commit()
    analyzed = server.analyze_pending(limit=100)
    print(f"Новых чатов: {total}, разобрано записей: {analyzed}")


if __name__ == "__main__":
    main()
