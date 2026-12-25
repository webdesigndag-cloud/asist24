#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""app.py - локальный сервер мобильного ассистента (PWA).

Без внешних зависимостей: стандартная библиотека + mail_fetch.py (IMAP).

Запуск:
    python app.py                 # http://<LAN-IP>:8765
    python app.py --demo          # наполнить демо-письмами и запустить
    python app.py --port 9000

Почта читается только по IMAP read-only (BODY.PEEK), письма не помечаются
прочитанными. Пароль приложения хранится локально в config.json.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import imaplib
import json
import mimetypes
import os
import re
import socket
import sqlite3
import sys
import threading
import time
import traceback
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import urllib.request
from urllib.parse import parse_qs, quote, unquote, urlparse

BASE = Path(__file__).resolve().parent
ROOT = BASE.parent
STATIC = BASE / "static"
DATA = BASE / "data"
CONFIG_FILE = DATA / "config.json"       # в облаке живёт в volume
LEGACY_CONFIG = BASE / "config.json"     # старый путь, для локального запуска
DB_FILE = DATA / "assistant.db"
ATTACH_DIR = DATA / "attachments"

sys.path.insert(0, str(ROOT))
import mail_fetch as mf  # noqa: E402
import analyze as analyze_mod
import extract
import dispatcher
import yandex_calendar
import yandex_tracker
from analyze import analyze_message, ping as llm_ping, provider_status  # noqa: E402

PRIORITY_ORDER = {"high": 0, "medium": 1, "normal": 2, "low": 3}

DEFAULT_CONFIG = {
    "login": "",
    "password": "",
    "sender": "rcrmzrd@mail.ru",
    "folders": "INBOX",
    "limit": 20,
    "imap_host": "imap.yandex.ru",
    "imap_port": 993,
    "imap_connect_host": "",
    "imap_tls": "ssl",
    # whatsapp
    "whatsapp_enabled": False,
    "whatsapp_url": "http://whatsapp:3001",
    "whatsapp_last_seq": 0,
    # telegram через аккаунт (MTProto-мост)
    "telegram_bridge_url": "http://telegram:3002",
    "telegram_last_seq": 0,
    # выгрузка в Яндекс
    "calendar_enabled": False,
    "calendar_login": "",
    "calendar_password": "",
    "calendar_href": "",
    "tracker_enabled": False,
    "tracker_token": "",
    "tracker_org_id": "",
    "tracker_queue": "",
    "tracker_cloud": False,
    "tracker_assignee": "",
    "public_url": "https://asist24.ru",
    # диспетчер заявок (адрес/токен задаются после переноса)
    "dispatcher_enabled": False,
    "dispatcher_url": "",
    "dispatcher_token": "",
    "dispatcher_path": "/api/tickets",
    "dispatcher_method": "POST",
    "dispatcher_auth_header": "Authorization",
    "dispatcher_auth_scheme": "Bearer",
    "dispatcher_health_path": "/health",
    "dispatcher_timeout": 30,
    "dispatcher_field_map": "",
    "dispatcher_last_error": "",
    "dispatcher_login": "",
    "dispatcher_password": "",
    "dispatcher_department_id": 0,
    "dispatcher_department": "",
    "dispatcher_refs": {},
    "dispatcher_refs_at": 0,
    "last_export_error": "",
    "export_since": "",
    "digest_time": "09:00",
    "last_digest_date": "",
    "deepseek_key": "",
    # телеграм
    "telegram_token": "",
    "telegram_enabled": False,
    "telegram_offset": 0,
    # календарь
    "auto_plan": True,
    "max_per_day": 4,
    "day_start": "09:00",
}

_lock = threading.RLock()
_db_local = threading.local()


# --------------------------------------------------------------------------
# storage
# --------------------------------------------------------------------------
def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    for source in (CONFIG_FILE, LEGACY_CONFIG):
        if source.exists():
            try:
                cfg.update(json.loads(source.read_text(encoding="utf-8")))
                break
            except Exception:
                pass
    cfg["token"] = auth_token(cfg)
    return cfg


def auth_token(cfg: dict | None = None) -> str:
    """Токен доступа: из окружения или из config.json (для публичного сервера)."""
    token = (os.environ.get("ASSIST_TOKEN") or "").strip()
    if token:
        return token
    if cfg is None:
        cfg = {}
        for source in (CONFIG_FILE, LEGACY_CONFIG):
            if source.exists():
                try:
                    cfg = json.loads(source.read_text(encoding="utf-8"))
                    break
                except Exception:
                    cfg = {}
    return str(cfg.get("token") or "").strip()


def apply_llm_env(cfg: dict) -> None:
    """Ключ DeepSeek, сохранённый через интерфейс, подкладываем в окружение."""
    key = str(cfg.get("deepseek_key") or "").strip()
    if key:
        os.environ["DEEPSEEK_API_KEY"] = key
        os.environ.setdefault("LLM_PROVIDER", "deepseek")
    cfg_token = str(cfg.get("telegram_token") or "").strip()
    if cfg_token:
        os.environ["TELEGRAM_BOT_TOKEN"] = cfg_token


def save_config(cfg: dict) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    payload = {k: v for k, v in cfg.items() if k != "token"}
    CONFIG_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def db() -> sqlite3.Connection:
    conn = getattr(_db_local, "conn", None)
    if conn is None:
        DATA.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(DB_FILE, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        _db_local.conn = conn
    return conn


def init_db() -> None:
    conn = db()
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT NOT NULL,
            ext_id TEXT NOT NULL UNIQUE,
            ts TEXT NOT NULL,
            sender TEXT NOT NULL,
            sender_name TEXT DEFAULT '',
            subject TEXT DEFAULT '',
            body TEXT DEFAULT '',
            folder TEXT DEFAULT '',
            attachments TEXT DEFAULT '',
            analyzed INTEGER DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_messages_ts ON messages(ts DESC);

        CREATE TABLE IF NOT EXISTS analyses (
            msg_id INTEGER PRIMARY KEY,
            summary TEXT,
            priority TEXT,
            deadline TEXT,
            asks TEXT,
            actions TEXT,
            risks TEXT,
            links TEXT,
            engine TEXT
        );

        CREATE TABLE IF NOT EXISTS task_steps (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id INTEGER NOT NULL,
            text TEXT NOT NULL,
            done INTEGER DEFAULT 0,
            ord INTEGER DEFAULT 0,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS dialogs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            original_msg_id INTEGER,
            messenger TEXT NOT NULL,
            chat_id TEXT NOT NULL,
            question TEXT NOT NULL,
            answer TEXT,
            answer_msg_id INTEGER,
            status TEXT DEFAULT 'pending',
            created_at TEXT NOT NULL,
            answered_at TEXT
        );

        CREATE TABLE IF NOT EXISTS tool_exports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL,
            ref_key TEXT NOT NULL,
            external_id TEXT NOT NULL,
            url TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE(kind, ref_key)
        );

        CREATE TABLE IF NOT EXISTS attachments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            msg_id INTEGER,
            filename TEXT NOT NULL,
            mime TEXT DEFAULT '',
            size INTEGER DEFAULT 0,
            path TEXT NOT NULL,
            text TEXT DEFAULT '',
            note TEXT DEFAULT '',
            chars INTEGER DEFAULT 0,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            msg_id INTEGER,
            text TEXT NOT NULL,
            due TEXT,
            priority TEXT DEFAULT 'normal',
            done INTEGER DEFAULT 0,
            created_at TEXT NOT NULL,
            UNIQUE(msg_id, text)
        );
        """
    )

    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS escalations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL,
            messenger TEXT DEFAULT '',
            chat_id TEXT DEFAULT '',
            payload TEXT NOT NULL,
            reason TEXT DEFAULT '',
            status TEXT DEFAULT 'open',
            created_at TEXT NOT NULL,
            notified_at TEXT,
            resolved_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_escalations_status ON escalations(status);
        """
    )

    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS ticket_tracking (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticket_kind TEXT NOT NULL,
            number TEXT NOT NULL,
            chat_id TEXT DEFAULT '',
            messenger TEXT DEFAULT '',
            task_id INTEGER,
            last_status TEXT DEFAULT '',
            last_status_name TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT,
            reminded_at TEXT,
            closed INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS agent_state (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS memories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            key TEXT NOT NULL UNIQUE,
            value TEXT NOT NULL,
            source TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """
    )

    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS itsm_docs (
            doc_key TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            number TEXT DEFAULT '',
            title TEXT DEFAULT '',
            body TEXT DEFAULT '',
            department_id INTEGER,
            equipment_id INTEGER,
            equipment_title TEXT,
            document_date TEXT,
            status TEXT,
            url TEXT,
            synced_at TEXT
        );
        CREATE VIRTUAL TABLE IF NOT EXISTS itsm_fts USING fts5(doc_key UNINDEXED, title, body);
        """
    )

    # мягкие миграции: добавляем колонки, если их ещё нет
    added = ensure_columns(conn, "analyses", {
        "theses": "TEXT",
        "task_title": "TEXT DEFAULT ''",
        "kind": "TEXT DEFAULT 'task'",
        "category": "TEXT DEFAULT 'work'",
        "sender_role": "TEXT DEFAULT 'unknown'",
        "event_start": "TEXT",
        "event_end": "TEXT",
    })
    ensure_columns(conn, "attachments", {"pii": "INTEGER DEFAULT 0"})
    ensure_columns(conn, "messages", {"hidden": "INTEGER DEFAULT 0",
                                      "thread_key": "TEXT DEFAULT ''"})
    ensure_columns(conn, "tasks", {
        "category": "TEXT DEFAULT 'work'",
        "planned_date": "TEXT",
        "start_time": "TEXT",
        "duration_min": "INTEGER DEFAULT 60",
        "shifted": "INTEGER DEFAULT 0",
        "shift_reason": "TEXT",
        "manual": "INTEGER DEFAULT 0",
        "cal_uid": "TEXT",
        "cal_href": "TEXT",
        "tracker_key": "TEXT",
        "exported_at": "TEXT",
        "source": "TEXT DEFAULT 'mail'",
    })
    conn.execute(
        """CREATE TRIGGER IF NOT EXISTS trg_messages_thread
           AFTER INSERT ON messages
           WHEN NEW.thread_key IS NULL OR NEW.thread_key = ''
           BEGIN
             UPDATE messages SET thread_key =
               CASE WHEN NEW.source = 'mail' THEN 'mail:' || NEW.id
                    ELSE NEW.source || ':' || COALESCE(NEW.subject, '') END
             WHERE id = NEW.id;
           END""")
    conn.execute(
        """UPDATE messages SET thread_key =
             CASE WHEN source = 'mail' THEN 'mail:' || id
                  ELSE source || ':' || COALESCE(subject, '') END
           WHERE thread_key IS NULL OR thread_key = ''""")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_tasks_date ON tasks(planned_date, done)")
    # старые задачи получают дату из дедлайна
    conn.execute(
        """UPDATE tasks SET planned_date = substr(due, 1, 10)
           WHERE planned_date IS NULL AND due IS NOT NULL AND due <> ''""")
    # после появления классификации пересобираем старые анализы
    if "kind" in added:
        conn.execute("UPDATE messages SET analyzed = 0")
    conn.commit()


def ensure_columns(conn: sqlite3.Connection, table: str, columns: dict) -> list:
    existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
    added = []
    for name, ddl in columns.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
            added.append(name)
    return added


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


# --------------------------------------------------------------------------
# mail collection
# --------------------------------------------------------------------------
def collect_mail(cfg: dict, folders: list | None = None,
                 sender: str | None = None, limit: int | None = None,
                 since: str | None = None) -> dict:
    """Читает письма по IMAP и складывает новые в базу. Возвращает статистику.

    Параметры (folders/sender/limit/since) переопределяют настройки — используется
    инструментом fetch_emails.
    """
    if not cfg.get("login") or not cfg.get("password"):
        raise RuntimeError("Не заданы логин и пароль приложения в настройках.")

    expire_dialogs()
    stats = {"fetched": 0, "new": 0, "new_ids": [], "folders": []}
    folders = folders or [f.strip() for f in str(cfg.get("folders") or "INBOX").split(",") if f.strip()]
    sender = (sender or cfg.get("sender") or "").strip()
    limit = int(limit or cfg.get("limit") or 20)
    try:
        since_criteria = mf.imap_since(since) if since else None
    except ValueError as exc:
        raise RuntimeError(str(exc)) from exc
    imap_host = str(cfg.get("imap_host") or "imap.yandex.ru")
    imap_port = int(cfg.get("imap_port") or 993)
    connect_host = str(cfg.get("imap_connect_host") or "").strip() or None
    imap_tls = str(cfg.get("imap_tls") or "ssl")

    def open_imap():
        return mf.imap_connect(imap_host, imap_port, cfg["login"], cfg["password"],
                               connect_host=connect_host, tls=imap_tls)

    imap = open_imap()
    try:
        for folder in folders:
            box = mf.imap_utf7_encode(folder)
            typ, _ = imap.select(box, readonly=True)
            if typ != "OK":
                stats["folders"].append({"folder": folder, "error": "нет доступа"})
                continue
            uids = mf.imap_search(imap, sender, since_criteria)
            uids = uids[-limit:] if limit else uids
            added = 0
            for uid in uids:
                raw = None
                for attempt in (1, 2):
                    try:
                        raw = mf.fetch_raw(imap, uid)
                        break
                    except (imaplib.IMAP4.abort, OSError) as exc:
                        print(f"[imap] обрыв на {uid}: {exc}; переподключаюсь")
                        try:
                            imap = open_imap()
                            imap.select(box, readonly=True)
                        except Exception:
                            traceback.print_exc()
                if raw is None:
                    continue
                time.sleep(0.15)
                letter = mf.parse_letter(raw, uid, folder, 20000)
                ext_id = letter["message_id"] or f"{folder}:{uid}"
                atts = [name for name, _ in letter["attachments"]]
                conn = db()
                cur = conn.execute(
                    """INSERT OR IGNORE INTO messages
                       (source, ext_id, ts, sender, sender_name, subject, body,
                        folder, attachments, analyzed, created_at)
                       VALUES (?,?,?,?,?,?,?,?,?,0,?)""",
                    ("mail", ext_id, letter["date_iso"], letter["from"],
                     letter["from_name"], letter["subject"], letter["body"],
                     folder, ", ".join(atts), now_iso()),
                )
                if cur.rowcount:
                    added += 1
                    stats["new_ids"].append(cur.lastrowid)
                    save_attachments(cur.lastrowid, letter["attachments"])
            conn = db()
            conn.commit()
            stats["fetched"] += len(uids)
            stats["new"] += added
            stats["folders"].append({"folder": folder, "found": len(uids), "new": added})
    finally:
        try:
            imap.logout()
        except Exception:
            pass
    return stats



def _safe_name(filename: str) -> str:
    import re as _re
    name = _re.sub(r"[\\/:*?\"<>|]+", "_", filename or "file").strip() or "file"
    return name[:120]



def _import_bridge_media(conn, msg_id: int, source: str, item: dict, cfg: dict) -> str:
    """Скачивает фото из моста, сохраняет вложение и дописывает OCR в текст."""
    attachments = item.get("attachments") or []
    if not attachments:
        return ""
    base = _bridge_url(cfg, source) if source in ("telegram", "whatsapp") else ""
    if not base:
        return ""
    saved = 0
    for attachment in attachments:
        name = str(attachment.get("filename") or "").strip()
        if not name:
            continue
        try:
            with urllib.request.urlopen(f"{base}/media/{quote(name)}", timeout=30) as response:
                data = response.read()
        except Exception as exc:  # noqa: BLE001
            print(f"[media] {source}: не скачано {name}: {exc}")
            continue
        saved += save_attachments(msg_id, [(name, data)])
    if not saved:
        return ""
    row = conn.execute(
        """SELECT group_concat(text, ' | ') AS text FROM attachments
           WHERE msg_id = ? AND text IS NOT NULL AND text != ''""", (msg_id,)).fetchone()
    ocr = (row["text"] if row else "") or ""
    ocr = ocr.strip()
    if ocr:
        first = str((attachments[0] or {}).get("filename") or "").lower()
        is_image = first.endswith((".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"))
        label = "Фото, распознано" if is_image else "Документ, текст"
        conn.execute(
            "UPDATE messages SET body = body || ? WHERE id = ?",
            (f"\n\n[{label}]: " + ocr[:2000], msg_id))
        conn.commit()
    return ocr


def save_attachments(msg_id: int, attachments: list) -> int:
    """Складывает файлы на диск и извлекает из них текст."""
    if not attachments:
        return 0
    conn = db()
    folder = ATTACH_DIR / str(msg_id)
    folder.mkdir(parents=True, exist_ok=True)
    saved = 0
    for filename, data in attachments[:10]:
        if not data or len(data) > 15 * 1024 * 1024:
            continue
        name = _safe_name(filename)
        target = folder / name
        counter = 1
        while target.exists():
            target = folder / f"{counter}_{name}"
            counter += 1
        target.write_bytes(data)
        result = extract.extract_text(name, data)
        conn.execute(
            """INSERT INTO attachments
               (msg_id, filename, mime, size, path, text, note, chars, pii, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (msg_id, name, "", len(data), str(target.relative_to(DATA)),
             result["text"], result["note"], result["chars"],
             1 if result.get("pii") else 0, now_iso()))
        saved += 1
    conn.commit()
    return saved


def analyze_pending(limit: int = 40) -> int:
    conn = db()
    cfg = load_config()
    # Чаты (WhatsApp/Telegram) обрабатывает DSH-агент: он задаёт уточнения и создаёт заявки.
    # Авто-анализ оставляем для почты; иначе он «съедает» сообщения из чатов и создаёт
    # шаблонные задачи без ответа в чат (инцидент 22.12.2026, Абдулкадыр).
    rows = conn.execute(
        """SELECT * FROM messages
           WHERE analyzed = 0 AND source NOT IN ('whatsapp', 'telegram')
           ORDER BY ts DESC LIMIT ?""", (limit,)
    ).fetchall()
    done = 0
    for row in rows:
        try:
            attachment_rows = conn.execute(
                "SELECT filename, text, note FROM attachments WHERE msg_id = ?",
                (row["id"],)).fetchall()
            attachments = [dict(item) for item in attachment_rows]
            result = analyze_message(
                row["subject"], row["sender"], row["body"],
                chat=(row["source"] == "whatsapp"), source=row["source"],
                attachments=attachments)
        except Exception:
            traceback.print_exc()
            continue
        conn.execute(
            """INSERT OR REPLACE INTO analyses
               (msg_id, summary, priority, deadline, asks, actions, risks, links,
                engine, kind, category, sender_role, event_start, event_end,
                theses, task_title)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (row["id"], result["summary"], result["priority"],
             result.get("deadline"), json.dumps(result.get("asks", []), ensure_ascii=False),
             json.dumps(result.get("actions", []), ensure_ascii=False),
             json.dumps(result.get("risks", []), ensure_ascii=False),
             json.dumps(result.get("links", []), ensure_ascii=False),
             result.get("engine", "heuristic"), result.get("kind", "task"),
             result.get("category", "work"), result.get("sender_role", "unknown"),
             result.get("event_start"), result.get("event_end"),
             json.dumps(result.get("theses", []), ensure_ascii=False),
             result.get("task_title", "")),
        )
        planned_date, start_time = task_slot(result)
        steps = result.get("steps") or []
        title = (result.get("task_title") or "").strip()
        if not title and steps:
            title = steps[0]
        if not title and result.get("kind") in ("task", "event"):
            fallback = (result.get("summary") or "").strip()
            title = fallback[:120] if fallback else ""
        if result.get("kind") in ("task", "event") and title:
            if planned_date is None:
                planned_date = next_free_day(conn, cfg)
            cur = conn.execute(
                """INSERT OR IGNORE INTO tasks
                   (msg_id, text, due, priority, done, created_at,
                    category, planned_date, start_time)
                   VALUES (?,?,?,?,0,?,?,?,?)""",
                (row["id"], title[:300], result.get("deadline"),
                 result.get("priority", "normal"), now_iso(),
                 result.get("category", "work"), planned_date, start_time),
            )
            if cur.rowcount and steps:
                task_id = cur.lastrowid
                for index, step in enumerate(steps):
                    conn.execute(
                        """INSERT INTO task_steps (task_id, text, done, ord, created_at)
                           VALUES (?,?,0,?,?)""",
                        (task_id, str(step)[:300], index, now_iso()))
        conn.execute("UPDATE messages SET analyzed = 1 WHERE id = ?", (row["id"],))
        done += 1
    conn.commit()
    return done



def next_free_day(conn, cfg: dict, start: date | None = None) -> str:
    """Ближайший день, где меньше max_per_day открытых задач."""
    max_per_day = max(1, int(cfg.get("max_per_day") or 4))
    day = start or date.today()
    for _ in range(90):
        iso = day.isoformat()
        count = conn.execute(
            "SELECT COUNT(*) FROM tasks WHERE done = 0 AND planned_date = ?",
            (iso,)).fetchone()[0]
        if count < max_per_day:
            return iso
        day += timedelta(days=1)
    return date.today().isoformat()


def task_slot(result: dict) -> tuple[str | None, str | None]:
    """Куда поставить задачу в календаре: дата и время."""
    event_start = result.get("event_start")
    if event_start:
        try:
            moment = datetime.fromisoformat(event_start)
            return moment.date().isoformat(), moment.strftime("%H:%M")
        except ValueError:
            pass
    deadline = result.get("deadline")
    if deadline:
        return str(deadline)[:10], None
    if result.get("kind") in ("spam", "fyi"):
        return None, None
    return None, None


def refresh(cfg: dict) -> dict:
    with _lock:
        stats = collect_mail(cfg)
        stats["analyzed"] = analyze_pending()
        try:
            if cfg.get("calendar_enabled") or cfg.get("tracker_enabled"):
                stats["export"] = export_pending(cfg)
        except Exception:
            traceback.print_exc()
        if cfg.get("auto_plan", True):
            try:
                stats["auto_plan"] = auto_plan(cfg)
            except Exception:
                traceback.print_exc()
        stats["at"] = now_iso()
        return stats


# --------------------------------------------------------------------------
# digest
# --------------------------------------------------------------------------

def task_with_steps(conn, task_row) -> dict:
    data = _task_dict(task_row) if "_task_dict" in globals() else dict(task_row)
    steps = conn.execute(
        "SELECT id, text, done, ord FROM task_steps WHERE task_id = ? ORDER BY ord, id",
        (data["id"],)).fetchall()
    data["steps"] = [dict(step) for step in steps]
    data["steps_total"] = len(steps)
    data["steps_done"] = sum(1 for step in steps if step["done"])
    return data


def row_to_message(row) -> dict:
    conn = db()
    analysis = conn.execute(
        "SELECT * FROM analyses WHERE msg_id = ?", (row["id"],)).fetchone()
    tasks = conn.execute(
        "SELECT * FROM tasks WHERE msg_id = ? ORDER BY id",
        (row["id"],)).fetchall()
    attachment_rows = conn.execute(
        """SELECT id, filename, mime, size, chars, note, pii, path
           FROM attachments WHERE msg_id = ? ORDER BY id""",
        (row["id"],)).fetchall()
    data = {
        "id": row["id"],
        "source": row["source"],
        "ts": row["ts"],
        "sender": row["sender"],
        "sender_name": row["sender_name"],
        "subject": row["subject"],
        "body": row["body"],
        "folder": row["folder"],
        "thread_key": (row["thread_key"] if "thread_key" in row.keys() else "") or "",
        "attachments": [a for a in (row["attachments"] or "").split(", ") if a],
        "analyzed": bool(row["analyzed"]),
        "analysis": None,
        "tasks": [task_with_steps(conn, t) for t in tasks],
        "attachments": [dict(a) for a in attachment_rows],
    }
    if analysis:
        data["analysis"] = {
            "summary": analysis["summary"],
            "priority": analysis["priority"],
            "deadline": analysis["deadline"],
            "asks": json.loads(analysis["asks"] or "[]"),
            "actions": json.loads(analysis["actions"] or "[]"),
            "risks": json.loads(analysis["risks"] or "[]"),
            "links": json.loads(analysis["links"] or "[]"),
            "engine": analysis["engine"],
            "theses": json.loads(analysis["theses"] or "[]"),
            "task_title": analysis["task_title"] if "task_title" in analysis.keys() else "",
            "kind": analysis["kind"] or "task",
            "category": analysis["category"] or "work",
            "sender_role": analysis["sender_role"] or "unknown",
            "event_start": analysis["event_start"],
            "event_end": analysis["event_end"],
        }
    return data


def digest(limit: int = 50, source: str | None = None) -> dict:
    conn = db()
    query = "SELECT * FROM messages WHERE hidden = 0"
    params: list = []
    if source:
        query += " AND source = ?"
        params.append(source)
    query += " ORDER BY ts DESC LIMIT ?"
    params.append(limit)
    messages = [row_to_message(r) for r in conn.execute(query, params).fetchall()]

    open_tasks = conn.execute(
        """SELECT t.*, m.subject, m.sender, m.source FROM tasks t
           LEFT JOIN messages m ON m.id = t.msg_id
           WHERE t.done = 0
           ORDER BY (t.due IS NULL), t.due, t.id""").fetchall()
    open_tasks = [task_with_steps(conn, t) for t in open_tasks]

    counts = conn.execute(
        """SELECT COUNT(*) AS total,
                  SUM(CASE WHEN analyzed = 0 THEN 1 ELSE 0 END) AS pending
           FROM messages WHERE hidden = 0""").fetchone()

    threads: dict = {}
    for message in messages:
        key = message.get("thread_key") or f"{message['source']}:{message.get('sender') or ''}"
        group = threads.get(key)
        if not group:
            title = str(message.get("subject") or message.get("sender") or key)
            for prefix in ("Telegram: ", "WhatsApp: "):
                if title.startswith(prefix):
                    title = title[len(prefix):]
            group = {
                "key": key,
                "source": message["source"],
                "title": title,
                "count": 0,
                "first_ts": message["ts"],
                "last_ts": message["ts"],
                "messages": [],
                "tasks": [],
                "_task_ids": set(),
            }
            threads[key] = group
        group["count"] += 1
        group["messages"].append(message)
        if (message["ts"] or "") < (group["first_ts"] or ""):
            group["first_ts"] = message["ts"]
        if (message["ts"] or "") > (group["last_ts"] or ""):
            group["last_ts"] = message["ts"]
        for task in message.get("tasks", []):
            if task["id"] not in group["_task_ids"]:
                group["_task_ids"].add(task["id"])
                group["tasks"].append(task)

    thread_list = []
    for group in threads.values():
        group["messages"].sort(key=lambda item: item["ts"] or "")
        group["body"] = "\n\n".join(
            (item.get("body") or "")[:1500] for item in group["messages"])[:4000]
        group["message_ids"] = [item["id"] for item in group["messages"]]
        group.pop("_task_ids", None)
        thread_list.append(group)
    thread_list.sort(key=lambda item: item["last_ts"] or "", reverse=True)

    return {
        "generated_at": now_iso(),
        "counts": {"messages": counts["total"] or 0,
                   "pending": counts["pending"] or 0,
                   "open_tasks": len(open_tasks)},
        "messages": messages,
        "threads": thread_list,
        "tasks": open_tasks,
    }


def task_stats() -> dict:
    conn = db()
    row = conn.execute(
        "SELECT COUNT(*) total, SUM(done) done FROM tasks").fetchone()
    return {"total": row["total"] or 0, "done": row["done"] or 0}


# --------------------------------------------------------------------------
# календарь, задачи, автопланирование
# --------------------------------------------------------------------------
def _task_dict(row) -> dict:
    data = dict(row)
    data["done"] = bool(data.get("done"))
    data["shifted"] = bool(data.get("shifted"))
    return data


def calendar(start: str, end: str) -> dict:
    conn = db()
    rows = conn.execute(
        """SELECT t.*, m.subject, m.sender, m.source FROM tasks t
           LEFT JOIN messages m ON m.id = t.msg_id
           WHERE t.done = 0
             AND (t.planned_date IS NULL OR (t.planned_date >= ? AND t.planned_date <= ?))
           ORDER BY t.planned_date, t.start_time, t.id""",
        (start, end)).fetchall()
    days: dict[str, list] = {}
    undated: list = []
    for row in rows:
        item = task_with_steps(conn, row)
        if not item.get("planned_date"):
            undated.append(item)
        else:
            days.setdefault(item["planned_date"], []).append(item)
    return {
        "start": start,
        "end": end,
        "days": [{"date": day, "tasks": days[day]} for day in sorted(days)],
        "undated": undated,
    }


def add_task(payload: dict) -> dict:
    text = str(payload.get("text") or "").strip()
    if not text:
        raise ValueError("Пустая задача")
    conn = db()
    conn.execute(
        """INSERT INTO tasks (msg_id, text, due, priority, done, created_at,
                              category, planned_date, start_time, duration_min, manual)
           VALUES (NULL, ?, ?, ?, 0, ?, ?, ?, ?, ?, 1)""",
        (text[:300], payload.get("date") or None,
         payload.get("priority") or "normal", now_iso(),
         payload.get("category") or "work", payload.get("date") or None,
         payload.get("time") or None, int(payload.get("duration") or 60)))
    conn.commit()
    return {"ok": True}


def update_task(payload: dict) -> dict:
    task_id = payload.get("id")
    if not task_id:
        raise ValueError("Не указан id задачи")
    fields = []
    values: list = []
    mapping = {
        "text": ("text", str),
        "date": ("planned_date", str),
        "time": ("start_time", str),
        "priority": ("priority", str),
        "category": ("category", str),
        "duration": ("duration_min", int),
        "done": ("done", int),
    }
    for key, (column, cast) in mapping.items():
        if key in payload:
            value = payload[key]
            if value in (None, ""):
                value = None
            else:
                value = cast(value)
            fields.append(f"{column} = ?")
            values.append(value)
    if payload.get("done") and not payload.get("date"):
        fields.append("done_at = ?")
        values.append(now_iso())
    if not fields:
        raise ValueError("Нечего обновлять")
    values.append(int(task_id))
    conn = db()
    conn.execute(f"UPDATE tasks SET {', '.join(fields)} WHERE id = ?", values)
    conn.commit()
    return {"ok": True}


def delete_task(payload: dict) -> dict:
    conn = db()
    conn.execute("DELETE FROM tasks WHERE id = ?", (int(payload.get("id") or 0),))
    conn.commit()
    return {"ok": True}


def auto_plan(cfg: dict | None = None) -> dict:
    """Сдвигает низкоприоритетные задачи, если в день перегруз из-за срочных."""
    cfg = cfg or load_config()
    max_per_day = max(1, int(cfg.get("max_per_day") or 4))
    conn = db()
    today = date.today().isoformat()
    horizon = (date.today() + timedelta(days=60)).isoformat()
    rows = conn.execute(
        """SELECT id, text, planned_date, priority, due, manual FROM tasks
           WHERE done = 0 AND planned_date IS NOT NULL
             AND planned_date >= ? AND planned_date <= ?
           ORDER BY planned_date, id""", (today, horizon)).fetchall()

    by_day: dict[str, list] = {}
    for row in rows:
        by_day.setdefault(row["planned_date"], []).append(dict(row))

    moved: list[dict] = []
    for day in sorted(by_day):
        items = by_day[day]
        if len(items) <= max_per_day:
            continue
        # переносим всё, у чего нет жёсткого срока; срочные — в последнюю очередь
        movable = [item for item in items
                   if item.get("manual") or not item["due"] or item["due"] > day]
        order = {"low": 0, "normal": 1, "medium": 2, "high": 3}
        movable.sort(key=lambda item: (order.get(item["priority"], 3), item["id"]))
        target_day = date.fromisoformat(day) + timedelta(days=1)
        for item in movable[:len(items) - max_per_day]:
            # ищем ближайший день, где есть свободное место, и заполняем его
            while len(by_day.get(target_day.isoformat(), [])) >= max_per_day:
                target_day += timedelta(days=1)
            conn.execute(
                """UPDATE tasks SET planned_date = ?, shifted = 1, shift_reason = ?,
                          due = CASE WHEN manual = 1 THEN ? ELSE due END
                   WHERE id = ?""",
                (target_day.isoformat(),
                 f"Перенесено с {day}: день занят срочными задачами",
                 target_day.isoformat(), item["id"]))
            by_day.setdefault(target_day.isoformat(), []).append(
                dict(item, planned_date=target_day.isoformat()))
            moved.append({"id": item["id"], "text": item["text"],
                          "from": day, "to": target_day.isoformat()})
    conn.commit()
    return {"moved": moved}


# --------------------------------------------------------------------------
# Telegram (Bot API, long polling)
# --------------------------------------------------------------------------
def telegram_poll(cfg: dict | None = None) -> dict:
    cfg = cfg or load_config()
    token = (cfg.get("telegram_token") or os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
    if not token:
        raise RuntimeError("Не задан токен бота Telegram")
    offset = int(cfg.get("telegram_offset") or 0)
    url = (f"https://api.telegram.org/bot{token}/getUpdates"
           f"?timeout=0&limit=50&offset={offset}")
    with urllib.request.urlopen(url, timeout=30) as response:
        data = json.loads(response.read().decode("utf-8"))
    if not data.get("ok"):
        raise RuntimeError(data.get("description") or "Telegram API error")

    conn = db()
    added = 0
    for update in data.get("result", []):
        offset = max(offset, int(update.get("update_id", 0)) + 1)
        message = update.get("message") or update.get("channel_post") or {}
        text = (message.get("text") or message.get("caption") or "").strip()
        if not text:
            continue
        chat = message.get("chat") or {}
        author = message.get("from") or {}
        chat_id = chat.get("id")
        message_id = message.get("message_id")
        if chat_id is None or message_id is None:
            continue
        title = chat.get("title") or chat.get("username") or chat.get("first_name") or "Telegram"
        sender = ("@" + author["username"]) if author.get("username") else (
            " ".join(filter(None, [author.get("first_name"), author.get("last_name")]))
            or "Telegram")
        ts = datetime.fromtimestamp(int(message.get("date") or time.time())).isoformat(timespec="seconds")
        ext_id = f"tg:{chat_id}:{message_id}"
        cur = conn.execute(
            """INSERT OR IGNORE INTO messages
               (source, ext_id, ts, sender, sender_name, subject, body, folder,
                attachments, analyzed, created_at)
               VALUES ('telegram', ?, ?, ?, ?, ?, ?, 'telegram', '', 0, ?)""",
            (ext_id, ts, sender, sender, f"Telegram: {title}", text, now_iso()))
        added += cur.rowcount
    conn.commit()

    cfg["telegram_offset"] = offset
    save_config(cfg)
    analyzed = analyze_pending() if added else 0
    return {"added": added, "analyzed": analyzed, "offset": offset}



def whatsapp_status(cfg: dict | None = None) -> dict:
    cfg = cfg or load_config()
    url = str(cfg.get("whatsapp_url") or "http://whatsapp:3001").rstrip("/")
    try:
        with urllib.request.urlopen(url + "/status", timeout=15) as response:
            return json.loads(response.read().decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        return {"connected": False, "error": str(exc)}


_CHAT_TOPIC_RE = re.compile(
    r"картридж|тонер|краск|чернил|заправ|принтер|мфу|плоттер|"
    r"компьютер|ноутбук|системн\w* блок|системник|моноблок|монитор|клавиатур|"
    r"мыш[ьик]|(?<![а-яёa-z])пк(?![а-яёa-z])|пэвм|(?<![а-яёa-z])печат|бумаг|замятие|застрял",
    re.IGNORECASE)


def _chat_topic_relevant(text: str) -> bool:
    """Тема чата для агента: картридж, тонер, краска, принтер, компьютер (и их ремонт)."""
    return bool(_CHAT_TOPIC_RE.search(text or ""))


def _skip_irrelevant_chat_messages(conn) -> int:
    """Нерелевантные чатовые сообщения помечает analyzed=1 — агент их не видит."""
    rows = conn.execute(
        "SELECT id, body FROM messages WHERE analyzed=0 AND source IN ('whatsapp','telegram')"
    ).fetchall()
    skip = [int(r["id"]) for r in rows if not _chat_topic_relevant(r["body"])]
    if skip:
        conn.executemany("UPDATE messages SET analyzed=1 WHERE id=?", [(i,) for i in skip])
        conn.commit()
    return len(skip)


def whatsapp_fetch(cfg: dict) -> dict:
    """Забирает новые сообщения из моста и складывает в базу."""
    url = str(cfg.get("whatsapp_url") or "http://whatsapp:3001").rstrip("/")
    since = int(cfg.get("whatsapp_last_seq") or 0)
    with urllib.request.urlopen(f"{url}/messages?since={since}", timeout=25) as response:
        payload = json.loads(response.read().decode("utf-8"))

    conn = db()
    added = 0
    max_seq = since
    for item in payload.get("messages", []):
        seq = int(item.get("seq") or 0)
        max_seq = max(max_seq, seq)
        chat = str(item.get("chat") or "WhatsApp")
        sender = str(item.get("sender") or chat)
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        ext_id = f"wa:{item.get('chatId')}:{item.get('id')}"
        cur = conn.execute(
            """INSERT OR IGNORE INTO messages
               (source, ext_id, ts, sender, sender_name, subject, body, folder,
                attachments, analyzed, created_at)
               VALUES ('whatsapp', ?, ?, ?, ?, ?, ?, 'whatsapp', '', 0, ?)""",
            (ext_id, item.get("ts") or now_iso(), sender, sender,
             f"WhatsApp: {chat}", text, now_iso()))
        added += cur.rowcount
        if cur.rowcount:
            _import_bridge_media(conn, cur.lastrowid, "whatsapp", item, cfg)
            body = conn.execute("SELECT body FROM messages WHERE id = ?",
                                (cur.lastrowid,)).fetchone()["body"]
            _match_dialogs(conn, "whatsapp", item.get("chatId"), body, cur.lastrowid)
    conn.commit()

    if max_seq != since:
        cfg["whatsapp_last_seq"] = max_seq
        save_config(cfg)
    analyzed = analyze_pending(limit=20) if added else 0
    skipped = _skip_irrelevant_chat_messages(conn)
    return {"added": added, "analyzed": analyzed, "seq": max_seq, "skipped": skipped}



# --------------------------------------------------------------------------
# выгрузка в Яндекс.Календарь и Яндекс.Трекер
# --------------------------------------------------------------------------
def _calendar_client(cfg: dict):
    login = str(cfg.get("calendar_login") or cfg.get("login") or "").strip()
    password = str(cfg.get("calendar_password") or "").strip()
    if not login or not password:
        raise RuntimeError("не заданы логин и пароль приложения для календаря")
    return yandex_calendar.Client(login, password)


def _tracker_params(cfg: dict):
    token = str(cfg.get("tracker_token") or "").strip()
    org_id = str(cfg.get("tracker_org_id") or "").strip()
    queue = str(cfg.get("tracker_queue") or "").strip()
    if not token or not queue:
        raise RuntimeError("не заданы токен Трекера и очередь")
    return token, org_id, queue, bool(cfg.get("tracker_cloud"))


def _task_description(conn, task) -> str:
    parts = []
    if task["msg_id"]:
        message = conn.execute(
            "SELECT subject, sender, source FROM messages WHERE id = ?",
            (task["msg_id"],)).fetchone()
        if message:
            parts.append(f"Источник: {message['subject'] or 'сообщение'} "
                         f"({message['sender'] or message['source']})")
    steps = conn.execute(
        "SELECT text FROM task_steps WHERE task_id = ? ORDER BY ord, id",
        (task["id"],)).fetchall()
    if steps:
        parts.append("Этапы:")
        parts.extend(f"• {step['text']}" for step in steps)
    parts.append("Создано ассистентом Asist24: https://asist24.ru")
    return "\n".join(parts)


def export_task(conn, cfg: dict, task_row) -> dict:
    """Выгружает одну задачу в календарь и/или трекер. Возвращает отчёт."""
    result = {"id": task_row["id"], "calendar": None, "tracker": None, "errors": []}
    summary = (task_row["text"] or "Задача")[:200]
    description = _task_description(conn, task_row)

    if cfg.get("calendar_enabled") and not task_row["cal_uid"]:
        try:
            client = _calendar_client(cfg)
            href = str(cfg.get("calendar_href") or "").strip()
            if not href:
                calendars = client.calendars()
                if not calendars:
                    raise RuntimeError("в аккаунте нет календарей")
                href = calendars[0]["href"]
                cfg["calendar_href"] = href
            day = task_row["planned_date"] or date.today().isoformat()
            start_time = task_row["start_time"] or cfg.get("day_start") or "09:00"
            moment = datetime.fromisoformat(f"{day}T{start_time}")
            uid = client.create_event(href, summary, description, moment,
                                      int(task_row["duration_min"] or 60))
            conn.execute("UPDATE tasks SET cal_uid = ?, cal_href = ?, exported_at = ? WHERE id = ?",
                         (uid, href, now_iso(), task_row["id"]))
            result["calendar"] = uid
        except Exception as exc:  # noqa: BLE001
            result["errors"].append(f"календарь: {exc}")

    if cfg.get("tracker_enabled") and not task_row["tracker_key"]:
        try:
            token, org_id, queue, cloud = _tracker_params(cfg)
            issue = yandex_tracker.create_issue(
                token, org_id, queue, summary, description,
                deadline=task_row["due"] or task_row["planned_date"],
                priority=task_row["priority"], cloud=cloud)
            conn.execute("UPDATE tasks SET tracker_key = ?, exported_at = ? WHERE id = ?",
                         (issue["key"], now_iso(), task_row["id"]))
            result["tracker"] = issue["key"]
        except Exception as exc:  # noqa: BLE001
            result["errors"].append(f"трекер: {exc}")

    conn.commit()
    return result


def export_pending(cfg: dict, limit: int = 30) -> dict:
    conn = db()
    since = str(cfg.get("export_since") or "").strip()
    query = """SELECT * FROM tasks
               WHERE done = 0 AND planned_date IS NOT NULL
                 AND (cal_uid IS NULL OR tracker_key IS NULL)"""
    params: list = []
    if since:
        query += " AND created_at >= ?"
        params.append(since)
    query += " ORDER BY planned_date, id LIMIT ?"
    params.append(limit)
    rows = conn.execute(query, params).fetchall()
    pushed, errors = 0, []
    for row in rows:
        report = export_task(conn, cfg, row)
        if report["calendar"] or report["tracker"]:
            pushed += 1
        errors.extend(report["errors"])
    if errors:
        cfg["last_export_error"] = "; ".join(errors)[:500]
    else:
        cfg["last_export_error"] = ""
    save_config(cfg)
    return {"pushed": pushed, "checked": len(rows), "errors": errors[:5]}


def export_status() -> dict:
    cfg = load_config()
    status = {"calendar": None, "tracker": None, "calendar_enabled": bool(cfg.get("calendar_enabled")),
              "tracker_enabled": bool(cfg.get("tracker_enabled")),
              "last_error": cfg.get("last_export_error") or ""}
    if cfg.get("calendar_enabled"):
        try:
            calendars = _calendar_client(cfg).calendars()
            status["calendar"] = {"ok": True, "count": len(calendars),
                                  "names": [item["name"] for item in calendars][:5]}
        except Exception as exc:  # noqa: BLE001
            status["calendar"] = {"ok": False, "error": str(exc)}
    if cfg.get("tracker_enabled"):
        try:
            token, org_id, queue, cloud = _tracker_params(cfg)
            me = yandex_tracker.ping(token, org_id, cloud=cloud)
            status["tracker"] = {"ok": True, "user": me.get("display") or me.get("login"),
                                 "queue": queue}
        except Exception as exc:  # noqa: BLE001
            status["tracker"] = {"ok": False, "error": str(exc)}
    return status



# --------------------------------------------------------------------------
# инструменты для DSH-агента
# --------------------------------------------------------------------------
def _export_ref(payload: dict) -> str:
    task_id = payload.get("task_id")
    msg_id = payload.get("msg_id")
    if payload.get("ref"):
        return str(payload["ref"])[:200]
    if task_id:
        return f"task:{task_id}"
    if msg_id:
        return f"msg:{msg_id}"
    raw = "|".join(str(payload.get(key) or "") for key in
                   ("queue", "summary", "deadline", "description",
                    "start", "duration_min"))
    return "hash:" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]



def _attachment_url(att_id: int, ttl: int = 7 * 86400) -> str:
    """Публичная подписанная ссылка на вложение (для Календаря и описаний)."""
    cfg = load_config()
    key = str(cfg.get("token") or "asist24").encode("utf-8")
    exp = int(time.time()) + ttl
    sig = hmac.new(key, f"{att_id}:{exp}".encode("utf-8"), hashlib.sha256).hexdigest()[:24]
    base = str(cfg.get("public_url") or "https://asist24.ru").rstrip("/")
    return f"{base}/api/attachment?id={att_id}&exp={exp}&sig={sig}&mode=raw"


def _payload_attachments(payload: dict) -> list:
    """Вложения письма/сообщения по msg_id или task_id."""
    conn = db()
    msg_id = payload.get("msg_id")
    if not msg_id and payload.get("task_id"):
        row = conn.execute("SELECT msg_id FROM tasks WHERE id = ?",
                           (int(payload["task_id"]),)).fetchone()
        msg_id = row["msg_id"] if row else None
    if not msg_id:
        return []
    return conn.execute(
        """SELECT id, filename, path FROM attachments WHERE msg_id = ? AND path != ''""",
        (int(msg_id),)).fetchall()


def tool_create_tracker_issue(payload: dict) -> dict:
    """Идемпотентно создаёт задачу в Трекере; повтор возвращает существующий ключ."""
    cfg = load_config()
    queue = str(payload.get("queue") or cfg.get("tracker_queue") or "").strip()
    summary = str(payload.get("summary") or "").strip()
    if not summary:
        raise ValueError("summary обязателен")
    if not queue:
        raise ValueError("queue обязателен (или задайте очередь по умолчанию)")
    if not cfg.get("tracker_token"):
        raise ValueError("не задан OAuth-токен Трекера")

    ref = _export_ref(payload)
    conn = db()
    existing = conn.execute(
        "SELECT external_id, url FROM tool_exports WHERE kind = 'tracker' AND ref_key = ?",
        (ref,)).fetchone()
    if existing:
        print(f"[tool] create_tracker_issue ref={ref} -> {existing['external_id']} (повтор)")
        return {"key": existing["external_id"], "url": existing["url"], "duplicate": True}

    token, org_id, _, cloud = _tracker_params(cfg)
    assignee = str(payload.get("assignee") or cfg.get("tracker_assignee") or "").strip()
    if not assignee:
        try:
            assignee = str(yandex_tracker.ping(token, org_id, cloud=cloud).get("login") or "")
            if assignee:
                cfg["tracker_assignee"] = assignee
                save_config(cfg)
        except Exception:  # noqa: BLE001
            assignee = ""
    issue = yandex_tracker.create_issue(
        token, org_id, queue, summary,
        str(payload.get("description") or "")[:10000],
        deadline=payload.get("deadline") or None,
        priority=payload.get("priority") or None, cloud=cloud,
        assignee=assignee or None)

    attached = []
    for row in _payload_attachments(payload):
        file_path = DATA / (row["path"] or "")
        if not row["path"] or not file_path.exists():
            continue
        try:
            yandex_tracker.upload_attachment(
                token, org_id, issue["key"], row["filename"], file_path.read_bytes(),
                cloud=cloud)
            attached.append(row["filename"])
        except Exception as exc:  # noqa: BLE001
            print(f"[tracker] вложение {row['filename']}: {exc}")
    if attached:
        print(f"[tracker] {issue['key']} вложений: {len(attached)}")
    issue["attachments"] = attached
    issue["assignee"] = assignee

    conn.execute(
        """INSERT OR IGNORE INTO tool_exports
           (kind, ref_key, external_id, url, created_at)
           VALUES ('tracker', ?, ?, ?, ?)""",
        (ref, issue["key"], issue.get("url", ""), now_iso()))
    task_id = payload.get("task_id")
    if task_id:
        conn.execute("UPDATE tasks SET tracker_key = ?, exported_at = ? WHERE id = ?",
                     (issue["key"], now_iso(), task_id))
    conn.commit()
    print(f"[tool] create_tracker_issue ref={ref} queue={queue} -> {issue['key']}")
    return issue



def tool_create_calendar_event(payload: dict) -> dict:
    """Идемпотентно создаёт событие в Яндекс.Календаре."""
    cfg = load_config()
    summary = str(payload.get("summary") or "").strip()
    if not summary:
        raise ValueError("summary обязателен")
    start_raw = str(payload.get("start") or "").strip()
    if not start_raw:
        raise ValueError("start обязателен (например 2026-12-28T10:00)")
    try:
        moment = datetime.fromisoformat(start_raw.replace("Z", ""))
    except ValueError as exc:
        raise ValueError(f"неверный формат start: {start_raw}") from exc
    duration = max(5, min(480, int(payload.get("duration_min") or 60)))

    ref = _export_ref(payload)
    conn = db()
    existing = conn.execute(
        "SELECT external_id, url FROM tool_exports WHERE kind = 'calendar' AND ref_key = ?",
        (ref,)).fetchone()
    if existing:
        print(f"[tool] create_calendar_event ref={ref} -> {existing['external_id']} (повтор)")
        return {"uid": existing["external_id"], "href": existing["url"], "duplicate": True}

    login = str(cfg.get("calendar_login") or cfg.get("login") or "").strip()
    password = str(cfg.get("calendar_password") or "").strip()
    if not login or not password:
        raise ValueError("не заданы логин и пароль приложения «Календарь»")

    client = yandex_calendar.Client(login, password)
    href = str(payload.get("calendar_href") or cfg.get("calendar_href") or "").strip()
    if not href:
        calendars = client.calendars()
        if not calendars:
            raise ValueError("в аккаунте нет доступных календарей")
        href = calendars[0]["href"]
        cfg["calendar_href"] = href

    files = []
    for row in _payload_attachments(payload):
        files.append({"name": row["filename"], "url": _attachment_url(int(row["id"]))})
    uid = client.create_event(href, summary, str(payload.get("description") or ""),
                              moment, duration, attachments=files)
    event_href = href
    conn.execute(
        """INSERT OR IGNORE INTO tool_exports
           (kind, ref_key, external_id, url, created_at)
           VALUES ('calendar', ?, ?, ?, ?)""",
        (ref, uid, event_href, now_iso()))
    task_id = payload.get("task_id")
    if task_id:
        conn.execute("UPDATE tasks SET cal_uid = ?, cal_href = ?, exported_at = ? WHERE id = ?",
                     (uid, event_href, now_iso(), task_id))
    conn.commit()
    save_config(cfg)
    print(f"[tool] create_calendar_event ref={ref} start={start_raw} -> {uid}")
    return {"uid": uid, "href": event_href, "duplicate": False}



def tool_fetch_emails(payload: dict) -> dict:
    """Читает почту и возвращает новые письма; анализ не запускает."""
    cfg = load_config()
    folders_raw = payload.get("folders")
    if isinstance(folders_raw, str):
        folders = [item.strip() for item in folders_raw.split(",") if item.strip()]
    elif isinstance(folders_raw, list):
        folders = [str(item).strip() for item in folders_raw if str(item).strip()]
    else:
        folders = None

    try:
        limit = int(payload.get("limit") or 10)
    except (TypeError, ValueError):
        limit = 10
    limit = max(1, min(100, limit))

    stats = collect_mail(cfg, folders=folders,
                         sender=payload.get("sender") or None,
                         limit=limit,
                         since=payload.get("since") or None)

    conn = db()
    letters = []
    for msg_id in stats.get("new_ids", []):
        row = conn.execute(
            """SELECT id, subject, sender, sender_name, ts, folder FROM messages
               WHERE id = ?""", (msg_id,)).fetchone()
        if not row:
            continue
        attachments = [item["filename"] for item in conn.execute(
            "SELECT filename FROM attachments WHERE msg_id = ? ORDER BY id", (msg_id,))]
        letters.append({
            "id": row["id"],
            "subject": row["subject"],
            "sender": row["sender"],
            "sender_name": row["sender_name"],
            "date": row["ts"],
            "folder": row["folder"],
            "attachments": attachments,
        })
    print(f"[tool] fetch_emails sender={payload.get('sender') or cfg.get('sender')} "
          f"folders={folders or cfg.get('folders')} new={len(letters)}")
    return {
        "fetched": stats.get("fetched", 0),
        "new": len(letters),
        "letters": letters,
        "note": "Анализ не выполнялся: письма только сохранены, задачи не создавались.",
    }



def telegram_bridge_status() -> dict:
    cfg = load_config()
    url = str(cfg.get("telegram_bridge_url") or "http://telegram:3002").rstrip("/")
    try:
        with urllib.request.urlopen(url + "/status", timeout=15) as response:
            return json.loads(response.read().decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        return {"authorized": False, "error": str(exc)}


def telegram_bridge_fetch(cfg: dict) -> dict:
    """Забирает новые сообщения из MTProto-моста и сохраняет их."""
    url = str(cfg.get("telegram_bridge_url") or "http://telegram:3002").rstrip("/")
    since = int(cfg.get("telegram_last_seq") or 0)
    with urllib.request.urlopen(f"{url}/messages?since={since}", timeout=30) as response:
        payload = json.loads(response.read().decode("utf-8"))

    conn = db()
    added = 0
    max_seq = since
    for item in payload.get("messages", []):
        seq = int(item.get("seq") or 0)
        max_seq = max(max_seq, seq)
        if item.get("is_group"):
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        ext_id = f"tg:{item.get('chat_id')}:{item.get('id')}"
        chat = str(item.get("chat") or "Telegram")
        sender = str(item.get("sender") or chat)
        cur = conn.execute(
            """INSERT OR IGNORE INTO messages
               (source, ext_id, ts, sender, sender_name, subject, body, folder,
                attachments, analyzed, created_at)
               VALUES ('telegram', ?, ?, ?, ?, ?, ?, 'telegram', '', 0, ?)""",
            (ext_id, item.get("ts") or now_iso(), sender, sender,
             f"Telegram: {chat}", text, now_iso()))
        added += cur.rowcount
        if cur.rowcount:
            _import_bridge_media(conn, cur.lastrowid, "telegram", item, cfg)
            body = conn.execute("SELECT body FROM messages WHERE id = ?",
                                (cur.lastrowid,)).fetchone()["body"]
            _match_dialogs(conn, "telegram", item.get("chat_id"), body, cur.lastrowid)
    conn.commit()

    if max_seq != since:
        cfg["telegram_last_seq"] = max_seq
        save_config(cfg)
    analyzed = analyze_pending(limit=20) if added else 0
    skipped = _skip_irrelevant_chat_messages(conn)
    print(f"[tg] bridge new={added} analyzed={analyzed} skipped={skipped}")
    return {"added": added, "analyzed": analyzed, "seq": max_seq, "skipped": skipped}



def tool_fetch_telegram_messages(payload: dict) -> dict:
    """Забирает новые сообщения из Telegram-моста; анализ не запускает."""
    cfg = load_config()
    url = str(cfg.get("telegram_bridge_url") or "http://telegram:3002").rstrip("/")
    since_raw = payload.get("since")
    since = int(cfg.get("telegram_last_seq") or 0) if since_raw in (None, "") else int(since_raw)

    with urllib.request.urlopen(f"{url}/messages?since={since}", timeout=30) as response:
        data = json.loads(response.read().decode("utf-8"))

    conn = db()
    letters = []
    max_seq = since
    for item in data.get("messages", []):
        seq = int(item.get("seq") or 0)
        max_seq = max(max_seq, seq)
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        ext_id = f"tg:{item.get('chat_id')}:{item.get('id')}"
        chat = str(item.get("chat") or "Telegram")
        sender = str(item.get("sender") or chat)
        cur = conn.execute(
            """INSERT OR IGNORE INTO messages
               (source, ext_id, ts, sender, sender_name, subject, body, folder,
                attachments, analyzed, created_at)
               VALUES ('telegram', ?, ?, ?, ?, ?, ?, 'telegram', '', 0, ?)""",
            (ext_id, item.get("ts") or now_iso(), sender, sender,
             f"Telegram: {chat}", text, now_iso()))
        if cur.rowcount:
            _import_bridge_media(conn, cur.lastrowid, "telegram", item, cfg)
            body = conn.execute("SELECT body FROM messages WHERE id = ?",
                                (cur.lastrowid,)).fetchone()["body"]
            _match_dialogs(conn, "telegram", item.get("chat_id"), body, cur.lastrowid)
            letters.append({
                "id": cur.lastrowid,
                "chat": chat,
                "chat_id": item.get("chat_id"),
                "sender": sender,
                "text": text[:1000],
                "date": item.get("ts"),
            })
    conn.commit()

    if max_seq != int(cfg.get("telegram_last_seq") or 0):
        cfg["telegram_last_seq"] = max_seq
        save_config(cfg)
    skipped = _skip_irrelevant_chat_messages(conn)
    print(f"[tool] fetch_telegram_messages since={since} new={len(letters)} skipped={skipped}")
    return {
        "new": len(letters),
        "messages": letters,
        "note": "Анализ не выполнялся: сообщения только сохранены.",
    }


def tool_send_telegram_message(payload: dict) -> dict:
    """Отправляет сообщение в Telegram через мост."""
    cfg = load_config()
    url = str(cfg.get("telegram_bridge_url") or "http://telegram:3002").rstrip("/")
    chat_id = payload.get("chat_id")
    text = str(payload.get("text") or "").strip()
    if chat_id in (None, ""):
        raise ValueError("chat_id обязателен")
    if not text:
        raise ValueError("text обязателен")

    body = json.dumps({"chat_id": int(chat_id), "text": text}).encode("utf-8")
    request = urllib.request.Request(
        url + "/send", data=body, method="POST",
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=40) as response:
        result = json.loads(response.read().decode("utf-8"))
    if not result.get("ok"):
        raise RuntimeError(result.get("error") or "Telegram не принял сообщение")
    print(f"[tool] send_telegram_message chat={chat_id} id={result.get('id')}")
    return {"ok": True, "message_id": result.get("id"), "chat_id": chat_id}



def _whatsapp_url(cfg: dict) -> str:
    return str(cfg.get("whatsapp_bridge_url") or "http://whatsapp:3001").rstrip("/")


def tool_fetch_whatsapp_messages(payload: dict) -> dict:
    """Забирает новые сообщения из WhatsApp-моста; анализ не запускает."""
    cfg = load_config()
    url = _whatsapp_url(cfg)
    since_raw = payload.get("since")
    since = int(cfg.get("whatsapp_last_seq") or 0) if since_raw in (None, "") else int(since_raw)

    with urllib.request.urlopen(f"{url}/messages?since={since}", timeout=30) as response:
        data = json.loads(response.read().decode("utf-8"))

    conn = db()
    letters = []
    max_seq = since
    for item in data.get("messages", []):
        seq = int(item.get("seq") or 0)
        max_seq = max(max_seq, seq)
        if item.get("isGroup"):
            continue
        if item.get("isGroup"):
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        ext_id = f"wa:{item.get('chatId')}:{item.get('id')}"
        chat = str(item.get("chat") or "WhatsApp")
        sender = str(item.get("sender") or chat)
        cur = conn.execute(
            """INSERT OR IGNORE INTO messages
               (source, ext_id, ts, sender, sender_name, subject, body, folder,
                attachments, analyzed, created_at)
               VALUES ('whatsapp', ?, ?, ?, ?, ?, ?, 'whatsapp', '', 0, ?)""",
            (ext_id, item.get("ts") or now_iso(), sender, sender,
             f"WhatsApp: {chat}", text, now_iso()))
        if cur.rowcount:
            _import_bridge_media(conn, cur.lastrowid, "whatsapp", item, cfg)
            body = conn.execute("SELECT body FROM messages WHERE id = ?",
                                (cur.lastrowid,)).fetchone()["body"]
            _match_dialogs(conn, "whatsapp", item.get("chatId"), body, cur.lastrowid)
            letters.append({
                "id": cur.lastrowid,
                "chat": chat,
                "chat_id": item.get("chatId"),
                "sender": sender,
                "text": text[:1000],
                "date": item.get("ts"),
            })
    conn.commit()

    if max_seq != int(cfg.get("whatsapp_last_seq") or 0):
        cfg["whatsapp_last_seq"] = max_seq
        save_config(cfg)
    skipped = _skip_irrelevant_chat_messages(conn)
    print(f"[tool] fetch_whatsapp_messages since={since} new={len(letters)} skipped={skipped}")
    return {
        "new": len(letters),
        "messages": letters,
        "note": "Анализ не выполнялся: сообщения только сохранены.",
    }


def tool_send_whatsapp_message(payload: dict) -> dict:
    """Отправляет сообщение в WhatsApp через мост."""
    cfg = load_config()
    url = _whatsapp_url(cfg)
    chat_id = str(payload.get("chat_id") or "").strip()
    text = str(payload.get("text") or "").strip()
    if not chat_id:
        raise ValueError("chat_id обязателен (jid вида 79991234567@s.whatsapp.net)")
    if not text:
        raise ValueError("text обязателен")

    body = json.dumps({"chat_id": chat_id, "text": text}).encode("utf-8")
    request = urllib.request.Request(
        url + "/send", data=body, method="POST",
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=40) as response:
        result = json.loads(response.read().decode("utf-8"))
    if not result.get("ok"):
        raise RuntimeError(result.get("error") or "WhatsApp не принял сообщение")
    print(f"[tool] send_whatsapp_message chat={chat_id} id={result.get('id')}")
    return {"ok": True, "message_id": result.get("id"), "chat_id": chat_id}



def _bridge_url(cfg: dict, messenger: str) -> str:
    if messenger == "telegram":
        return str(cfg.get("telegram_bridge_url") or "http://telegram:3002").rstrip("/")
    if messenger == "whatsapp":
        return str(cfg.get("whatsapp_bridge_url") or "http://whatsapp:3001").rstrip("/")
    raise ValueError("messenger должен быть telegram или whatsapp")


_OUTGOING_EMOJI_RE = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D\u2B50]")
_OUTGOING_TAIL_RES = (
    re.compile(r"(?is)\s*(?:[,.;:!?—–-]+\s*)?(?:если\s+(?:что|будут\s+вопросы)\s*[—–-]?\s*)?"
               r"обращайтесь(?:\s+пожалуйста)?[.!?…]*\s*$"),
    re.compile(r"(?is)\s*(?:[,.;:!?—–-]+\s*)?(?:всегда\s+|был\s+)?рад\s+(?:был\s+)?помочь[.!?…]*\s*$"),
    re.compile(r"(?is)\s*(?:[,.;:!?—–-]+\s*)?чем\s+(?:я\s+)?могу\s+(?:вам\s+)?(?:ещё\s+|еще\s+)?"
               r"помочь(?:\s+ещё|\s+еще)?[?!.…]*\s*$"),
    re.compile(r"(?is)\s*(?:[,.;:!?—–-]+\s*)?(?:что(?:(?:\s*[-—]\s*)?(?:нибудь|то)\s+)?ещё)\s*[?!.…]*\s*$"),
)


def _clean_outgoing_text(text: str) -> str:
    """Убирает эмодзи и дежурные/любезные хвосты из исходящих сообщений агента."""
    t = _OUTGOING_EMOJI_RE.sub("", text or "")
    prev = None
    while prev != t:
        prev = t
        for rx in _OUTGOING_TAIL_RES:
            t = rx.sub("", t)
    t = re.sub(r"[ \t]+\n", "\n", t)
    t = re.sub(r"\n{3,}", "\n\n", t).strip()
    return t or (text or "").strip()


def _send_to_bridge(cfg: dict, messenger: str, chat_id, text: str) -> dict:
    text = _clean_outgoing_text(str(text or ""))
    url = _bridge_url(cfg, messenger)
    if messenger == "telegram":
        body = {"chat_id": int(chat_id), "text": text}
    else:
        body = {"chat_id": str(chat_id), "text": text}
    data = json.dumps(body).encode("utf-8")
    request = urllib.request.Request(url + "/send", data=data, method="POST",
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=40) as response:
        result = json.loads(response.read().decode("utf-8"))
    if not result.get("ok"):
        raise RuntimeError(result.get("error") or f"{messenger}: сообщение не отправлено")
    return result


def _match_dialogs(conn, messenger: str, chat_id, text: str, msg_id: int | None) -> int:
    """Закрывает открытые диалоги этого чата ответом."""
    filler = {"здравствуйте", "привет", "добрый день", "доброе утро", "добрый вечер",
              "спасибо", "ок", "окей", "хорошо", "понял", "поняла", "сейчас",
              "да", "нет", "ага", "угу", "+"}
    words = "".join(ch for ch in (text or "").lower() if ch.isalnum() or ch.isspace())
    stripped = " ".join(words.split())
    greeting_words = {"здравствуйте", "здравствуй", "привет", "добрый", "доброе", "доброго",
                      "день", "вечер", "утро", "спасибо", "времени", "суток"}
    tokens = stripped.split()
    is_greeting = (not stripped) or stripped in filler
    if not is_greeting and tokens and any(t in greeting_words for t in tokens):
        other = [t for t in tokens if t not in greeting_words]
        if len(other) <= 1:
            # «Рашид здравствуйте», «Добрый день, Амина» — имя + приветствие, не ответ
            is_greeting = True
    if not is_greeting and len(stripped) < 25 and any(
            stripped.startswith(word) for word in ("здравствуй", "привет", "добрый", "спасибо")):
        is_greeting = True
    if is_greeting:
        print(f"[dialog] сообщение «{(text or '')[:40]}» — приветствие, не ответ")
        return 0
    row = conn.execute(
        """SELECT id FROM dialogs
           WHERE messenger = ? AND chat_id = ? AND status = 'pending'
           ORDER BY id DESC LIMIT 1""",
        (messenger, str(chat_id))).fetchone()
    if not row:
        return 0
    conn.execute(
        """UPDATE dialogs SET answer = ?, answer_msg_id = ?, status = 'answered',
           answered_at = ? WHERE id = ?""",
        (text[:2000], msg_id, now_iso(), row["id"]))
    print(f"[dialog] ответ получен для #{row['id']} ({messenger})")
    return 1


def _mark_chat_pending_analyzed(conn, messenger: str, chat_id, original_msg_id=None) -> int:
    """Помечает неразобранные сообщения чата как обработанные (после уточняющего вопроса)."""
    subjects = set()
    if original_msg_id:
        try:
            row = conn.execute("SELECT subject FROM messages WHERE id=?", (int(original_msg_id),)).fetchone()
            if row and row["subject"]:
                subjects.add(row["subject"])
        except Exception:  # noqa: BLE001
            pass
    if not subjects:
        subjects.add(_chat_subject(messenger, str(chat_id)))
    total = 0
    for subj in subjects:
        cur = conn.execute(
            "UPDATE messages SET analyzed=1 WHERE analyzed=0 AND source=? AND subject=?",
            (messenger, subj))
        total += cur.rowcount
    conn.commit()
    return total


def tool_send_clarification(payload: dict) -> dict:
    """Отправляет уточняющий вопрос и открывает диалог."""
    cfg = load_config()
    messenger = str(payload.get("messenger") or "").strip().lower()
    chat_id = payload.get("chat_id")
    question = str(payload.get("question") or "").strip()
    original_msg_id = payload.get("original_message_id")
    if messenger not in ("telegram", "whatsapp"):
        raise ValueError("messenger должен быть telegram или whatsapp")
    if chat_id in (None, ""):
        raise ValueError("chat_id обязателен")
    if not question:
        raise ValueError("question обязателен")

    conn = db()
    duplicate = conn.execute(
        """SELECT id FROM dialogs
           WHERE messenger = ? AND chat_id = ? AND status = 'pending'
             AND created_at >= datetime('now', '-1 day')
           ORDER BY id DESC LIMIT 1""",
        (messenger, str(chat_id))).fetchone()
    if duplicate:
        print(f"[tool] send_clarification: уже открыт вопрос #{duplicate['id']} для {chat_id}")
        _mark_chat_pending_analyzed(conn, messenger, chat_id, original_msg_id)
        return {"dialog_id": duplicate["id"], "status": "pending", "duplicate": True,
                "messenger": messenger}

    result = _send_to_bridge(cfg, messenger, chat_id, question)

    # Ответ на прошлый вопрос не дал нужных данных — агент переспрашивает.
    # Закрываем прежний answered-диалог этого чата, иначе get_dialogs будет
    # возвращать его снова на каждом запуске (бесконечный цикл).
    conn.execute(
        """UPDATE dialogs SET status = 'expired'
           WHERE messenger = ? AND chat_id = ? AND status = 'answered'""",
        (messenger, str(chat_id)))

    cur = conn.execute(
        """INSERT INTO dialogs (original_msg_id, messenger, chat_id, question,
                                status, created_at)
           VALUES (?, ?, ?, ?, 'pending', ?)""",
        (original_msg_id, messenger, str(chat_id), question, now_iso()))
    conn.commit()
    dialog_id = cur.lastrowid
    # Вопрос отправлен — сообщения чата, по которым он задан, считаем обработанными:
    # иначе precheck будет видеть pending и запускать агента по кругу.
    _mark_chat_pending_analyzed(conn, messenger, chat_id, original_msg_id)
    print(f"[tool] send_clarification #{dialog_id} {messenger} chat={chat_id}")
    return {"dialog_id": dialog_id, "status": "pending",
            "message_id": result.get("id"), "messenger": messenger}


def expire_dialogs(days: int = 7) -> int:
    """Помечает старые открытые вопросы как expired."""
    conn = db()
    cur = conn.execute(
        """UPDATE dialogs SET status = 'expired'
           WHERE status = 'pending' AND created_at < datetime('now', ?)""",
        (f'-{int(days)} days',))
    conn.commit()
    return cur.rowcount


def dialogs_list(limit: int = 50, status: str | None = None) -> dict:
    conn = db()
    if status:
        rows = conn.execute(
            """SELECT * FROM dialogs WHERE status = ? ORDER BY id DESC LIMIT ?""",
            (status, limit)).fetchall()
    else:
        rows = conn.execute(
            """SELECT * FROM dialogs ORDER BY id DESC LIMIT ?""", (limit,)).fetchall()
    items = [{
        "id": row["id"],
        "messenger": row["messenger"],
        "chat_id": row["chat_id"],
        "question": row["question"],
        "answer": row["answer"],
        "status": row["status"],
        "created_at": row["created_at"],
        "answered_at": row["answered_at"],
    } for row in rows]
    pending = [item for item in items if item["status"] == "pending"]
    return {"dialogs": items, "pending": len(pending)}



def tool_analyze_heuristic(payload: dict) -> dict:
    """Резервный анализ без LLM — та же эвристика, что в analyze.py."""
    text_value = str(payload.get("text") or "").strip()
    if not text_value:
        raise ValueError("text обязателен")
    subject = str(payload.get("subject") or "").strip()
    sender = str(payload.get("sender") or "").strip()
    chat = bool(payload.get("chat"))
    result = analyze.heuristic(text_value, subject=subject, sender=sender, chat=chat,
                               attachment_text=str(payload.get("attachment_text") or ""))
    result["engine"] = "heuristic"
    print(f"[tool] analyze_heuristic kind={result.get('kind')} "
          f"priority={result.get('priority')}")
    return result





def _short_attachment_link(att_id: int, ttl: int = 7 * 86400) -> str:
    """Короткая подписанная ссылка вида /a/<code> для описания заявки."""
    import base64
    cfg = load_config()
    key = str(cfg.get("token") or "asist24").encode("utf-8")
    exp = int(time.time()) + ttl
    sig = hmac.new(key, f"{att_id}:{exp}".encode("utf-8"), hashlib.sha256).hexdigest()[:12]
    raw = f"{att_id}:{exp}:{sig}".encode("utf-8")
    code = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    base = str(cfg.get("public_url") or "https://asist24.ru").rstrip("/")
    return f"{base}/a/{code}"


def _decode_short_link(code: str) -> int | None:
    import base64
    try:
        padding = "=" * (-len(code) % 4)
        raw = base64.urlsafe_b64decode(code + padding).decode("utf-8")
        att_id, exp, sig = raw.split(":")
        att_id, exp = int(att_id), int(exp)
    except Exception:  # noqa: BLE001
        return None
    if exp < int(time.time()):
        return None
    cfg = load_config()
    key = str(cfg.get("token") or "asist24").encode("utf-8")
    expected = hmac.new(key, f"{att_id}:{exp}".encode("utf-8"), hashlib.sha256).hexdigest()[:12]
    if not hmac.compare_digest(expected, sig):
        return None
    return att_id


_EQUIPMENT_CATEGORY_HINTS = (
    ("монитор", 2), ("ноутбук", 7), ("нетбук", 7), ("моноблок", 10),
    ("системный блок", 1), ("системник", 1), ("принтер", 0), ("мфу", 0),
    ("сканер", 0), ("плоттер", 0), ("ибп", 13), ("кассов", 11),
    ("эквайринг", 12), ("телефон", 9), ("сетев", 3), ("комплектующ", 5),
    ("зип", 5), ("хоз", 8),
)


def _equipment_category_from_value(value):
    """equipment_category из payload: число 0..13 или название категории."""
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        n = int(value)
        return n if 0 <= n <= 13 else None
    sval = str(value).strip().lower()
    if sval.lstrip("-").isdigit():
        n = int(sval)
        return n if 0 <= n <= 13 else None
    for word, cat in _EQUIPMENT_CATEGORY_HINTS:
        if word in sval:
            return cat
    return None


def _equipment_category_from_text(text):
    t = str(text or "").lower()
    for word, cat in _EQUIPMENT_CATEGORY_HINTS:
        if word in t:
            return cat
    return None


def tool_create_dispatch_ticket(payload: dict) -> dict:
    """Создаёт заявку в диспетчере: картридж — строго из реестра, ремонт — из техники."""
    cfg = load_config()
    ok, reason = dispatcher.enabled(cfg)
    if not ok:
        raise ValueError(reason)

    ticket_type = str(payload.get("type") or "repair").strip().lower()
    if ticket_type not in ("cartridge", "repair", "other"):
        ticket_type = "repair"

    ref = _export_ref(payload)
    conn = db()
    existing = conn.execute(
        "SELECT external_id, url FROM tool_exports WHERE kind = 'dispatcher' AND ref_key = ?",
        (ref,)).fetchone()
    if existing:
        print(f"[tool] create_dispatch_ticket ref={ref} -> {existing['external_id']} (повтор)")
        purchase_row = conn.execute(
            "SELECT external_id, url FROM tool_exports WHERE kind = 'procurement' AND ref_key = ?",
            (ref,)).fetchone()
        return {"ticket_id": existing["external_id"], "url": existing["url"],
                "duplicate": True,
                "purchase": ({"number": purchase_row["external_id"], "url": purchase_row["url"]}
                             if purchase_row else None)}

    room = str(payload.get("location") or payload.get("room") or "").strip()
    model = str(payload.get("model") or payload.get("cartridge_model") or "").strip()
    printer = str(payload.get("printer") or "").strip()
    department = str(payload.get("department") or cfg.get("dispatcher_department") or "").strip()
    priority = str(payload.get("priority") or "normal")

    description = str(payload.get("description") or "").strip()
    conversation = str(payload.get("conversation") or "").strip()
    if conversation:
        description = (description + "\n\nПереписка:\n" + conversation).strip()

    files = []
    for row in _payload_attachments(payload):
        files.append(f"{row['filename']}: {_short_attachment_link(int(row['id']))}")
    if files:
        description = (description + "\n\nФайлы:\n" + "\n".join(files)).strip()

    try:
        if ticket_type == "cartridge":
            _pid_raw = payload.get("printer_id") or payload.get("equipment_id")
            try:
                _pid = int(_pid_raw) if _pid_raw not in (None, "") else None
            except (TypeError, ValueError):
                _pid = None
            result = dispatcher.create_cartridge_request(
                cfg, room=room or "—", model=model, description=description,
                priority=priority, department=department, printer=printer, printer_id=_pid)
        else:
            _rt = payload.get("request_type")
            if isinstance(_rt, str):
                _rt = {"установка": 3, "installation": 3, "ремонт": 0, "repair": 0,
                       "замена": 1, "replacement": 1, "обслуживание": 2,
                       "maintenance": 2}.get(_rt.strip().lower(), _rt)
            try:
                request_type = int(_rt or 0)
            except (TypeError, ValueError):
                request_type = 0
            _cat_raw = payload.get("equipment_category")
            if _cat_raw is None:
                _cat_raw = payload.get("category")
            equipment_category = _equipment_category_from_value(_cat_raw)
            if equipment_category is None:
                equipment_category = _equipment_category_from_text(
                    " ".join(str(x or "") for x in (model, payload.get("title"), description)))
            if equipment_category is None:
                equipment_category = 6  # Прочее — не принтер по умолчанию (и ремонт, и установка)
            _eq_raw = payload.get("equipment_id")
            try:
                _eq_id = int(_eq_raw) if _eq_raw not in (None, "") else None
            except (TypeError, ValueError):
                _eq_id = None
            if request_type == 3:
                _eq_id = None  # установка: новую технику ещё нет в реестре, equipmentId не передаём
            if _eq_id:
                # Если устройство выбрано из реестра — категория берётся из его карточки (надёжнее текста).
                try:
                    for _e in dispatcher.equipment_list(cfg):
                        if int(_e.get("id") or 0) == _eq_id:
                            if _e.get("category") is not None:
                                equipment_category = int(_e["category"])
                            break
                except Exception as _exc:  # noqa: BLE001
                    print(f"[tool] категория по equipment_id: {_exc}")
            result = dispatcher.create_repair_request(
                cfg, room=room or "—", description=description,
                equipment_title=model or payload.get("title") or "",
                priority=priority, department=department,
                request_type=request_type, category=equipment_category, equipment_id=_eq_id,
                inventory_number=str(payload.get("inventory_number") or payload.get("inventoryNumber") or "").strip() or None,
                serial_number=str(payload.get("serial_number") or payload.get("serialNumber") or "").strip() or None)
    except dispatcher.DispatcherError as exc:
        cfg["dispatcher_last_error"] = str(exc)[:300]
        save_config(cfg)
        message = str(exc)
        if ticket_type == "cartridge" and "нет ни одного принтера" in message:
            # Эскалация владельцу + авто-повтор, когда принтер появится в реестре ITSM.
            chat_id, messenger = _chat_from_ticket_payload(payload, conn)
            try:
                _record_escalation("no_printer_in_department", message, payload, chat_id, messenger)
            except Exception as esc_exc:  # noqa: BLE001
                print(f"[escalation] ошибка записи: {esc_exc}")
        raise ValueError(message) from exc

    conn.execute(
        """INSERT OR IGNORE INTO tool_exports (kind, ref_key, external_id, url, created_at)
           VALUES ('dispatcher', ?, ?, ?, ?)""",
        (ref, result.get("number") or result.get("id") or "", "", now_iso()))
    conn.commit()
    cfg["dispatcher_last_error"] = ""
    save_config(cfg)
    print(f"[tool] create_dispatch_ticket ref={ref} type={ticket_type} "
          f"-> {result.get('number') or result.get('id')}")

    _chat_t, _mess_t = _chat_from_ticket_payload(payload, conn)
    try:
        _track_insert("cartridge" if ticket_type == "cartridge" else "repair",
                      str(result.get("number") or result.get("id") or ""),
                      _chat_t, _mess_t, payload.get("task_id"))
    except Exception as exc:  # noqa: BLE001
        print(f"[tracking] не удалось записать: {exc}")

    # Картридж: проверить остаток и, если на складе нет, заказать закупку (по умолчанию 3 шт.).
    stock = None
    purchase = None
    purchase_error = ""
    if ticket_type == "cartridge":
        model_id = int(result.get("cartridge_model_id") or 0)
        stock_item = dispatcher.stock_for(cfg, model_id) if model_id else None
        if stock_item is not None:
            stock = int(stock_item.get("inStock") or 0)
        qty = int(cfg.get("procurement_quantity") or 3)
        if stock is not None and stock < 1:
            justification = (
                f"Нет на складе: {result.get('cartridge_name') or model} — заявка "
                f"{result.get('number') or result.get('id')}, каб. {room or '—'}. "
                f"Автозаказ Asist24, {qty} шт.")
            try:
                created = dispatcher.create_procurement_request(
                    cfg, department_id=int(result.get("department_id") or 0),
                    cartridge_model_id=model_id, quantity=qty,
                    justification=justification,
                    source_cartridge_request_id=result.get("id"))
                conn.execute(
                    """INSERT OR IGNORE INTO tool_exports (kind, ref_key, external_id, url, created_at)
                       VALUES ('procurement', ?, ?, ?, ?)""",
                    (ref, created.get("number") or created.get("id") or "",
                     created.get("url") or "", now_iso()))
                conn.commit()
                purchase = {"number": created.get("number") or created.get("id"),
                            "quantity": qty, "url": created.get("url") or ""}
                print(f"[tool] create_procurement ref={ref} -> {purchase['number']} x{qty}")
                try:
                    _track_insert("procurement", str(purchase["number"] or ""),
                                  _chat_t, _mess_t, payload.get("task_id"))
                except Exception as exc2:  # noqa: BLE001
                    print(f"[tracking] закупка: {exc2}")
            except dispatcher.DispatcherError as exc:
                purchase_error = str(exc)[:300]
                print(f"[tool] закупка не создана: {exc}")

    out = {"ticket_id": result.get("number") or result.get("id"),
           "url": result.get("url") or "", "duplicate": False,
           "stock": stock, "purchase": purchase}
    if purchase_error:
        out["purchase_error"] = purchase_error
    return out


def tool_create_task(payload: dict) -> dict:
    """Создаёт задачу в базе Asist24 (её видит PWA и Android)."""
    text_value = str(payload.get("text") or "").strip()
    if not text_value:
        raise ValueError("text обязателен")
    planned = str(payload.get("date") or "").strip() or None
    if planned:
        try:
            datetime.strptime(planned, "%Y-%m-%d")
        except ValueError as exc:
            raise ValueError("date должен быть YYYY-MM-DD") from exc
    priority = str(payload.get("priority") or "normal")
    if priority not in ("low", "normal", "high", "critical"):
        priority = "normal"
    category = str(payload.get("category") or "work")
    steps_raw = payload.get("steps") or []
    if isinstance(steps_raw, str):
        steps_raw = [line.strip("-• \t") for line in steps_raw.splitlines() if line.strip()]
    steps = steps_raw
    msg_id = payload.get("msg_id")
    source = str(payload.get("source") or "agent")

    ref = _export_ref(payload)
    conn = db()

    # Склейка: если в этом же диалоге уже есть открытая задача — дополняем её этапом,
    # а не создаём новую (защита от дробления разговора на мелкие задачи).
    if bool(payload.get("merge", True)) and msg_id:
        thread_row = conn.execute(
            "SELECT thread_key FROM messages WHERE id = ?", (int(msg_id),)).fetchone()
        thread_key = (thread_row["thread_key"] if thread_row else "") or ""
        if thread_key:
            sibling = conn.execute(
                """SELECT t.id, t.planned_date FROM tasks t JOIN messages m ON m.id = t.msg_id
                   WHERE m.thread_key = ? AND t.done = 0
                     AND t.created_at >= datetime('now', '-1 day')
                   ORDER BY t.id DESC LIMIT 1""", (thread_key,)).fetchone()
            if sibling:
                task_id = int(sibling["id"])
                count = conn.execute(
                    "SELECT COUNT(*) FROM task_steps WHERE task_id = ?", (task_id,)).fetchone()[0]
                duplicate = conn.execute(
                    """SELECT 1 FROM task_steps
                       WHERE task_id = ? AND lower(trim(text)) = lower(trim(?))""",
                    (task_id, text_value[:300])).fetchone()
                if count < 8 and not duplicate:
                    conn.execute(
                        """INSERT INTO task_steps (task_id, text, done, ord, created_at)
                           VALUES (?, ?, 0, ?, ?)""",
                        (task_id, text_value[:300], count, now_iso()))
                if planned:
                    conn.execute(
                        """UPDATE tasks SET planned_date =
                             CASE WHEN planned_date IS NULL OR planned_date > ? THEN ?
                                  ELSE planned_date END
                           WHERE id = ?""", (planned, planned, task_id))
                conn.execute("UPDATE messages SET analyzed = 1 WHERE id = ?", (int(msg_id),))
                conn.commit()
                print(f"[tool] create_task ref={ref} -> #{task_id} (склеено с диалогом)")
                return {"task_id": task_id, "duplicate": False, "merged": True}

    existing = conn.execute(
        "SELECT id FROM tool_exports WHERE kind = 'task' AND ref_key = ?", (ref,)).fetchone()
    if existing:
        row = conn.execute("SELECT id FROM tasks WHERE id = ?",
                           (int(existing["external_id"]),)).fetchone()
        if row:
            dialog_id = payload.get("dialog_id")
            if dialog_id:
                conn.execute(
                    "UPDATE dialogs SET status = 'resolved' WHERE id = ?", (int(dialog_id),))
                conn.commit()
            print(f"[tool] create_task ref={ref} -> #{row['id']} (повтор)")
            return {"task_id": row["id"], "duplicate": True}

    cur = conn.execute(
        """INSERT INTO tasks (msg_id, text, planned_date, start_time, priority,
                              category, source, done, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)""",
        (msg_id, text_value[:500], planned,
         str(payload.get("time") or "") or None, priority, category, source, now_iso()))
    task_id = cur.lastrowid
    for index, step in enumerate(steps[:8]):
        step_text = str(step).strip()
        if not step_text:
            continue
        conn.execute(
            """INSERT INTO task_steps (task_id, text, done, ord, created_at)
               VALUES (?, ?, 0, ?, ?)""",
            (task_id, step_text[:300], index, now_iso()))
    if msg_id:
        conn.execute("UPDATE messages SET analyzed = 1 WHERE id = ?", (msg_id,))
    dialog_id = payload.get("dialog_id")
    if dialog_id:
        conn.execute(
            "UPDATE dialogs SET status = 'resolved' WHERE id = ?", (int(dialog_id),))
    conn.execute(
        """INSERT OR IGNORE INTO tool_exports (kind, ref_key, external_id, url, created_at)
           VALUES ('task', ?, ?, '', ?)""",
        (ref, str(task_id), now_iso()))
    conn.commit()
    print(f"[tool] create_task ref={ref} -> #{task_id} date={planned} priority={priority}")
    return {"task_id": task_id, "duplicate": False}


def tracker_sync(limit: int = 40) -> dict:
    """Закрывает задачи Asist24, если связанный issue в Трекере закрыт."""
    cfg = load_config()
    if not cfg.get("tracker_token"):
        return {"checked": 0, "closed": 0, "skipped": "нет токена Трекера"}
    token, org_id, queue, cloud = _tracker_params(cfg)
    conn = db()
    rows = conn.execute(
        """SELECT id, tracker_key FROM tasks
           WHERE done = 0 AND tracker_key IS NOT NULL AND tracker_key != ''
           ORDER BY id DESC LIMIT ?""", (limit,)).fetchall()
    closed = 0
    for row in rows:
        try:
            issue = yandex_tracker._request(
                token, org_id, "GET", f"/issues/{row['tracker_key']}", cloud=cloud)
            status = (issue.get("status") or {})
            key = str(status.get("key") or "")
            if key in ("closed", "resolved", "cancelled") or status.get("isFinal"):
                conn.execute("UPDATE tasks SET done = 1 WHERE id = ?", (row["id"],))
                conn.execute("UPDATE task_steps SET done = 1 WHERE task_id = ?", (row["id"],))
                closed += 1
        except Exception:  # noqa: BLE001
            continue
    conn.commit()
    if closed:
        print(f"[tracker] закрыто задач по статусу issue: {closed}")
    return {"checked": len(rows), "closed": closed}


def maintenance() -> dict:
    """Автозакрытие просроченных задач и напоминания по дедлайнам."""
    cfg = load_config()
    conn = db()
    days = int(cfg.get("auto_close_days") or 7)
    stale = conn.execute(
        """UPDATE tasks SET done = 1
           WHERE done = 0 AND planned_date IS NOT NULL
             AND planned_date < date('now', ?)""",
        (f"-{days} days",)).rowcount
    conn.commit()

    reminder = {"sent": 0}
    if cfg.get("reminders_enabled", True):
        rows = conn.execute(
            """SELECT id, text, planned_date FROM tasks
               WHERE done = 0 AND planned_date IN (date('now'), date('now', '+1 day'))
               ORDER BY planned_date, id LIMIT 10""").fetchall()
        if rows:
            lines = ["Напоминание Asist24:"]
            for row in rows:
                lines.append(f"• {row['planned_date']}: {row['text'][:80]}")
            message = "\n".join(lines)
            target = str(cfg.get("reminder_chat") or "").strip()
            if target:
                try:
                    _send_to_bridge(cfg, "telegram", target, message)
                    reminder["sent"] = len(rows)
                except Exception as exc:  # noqa: BLE001
                    reminder["error"] = str(exc)
    if stale:
        print(f"[maintenance] автозакрыто просроченных: {stale}")
    return {"auto_closed": stale, "reminders": reminder}



def backfill_dialog_answers() -> int:
    """Закрывает открытые диалоги, если ответ уже пришёл и лежит в базе."""
    conn = db()
    rows = conn.execute(
        "SELECT id, messenger, chat_id, created_at FROM dialogs WHERE status = 'pending'"
    ).fetchall()
    matched = 0
    for dialog in rows:
        subject = f"WhatsApp: {dialog['chat_id']}" if dialog["messenger"] == "whatsapp" \
            else None
        if not subject:
            continue
        message = conn.execute(
            """SELECT id, body FROM messages
               WHERE source = 'whatsapp' AND subject = ? AND created_at > ?
               ORDER BY id DESC LIMIT 1""",
            (subject, dialog["created_at"])).fetchone()
        if not message:
            continue
        conn.execute(
            """UPDATE dialogs SET answer = ?, answer_msg_id = ?, status = 'answered',
               answered_at = ? WHERE id = ?""",
            ((message["body"] or "")[:2000], message["id"], now_iso(), dialog["id"]))
        matched += 1
    if matched:
        conn.commit()
        print(f"[dialog] добивка ответов: {matched}")
    return matched



def tool_get_pending_messages(payload: dict) -> dict:
    """Неразобранные сообщения из базы (бэклог), самые новые первыми."""
    try:
        limit = int(payload.get("limit") or 10)
    except (TypeError, ValueError):
        limit = 10
    limit = max(1, min(30, limit))

    conn = db()
    rows = conn.execute(
        """SELECT id, source, ts, sender, subject, body, thread_key
           FROM messages WHERE analyzed = 0
           ORDER BY id DESC LIMIT ?""", (limit,)).fetchall()
    items = []
    for row in rows:
        attachments = [a["filename"] for a in conn.execute(
            "SELECT filename FROM attachments WHERE msg_id = ?", (row["id"],))]
        items.append({
            "id": row["id"],
            "source": row["source"],
            "date": row["ts"],
            "sender": row["sender"],
            "chat": row["subject"],
            "thread_key": row["thread_key"] or "",
            "text": (row["body"] or "")[:1500],
            "attachments": attachments,
        })
    total = conn.execute(
        "SELECT COUNT(*) FROM messages WHERE analyzed = 0").fetchone()[0]
    print(f"[tool] get_pending_messages -> {len(items)} из {total}")
    return {"pending_total": total, "messages": items}


def tool_get_dialogs(payload: dict) -> dict:
    """Отдаёт диалоги агенту: ожидающие ответа или уже отвеченные."""
    backfill_dialog_answers()
    status = str(payload.get("status") or "").strip() or None
    data = dialogs_list(limit=int(payload.get("limit") or 20), status=status)
    items = [{
        "dialog_id": item["id"],
        "messenger": item["messenger"],
        "chat_id": item["chat_id"],
        "question": item["question"],
        "answer": item["answer"],
        "status": item["status"],
        "created_at": item["created_at"],
        "answered_at": item["answered_at"],
    } for item in data["dialogs"]]
    print(f"[tool] get_dialogs status={status} -> {len(items)}")
    return {"dialogs": items, "count": len(items)}


def tool_dismiss_message(payload: dict) -> dict:
    """Удаляет сообщение, которое не требует действия: инфо, рассылка, спам."""
    ids = payload.get("msg_ids")
    if ids is None and payload.get("msg_id") is not None:
        ids = [payload.get("msg_id")]
    if not isinstance(ids, list):
        ids = [ids]
    clean = []
    for value in ids:
        try:
            clean.append(int(value))
        except (TypeError, ValueError):
            continue
    if not clean:
        raise ValueError("нужен msg_id или msg_ids")

    conn = db()
    marks = ",".join("?" for _ in clean)
    # связанные задачи отвязываем (их не должно быть, но данные не теряем)
    conn.execute(f"UPDATE tasks SET msg_id = NULL WHERE msg_id IN ({marks})", clean)
    # Мягкое скрытие: сообщение не показывается в сводке, но остаётся в истории —
    # иначе теряется контекст переписки (инцидент 23.12: «нашли монитор» удалили, и агент потерял суть).
    cur = conn.execute(f"UPDATE messages SET hidden=1, analyzed=1 WHERE id IN ({marks})", clean)
    conn.commit()
    print(f"[tool] dismiss_message ids={clean} hidden={cur.rowcount}")
    return {"hidden": cur.rowcount, "deleted": 0, "ids": clean}


def add_message(payload: dict) -> dict:
    """Ручная вставка сообщения (скопированный текст из любого мессенджера)."""
    body = str(payload.get("body") or "").strip()
    if not body:
        raise ValueError("Пустой текст сообщения")
    source = str(payload.get("source") or "manual").strip().lower()
    sender = str(payload.get("sender") or "вручную").strip()
    subject = str(payload.get("subject") or "Вставленное сообщение").strip()
    conn = db()
    ext_id = f"manual:{now_iso()}:{abs(hash(body)) % 10 ** 8}"
    conn.execute(
        """INSERT OR IGNORE INTO messages
           (source, ext_id, ts, sender, sender_name, subject, body, folder,
            attachments, analyzed, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, 'manual', '', 0, ?)""",
        (source, ext_id, now_iso(), sender, sender, subject, body, now_iso()))
    conn.commit()
    analyzed = analyze_pending(limit=5)
    return {"ok": True, "analyzed": analyzed}


def export_markdown(limit: int = 50) -> str:
    data = digest(limit)
    lines = [f"# Сводка сообщений — {datetime.now().strftime('%d.%m.%Y %H:%M')}", ""]
    lines.append(f"Писем: {data['counts']['messages']}, открытых задач: {data['counts']['open_tasks']}")
    lines.append("")
    lines.append("## Что нужно сделать")
    lines.append("")
    if data["tasks"]:
        for task in data["tasks"]:
            due = f" (до {task['due']})" if task["due"] else ""
            mark = "!" if task["priority"] == "high" else "-"
            lines.append(f"{mark} [ ] {task['text']}{due} — {task['subject'] or task['sender'] or ''}")
    else:
        lines.append("Открытых задач нет.")
    lines += ["", "## Письма", ""]
    for msg in data["messages"]:
        analysis = msg["analysis"] or {}
        lines.append(f"### {msg['subject'] or '(без темы)'}")
        lines.append("")
        lines.append(f"- От: {msg['sender_name']} <{msg['sender']}>")
        lines.append(f"- Дата: {msg['ts'][:16].replace('T', ' ')}")
        lines.append(f"- Приоритет: {analysis.get('priority', '—')}")
        if analysis.get("deadline"):
            lines.append(f"- Срок: {analysis['deadline']}")
        lines.append("")
        if analysis.get("summary"):
            lines.append(f"> {analysis['summary']}")
            lines.append("")
        for action in analysis.get("actions", []):
            lines.append(f"- [ ] {action}")
        if analysis.get("risks"):
            lines.append("")
            lines.append("Риски: " + "; ".join(analysis["risks"]))
        lines.append("")
    return "\n".join(lines)


# --------------------------------------------------------------------------
# demo data
# --------------------------------------------------------------------------
DEMO = [
    ("Запрос документов по договору №12-2026", "rcrmzrd@mail.ru",
     "Здравствуйте!\n\nПрошу предоставить акт сверки за 2026 год до 12.12.2026. "
     "Без него не сможем закрыть период, иначе будет штраф по договору.\n\n"
     "Также подтвердите получение этого письма.\n\nС уважением, Иван"),
    ("Согласование сметы на декабрь", "rcrmzrd@mail.ru",
     "Добрый день. Нужно согласовать смету до 10.12.2026. Если не согласуете, "
     "подрядчик приостановит работы. Смета во вложении.\nСпасибо."),
    ("Информационная рассылка: изменения в тарифах", "rcrmzrd@mail.ru",
     "Уведомляем вас, что с 1 января тарифы изменятся. Подробности на сайте. "
     "Это информационное письмо, отвечать не нужно."),
]


def seed_demo() -> int:
    conn = db()
    added = 0
    base = datetime.now()
    for i, (subject, sender, body) in enumerate(DEMO):
        ext_id = f"demo:{i}"
        ts = (base - timedelta(hours=i * 5)).isoformat(timespec="seconds")
        cur = conn.execute(
            """INSERT OR IGNORE INTO messages
               (source, ext_id, ts, sender, sender_name, subject, body, folder,
                attachments, analyzed, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,0,?)""",
            ("mail", ext_id, ts, sender, "Демо-отправитель", subject, body,
             "INBOX", "", now_iso()),
        )
        added += cur.rowcount
    conn.commit()
    analyze_pending()
    return added


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    server_version = "AssistServer/1.0"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    # helpers -------------------------------------------------------------
    def _json(self, payload, status: int = 200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _text(self, text: str, status: int = 200, ctype="text/plain; charset=utf-8",
              extra: dict | None = None):
        body = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except Exception:
            return {}

    # auth ----------------------------------------------------------------
    def _authorized(self) -> bool:
        """Проверка токена: заголовок Bearer / X-Assist-Token / ?token=."""
        token = auth_token()
        if not token:
            return True  # локальный режим без токена
        query = parse_qs(urlparse(self.path).query)
        if (query.get("token") or [""])[0] == token:
            return True
        header = (self.headers.get("Authorization") or "").strip()
        if header.lower().startswith("bearer ") and header[7:].strip() == token:
            return True
        return (self.headers.get("X-Assist-Token") or "").strip() == token

    def _signed_ok(self) -> bool:
        query = parse_qs(urlparse(self.path).query)
        try:
            att_id = int((query.get("id") or ["0"])[0])
            exp = int((query.get("exp") or ["0"])[0])
            sig = (query.get("sig") or [""])[0]
        except (TypeError, ValueError):
            return False
        if not att_id or exp < int(time.time()) or not sig:
            return False
        cfg = load_config()
        key = str(cfg.get("token") or "asist24").encode("utf-8")
        expected = hmac.new(key, f"{att_id}:{exp}".encode("utf-8"),
                            hashlib.sha256).hexdigest()[:24]
        return hmac.compare_digest(expected, sig)

    def _require_auth(self, path: str) -> bool:
        if path == "/api/attachment" and self._signed_ok():
            return True
        protected = path == "/app.apk" or (path.startswith("/api/") and path != "/api/health")
        if protected and not self._authorized():
            self._json({"error": "Требуется токен доступа", "need_token": True}, 401)
            return False
        return True

    # routing -------------------------------------------------------------
    def do_GET(self):
        path = unquote(urlparse(self.path).path)
        try:
            if path.startswith("/a/"):
                code = path[3:].strip("/")
                att_id = _decode_short_link(code)
                if not att_id:
                    return self._json({"error": "ссылка недействительна"}, 404)
                self.send_response(302)
                self.send_header("Location", _attachment_url(att_id))
                self.end_headers()
                return
            if not self._require_auth(path):
                return
            if path == "/api/state":
                cfg = load_config()
                safe = {k: v for k, v in cfg.items()
                        if k not in ("password", "deepseek_key", "token", "telegram_token",
                        "calendar_password", "tracker_token")}
                safe["has_credentials"] = bool(cfg.get("login") and cfg.get("password"))
                safe["has_deepseek"] = bool(cfg.get("deepseek_key"))
                safe["has_telegram"] = bool(cfg.get("telegram_token"))
                safe["tasks"] = task_stats()
                safe["llm"] = provider_status()
                return self._json(safe)
            if path == "/api/digest":
                return self._json(digest())
            if path == "/api/dispatcher/status":
                cfg = load_config()
                return self._json({"enabled": bool(cfg.get("dispatcher_enabled")),
                                   "url": cfg.get("dispatcher_url") or "",
                                   "last_error": cfg.get("dispatcher_last_error") or "",
                                   "check": dispatcher.ping(cfg)})

            if path == "/api/dialogs":
                return self._json(dialogs_list())
            if path == "/api/whatsapp/status":
                return self._json(whatsapp_status())
            if path == "/api/whatsapp/qr":
                cfg = load_config()
                url = str(cfg.get("whatsapp_url") or "http://whatsapp:3001").rstrip("/")
                try:
                    with urllib.request.urlopen(url + "/qr.png", timeout=20) as response:
                        data = response.read()
                    self.send_response(200)
                    self.send_header("Content-Type", "image/png")
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(data)
                    return
                except Exception as exc:  # noqa: BLE001
                    return self._json({"error": str(exc)}, 502)
            if path == "/api/export/status":

                return self._json(export_status())
            if path == "/api/telegram/status":
                return self._json(telegram_bridge_status())
            if path == "/api/telegram/qr":
                cfg = load_config()
                url = str(cfg.get("telegram_bridge_url") or "http://telegram:3002").rstrip("/")
                try:
                    with urllib.request.urlopen(url + "/qr.png", timeout=20) as response:
                        data = response.read()
                    self.send_response(200)
                    self.send_header("Content-Type", "image/png")
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(data)
                    return
                except Exception as exc:  # noqa: BLE001
                    return self._json({"error": str(exc)}, 502)
            if path == "/api/llm/error":
                return self._json(dict(analyze_mod.LAST_ERROR))
            if path == "/api/llm/check":
                return self._json(llm_ping())
            if path == "/api/attachment":
                query = parse_qs(urlparse(self.path).query)
                try:
                    att_id = int((query.get("id") or ["0"])[0])
                except ValueError:
                    att_id = 0
                row = db().execute(
                    "SELECT filename, mime, path, text, pii FROM attachments WHERE id = ?",
                    (att_id,)).fetchone()
                if not row:
                    return self._text("Файл не найден", 404)
                mode = (query.get("mode") or [""])[0]
                if mode == "text" or (row["pii"] and mode != "raw"):
                    content = row["text"] or "Текст не извлечён (возможно, скан)"
                    return self._text(content, ctype="text/plain; charset=utf-8",
                                      extra={"Content-Disposition": "inline"})
                file_path = DATA / row["path"]
                if not file_path.exists():
                    return self._text("Файл удалён с диска", 404)
                data = file_path.read_bytes()
                ctype = mimetypes.guess_type(row["filename"])[0] or "application/octet-stream"
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header(
                    "Content-Disposition",
                    "inline; filename*=UTF-8''" + quote(row["filename"]))
                self.end_headers()
                self.wfile.write(data)
                return
            if path == "/api/calendar":
                query = parse_qs(urlparse(self.path).query)
                today = date.today()
                start = (query.get("start") or [today.isoformat()])[0]
                end = (query.get("end") or [(today + timedelta(days=45)).isoformat()])[0]
                return self._json(calendar(start, end))
            if path == "/api/export.md":
                md = export_markdown()
                name = f"digest-{datetime.now().strftime('%Y%m%d-%H%M')}.md"
                return self._text(md, ctype="text/markdown; charset=utf-8",
                                  extra={"Content-Disposition": f'attachment; filename="{name}"'})
            if path == "/api/health":
                return self._json({"ok": True, "db": str(DB_FILE)})
            if path == "/app.apk":
                apk = ROOT / "android" / "out" / "Assistant.apk"
                if not apk.exists():
                    return self._text("APK ещё не собран: python android/build.py", 404)
                data = apk.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "application/vnd.android.package-archive")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Content-Disposition",
                                 'attachment; filename="Assistant.apk"')
                self.end_headers()
                self.wfile.write(data)
                return
            return self._static(path)
        except Exception as exc:
            traceback.print_exc()
            return self._json({"error": str(exc)}, 500)

    def do_POST(self):
        path = unquote(urlparse(self.path).path)
        try:
            if not self._require_auth(path):
                return
            if path == "/api/settings":
                payload = self._body()
                cfg = load_config()
                for key in ("login", "password", "sender", "folders", "digest_time",
                            "telegram_token", "day_start", "deepseek_key",
                            "imap_host", "imap_connect_host", "imap_tls",
                            "whatsapp_url", "calendar_login", "calendar_password",
                            "calendar_href", "tracker_token", "tracker_org_id",
                            "tracker_queue", "dispatcher_url", "dispatcher_login",
                            "dispatcher_password", "dispatcher_token", "dispatcher_department",
                            "dispatcher_path", "dispatcher_auth_header", "dispatcher_auth_scheme",
                            "dispatcher_health_path", "dispatcher_field_map",
                            "tracker_assignee", "public_url", "owner_chat_id"):
                    if key in payload and payload[key] is not None:
                        cfg[key] = str(payload[key]).strip()
                for flag in ("telegram_enabled", "auto_plan", "whatsapp_enabled",
                             "calendar_enabled", "tracker_enabled", "tracker_cloud",
                             "dispatcher_enabled"):
                    if flag in payload:
                        cfg[flag] = bool(payload[flag])
                for number, upper in (("limit", 500), ("max_per_day", 50),
                                      ("imap_port", 65535), ("dispatcher_department_id", 100000),
                                      ("procurement_quantity", 1000), ("dispatcher_timeout", 600)):
                    if number in payload and payload[number] not in (None, ""):
                        low = 0 if number == "dispatcher_department_id" else 1
                        cfg[number] = max(low, min(upper, int(payload[number])))
                if (cfg.get("calendar_enabled") or cfg.get("tracker_enabled")) \
                        and not cfg.get("export_since"):
                    cfg["export_since"] = now_iso()
                save_config(cfg)
                apply_llm_env(cfg)
                return self._json({"ok": True,
                                   "has_credentials": bool(cfg["login"] and cfg["password"])})

            if path == "/api/refresh":
                cfg = load_config()
                try:
                    stats = refresh(cfg)
                except RuntimeError as exc:
                    return self._json({"error": str(exc)}, 400)
                except Exception as exc:
                    traceback.print_exc()
                    return self._json({"error": f"Не удалось получить почту: {exc}"}, 502)
                cfg["last_digest_date"] = date.today().isoformat()
                save_config(cfg)
                return self._json({"ok": True, "stats": stats, "digest": digest()})

            if path == "/api/steps/toggle":
                payload = self._body()
                try:
                    step_id = int(payload.get("id"))
                except (TypeError, ValueError):
                    return self._json({"error": "Не указан этап"}, 400)
                done = 1 if payload.get("done") else 0
                conn = db()
                row = conn.execute(
                    "SELECT task_id FROM task_steps WHERE id = ?", (step_id,)).fetchone()
                if not row:
                    return self._json({"error": "Этап не найден"}, 404)
                conn.execute("UPDATE task_steps SET done = ? WHERE id = ?", (done, step_id))
                remaining = conn.execute(
                    "SELECT COUNT(*) FROM task_steps WHERE task_id = ? AND done = 0",
                    (row["task_id"],)).fetchone()[0]
                conn.execute("UPDATE tasks SET done = ? WHERE id = ?",
                             (0 if remaining else 1, row["task_id"]))
                conn.commit()
                return self._json({"ok": True, "task_done": not remaining,
                                   "digest": digest()})
            if path == "/api/tasks/toggle":
                payload = self._body()
                task_id = int(payload["id"])
                done = 1 if payload.get("done") else 0
                conn = db()
                conn.execute("UPDATE tasks SET done = ? WHERE id = ?", (done, task_id))
                conn.execute("UPDATE task_steps SET done = ? WHERE task_id = ?", (done, task_id))
                conn.commit()
                return self._json({"ok": True, "tasks": task_stats()})

            if path == "/api/tasks/add":
                try:
                    result = add_task(self._body())
                except ValueError as exc:
                    return self._json({"error": str(exc)}, 400)
                return self._json({**result, "digest": digest()})

            if path == "/api/tasks/update":
                try:
                    result = update_task(self._body())
                except ValueError as exc:
                    return self._json({"error": str(exc)}, 400)
                return self._json({**result, "digest": digest()})

            if path == "/api/tasks/delete":
                result = delete_task(self._body())
                return self._json({**result, "digest": digest()})

            if path == "/api/tasks/auto-plan":
                cfg = load_config()
                result = auto_plan(cfg)
                return self._json({**result, "digest": digest()})

            if path == "/api/internal/tools/create-tracker-issue":
                payload = self._body()
                try:
                    result = tool_create_tracker_issue(payload)
                except ValueError as exc:
                    return self._json({"ok": False, "error": str(exc)}, 400)
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    return self._json({"ok": False, "error": f"трекер: {exc}"}, 502)
                return self._json({"ok": True, "issue": result})
            if path == "/api/internal/tools/create-calendar-event":
                payload = self._body()
                try:
                    result = tool_create_calendar_event(payload)
                except ValueError as exc:
                    return self._json({"ok": False, "error": str(exc)}, 400)
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    return self._json({"ok": False, "error": f"календарь: {exc}"}, 502)
                return self._json({"ok": True, "event": result})
            if path == "/api/internal/tools/fetch-emails":
                payload = self._body()
                try:
                    result = tool_fetch_emails(payload)
                except RuntimeError as exc:
                    return self._json({"ok": False, "error": str(exc)}, 400)
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    return self._json({"ok": False, "error": f"почта: {exc}"}, 502)
                return self._json({"ok": True, **result})
            if path == "/api/internal/tools/fetch-telegram-messages":
                payload = self._body()
                try:
                    result = tool_fetch_telegram_messages(payload)
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    return self._json({"ok": False, "error": f"Telegram: {exc}"}, 502)
                return self._json({"ok": True, **result})

            if path == "/api/internal/tools/send-telegram-message":
                payload = self._body()
                try:
                    result = tool_send_telegram_message(payload)
                except ValueError as exc:
                    return self._json({"ok": False, "error": str(exc)}, 400)
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    return self._json({"ok": False, "error": f"Telegram: {exc}"}, 502)
                return self._json({"ok": True, "result": result})

            if path == "/api/internal/tools/fetch-whatsapp-messages":
                payload = self._body()
                try:
                    result = tool_fetch_whatsapp_messages(payload)
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    return self._json({"ok": False, "error": f"WhatsApp: {exc}"}, 502)
                return self._json({"ok": True, **result})

            if path == "/api/internal/tools/send-whatsapp-message":
                payload = self._body()
                try:
                    result = tool_send_whatsapp_message(payload)
                except ValueError as exc:
                    return self._json({"ok": False, "error": str(exc)}, 400)
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    return self._json({"ok": False, "error": f"WhatsApp: {exc}"}, 502)
                return self._json({"ok": True, "result": result})

            if path == "/api/internal/tools/send-clarification":
                payload = self._body()
                try:
                    result = tool_send_clarification(payload)
                except ValueError as exc:
                    return self._json({"ok": False, "error": str(exc)}, 400)
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    return self._json({"ok": False, "error": f"уточнение: {exc}"}, 502)
                return self._json({"ok": True, "dialog": result})

            if path == "/api/internal/tools/analyze-heuristic":
                payload = self._body()
                try:
                    result = tool_analyze_heuristic(payload)
                except ValueError as exc:
                    return self._json({"ok": False, "error": str(exc)}, 400)
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    return self._json({"ok": False, "error": f"эвристика: {exc}"}, 502)
                return self._json({"ok": True, "analysis": result})

            if path == "/api/internal/tools/create-task":
                payload = self._body()
                try:
                    result = tool_create_task(payload)
                except ValueError as exc:
                    return self._json({"ok": False, "error": str(exc)}, 400)
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    return self._json({"ok": False, "error": f"задача: {exc}"}, 502)
                return self._json({"ok": True, "task": result})

            if path == "/api/internal/tools/dismiss-message":
                payload = self._body()
                try:
                    result = tool_dismiss_message(payload)
                except ValueError as exc:
                    return self._json({"ok": False, "error": str(exc)}, 400)
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    return self._json({"ok": False, "error": f"скрытие: {exc}"}, 502)
                return self._json({"ok": True, **result})

            if path == "/api/internal/tools/get-dialogs":
                payload = self._body()
                try:
                    result = tool_get_dialogs(payload)
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    return self._json({"ok": False, "error": f"диалоги: {exc}"}, 502)
                return self._json({"ok": True, **result})

            if path == "/api/internal/tools/create-dispatch-ticket":
                payload = self._body()
                try:
                    result = tool_create_dispatch_ticket(payload)
                except ValueError as exc:
                    return self._json({"ok": False, "error": str(exc)}, 400)
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    return self._json({"ok": False, "error": f"диспетчер: {exc}"}, 502)
                return self._json({"ok": True, "ticket": result})

            if path == "/api/internal/tools/search-registry":
                payload = self._body()
                try:
                    result = tool_search_registry(payload)
                except ValueError as exc:
                    return self._json({"ok": False, "error": str(exc)}, 400)
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    return self._json({"ok": False, "error": f"поиск: {exc}"}, 502)
                return self._json({"ok": True, **result})

            if path == "/api/internal/tools/chat-context":
                payload = self._body()
                try:
                    result = tool_get_chat_context(payload)
                except ValueError as exc:
                    return self._json({"ok": False, "error": str(exc)}, 400)
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    return self._json({"ok": False, "error": f"контекст: {exc}"}, 502)
                return self._json({"ok": True, **result})

            if path == "/api/internal/tools/proactive-tick":
                try:
                    return self._json({"ok": True, "result": proactive_tick()})
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    return self._json({"ok": False, "error": f"проактивность: {exc}"}, 502)

            if path == "/api/internal/tools/check-ticket-statuses":
                try:
                    return self._json({"ok": True, "result": check_ticket_statuses()})
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    return self._json({"ok": False, "error": f"статусы: {exc}"}, 502)

            if path == "/api/internal/tools/remember":
                try:
                    return self._json({"ok": True, "result": tool_remember(self._body())})
                except ValueError as exc:
                    return self._json({"ok": False, "error": str(exc)}, 400)
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    return self._json({"ok": False, "error": f"память: {exc}"}, 502)

            if path == "/api/internal/tools/recall":
                try:
                    return self._json({"ok": True, **tool_recall(self._body())})
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    return self._json({"ok": False, "error": f"память: {exc}"}, 502)

            if path == "/api/internal/tools/notify-owner":
                try:
                    body = self._body()
                    text = str(body.get("text") or "").strip()
                    if not text:
                        return self._json({"ok": False, "error": "text обязателен"}, 400)
                    return self._json({"ok": True, "sent": _notify_owner(text[:3000])})
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    return self._json({"ok": False, "error": f"уведомление: {exc}"}, 502)

            if path == "/api/internal/tools/move-equipment":
                payload = self._body()
                try:
                    return self._json({"ok": True, "result": tool_move_equipment(payload)})
                except ValueError as exc:
                    return self._json({"ok": False, "error": str(exc)}, 400)
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    return self._json({"ok": False, "error": f"перемещение: {exc}"}, 502)

            if path == "/api/internal/tools/context-digest":
                try:
                    return self._json({"ok": True, **tool_context_digest(self._body())})
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    return self._json({"ok": False, "error": f"контекст: {exc}"}, 502)

            if path == "/api/internal/tools/sync-itsm-history":
                try:
                    payload = self._body()
                    return self._json({"ok": True, "result": sync_itsm_history(bool(payload.get("force")))})
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    return self._json({"ok": False, "error": f"история: {exc}"}, 502)

            if path == "/api/internal/tools/search-itsm-history":
                try:
                    return self._json({"ok": True, **tool_search_itsm_history(self._body())})
                except ValueError as exc:
                    return self._json({"ok": False, "error": str(exc)}, 400)
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    return self._json({"ok": False, "error": f"история: {exc}"}, 502)

            if path == "/api/internal/tools/web-search":
                try:
                    return self._json({"ok": True, **tool_web_search(self._body())})
                except ValueError as exc:
                    return self._json({"ok": False, "error": str(exc)}, 400)
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    return self._json({"ok": False, "error": f"веб-поиск: {exc}"}, 502)

            if path == "/api/internal/tools/retry-escalations":
                try:
                    return self._json({"ok": True, "result": retry_escalations()})
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    return self._json({"ok": False, "error": f"эскалации: {exc}"}, 502)

            if path == "/api/internal/tools/pending-messages":
                payload = self._body()
                try:
                    result = tool_get_pending_messages(payload)
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    return self._json({"ok": False, "error": f"бэклог: {exc}"}, 502)
                return self._json({"ok": True, **result})

            if path == "/api/export/push":
                cfg = load_config()
                if not (cfg.get("calendar_enabled") or cfg.get("tracker_enabled")):
                    return self._json({"error": "Выгрузка отключена в настройках"}, 400)
                return self._json({"ok": True, "result": export_pending(cfg, limit=50),
                                   "status": export_status()})
            if path == "/api/telegram/bridge-poll":
                cfg = load_config()
                try:
                    stats = telegram_bridge_fetch(cfg)
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    return self._json({"error": f"Telegram: {exc}"}, 502)
                return self._json({"ok": True, "stats": stats, "digest": digest()})

            if path == "/api/telegram/password":
                payload = self._body()
                cfg = load_config()
                url = str(cfg.get("telegram_bridge_url") or "http://telegram:3002").rstrip("/")
                body = json.dumps({"password": str(payload.get("password") or "")}).encode()
                request = urllib.request.Request(
                    url + "/password", data=body, method="POST",
                    headers={"Content-Type": "application/json"})
                try:
                    with urllib.request.urlopen(request, timeout=60) as response:
                        data = json.loads(response.read().decode("utf-8"))
                except Exception as exc:  # noqa: BLE001
                    return self._json({"error": f"Telegram: {exc}"}, 502)
                return self._json(data)
            if path == "/api/whatsapp/poll":
                cfg = load_config()
                try:
                    stats = whatsapp_fetch(cfg)
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    return self._json({"error": f"WhatsApp: {exc}"}, 502)
                return self._json({"ok": True, "stats": stats, "digest": digest()})
            if path == "/api/telegram/poll":
                try:
                    stats = telegram_poll(load_config())
                except RuntimeError as exc:
                    return self._json({"error": str(exc)}, 400)
                except Exception as exc:
                    traceback.print_exc()
                    return self._json({"error": f"Telegram: {exc}"}, 502)
                return self._json({"ok": True, "stats": stats, "digest": digest()})

            if path == "/api/messages/add":
                try:
                    result = add_message(self._body())
                except ValueError as exc:
                    return self._json({"error": str(exc)}, 400)
                return self._json({**result, "digest": digest()})

            if path == "/api/demo":
                added = seed_demo()
                return self._json({"ok": True, "added": added, "digest": digest()})

            return self._json({"error": "not found"}, 404)
        except Exception as exc:
            traceback.print_exc()
            return self._json({"error": str(exc)}, 500)

    # static --------------------------------------------------------------
    def _static(self, path: str):
        if path in ("", "/"):
            path = "/index.html"
        target = (STATIC / path.lstrip("/")).resolve()
        if not str(target).startswith(str(STATIC.resolve())) or not target.is_file():
            if path == "/manifest.webmanifest":
                return self._json({}, 404)
            return self._text("404 Not Found", 404)
        ctype, _ = mimetypes.guess_type(str(target))
        ctype = ctype or "application/octet-stream"
        if target.suffix == ".webmanifest":
            ctype = "application/manifest+json"
        if target.suffix == ".js":
            ctype = "text/javascript; charset=utf-8"
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)


# --------------------------------------------------------------------------
# scheduler
# --------------------------------------------------------------------------
def scheduler_loop(stop: threading.Event):
    while not stop.is_set():
        try:
            cfg = load_config()
            # Telegram: опрос бота
            if cfg.get("telegram_enabled") and cfg.get("telegram_token"):
                try:
                    telegram_poll(cfg)
                except Exception as exc:
                    print(f"[telegram] {exc}")
            if cfg.get("telegram_enabled") and not cfg.get("telegram_token"):
                try:
                    telegram_bridge_fetch(cfg)
                except Exception as exc:  # noqa: BLE001
                    print(f"[tg] bridge: {exc}")
            if cfg.get("whatsapp_enabled"):
                try:
                    whatsapp_fetch(cfg)
                except Exception as exc:  # noqa: BLE001
                    print(f"[whatsapp] {exc}")
            try:
                backfill_dialog_answers()
            except Exception as exc:  # noqa: BLE001
                print(f"[dialog] {exc}")
            if cfg.get("tracker_token"):
                try:
                    tracker_sync()
                except Exception as exc:  # noqa: BLE001
                    print(f"[tracker] sync: {exc}")
            target = str(cfg.get("digest_time") or "09:00")
            now = datetime.now()
            today = now.date().isoformat()
            if (now.strftime("%H:%M") == target
                    and cfg.get("last_digest_date") != today
                    and cfg.get("login") and cfg.get("password")):
                print(f"[scheduler] утренняя сводка {target}")
                refresh(cfg)
                try:
                    maintenance()
                except Exception as exc:  # noqa: BLE001
                    print(f"[maintenance] {exc}")
                cfg["last_digest_date"] = today
                save_config(cfg)
        except Exception:
            traceback.print_exc()
        stop.wait(30)


def lan_ips() -> list[str]:
    ips = set()
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(("8.8.8.8", 80))
        ips.add(sock.getsockname()[0])
        sock.close()
    except Exception:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127."):
                ips.add(ip)
    except Exception:
        pass
    return sorted(ips)



# ======== Умные инструменты: поиск по реестрам, контекст чата, эскалации ========

import difflib as _difflib
import re as _re


def _search_norm(value: str) -> str:
    return "".join(ch for ch in str(value or "").lower() if ch.isalnum())


def _search_score(text: str, needle: str, tokens: list) -> int:
    t = _search_norm(text)
    if not t or not needle:
        return 0
    if t == needle:
        return 100
    if t.startswith(needle) or needle in t:
        return 80
    if tokens and all(tok in t for tok in tokens):
        return 65
    ratio = _difflib.SequenceMatcher(None, needle, t).ratio()
    if ratio >= 0.62:
        return int(ratio * 55)
    return 0


def tool_search_registry(payload: dict) -> dict:
    """Поиск по всем справочникам ITSM: отделы, кабинеты, принтеры, картриджи."""
    cfg = load_config()
    ok, reason = dispatcher.enabled(cfg)
    if not ok:
        raise ValueError(reason)
    query = str(payload.get("query") or "").strip()
    if not query:
        raise ValueError("query обязателен")
    limit = int(payload.get("limit") or 15)
    needle = _search_norm(query)
    raw_tokens = _re.findall(r"[0-9a-zа-яё]+", query.lower())
    tokens = [t for t in raw_tokens if len(t) >= 2] or raw_tokens

    refs = dispatcher.references(cfg)
    try:
        rooms = dispatcher.all_rooms(cfg)
    except Exception:  # noqa: BLE001
        rooms = []
    depts = {int(d.get("id") or 0): d for d in refs.get("departments", [])}

    out = []

    def add(kind, item_id, name, hay, extra):
        score = _search_score(hay, needle, tokens)
        if score <= 0:
            return
        data = {"type": kind, "id": item_id, "name": name, "score": score}
        data.update(extra)
        out.append(data)

    for d in refs.get("departments", []):
        hay = " ".join(str(x or "") for x in (d.get("name"), d.get("floor"), d.get("code"),
                                               d.get("organizationName")))
        did = int(d.get("id") or 0)
        add("department", d.get("id"), d.get("name"), hay, {
            "floor": d.get("floor"), "mainRoom": d.get("mainRoom"),
            "organizationName": d.get("organizationName"),
            "printers": sum(1 for p in refs.get("printers", []) if int(p.get("departmentId") or 0) == did),
        })

    for r in rooms:
        dept = depts.get(int(r.get("departmentId") or 0))
        name = str(r.get("roomNumber") or "")
        hay = " ".join(str(x or "") for x in (name, r.get("floor"), dept.get("name") if dept else "",
                                               dept.get("organizationName") if dept else ""))
        add("room", r.get("id"), name, hay, {
            "departmentId": r.get("departmentId"),
            "departmentName": dept.get("name") if dept else None,
            "organizationName": dept.get("organizationName") if dept else None,
            "floor": r.get("floor"),
        })

    for p in refs.get("printers", []):
        sup = p.get("supplies") or []
        dep_p = depts.get(int(p.get("departmentId") or 0)) or {}
        hay = " ".join(str(x or "") for x in (p.get("modelName"), p.get("room"), p.get("departmentName"),
                                              p.get("inventoryNumber"), p.get("serialNumber"),
                                              dep_p.get("organizationName")))
        add("printer", p.get("id"), p.get("modelName"), hay, {
            "departmentId": p.get("departmentId"), "departmentName": p.get("departmentName"),
            "organizationName": dep_p.get("organizationName"),
            "room": p.get("room"),
            "supplies": [s.get("modelName") for s in sup],
        })

    try:
        all_equipment = dispatcher.equipment_list(cfg)
    except Exception:  # noqa: BLE001
        all_equipment = []
    for e in all_equipment:
        dep = depts.get(int(e.get("departmentId") or 0))
        hay = " ".join(str(x or "") for x in (e.get("model"), e.get("room"), e.get("inventoryNumber"),
                                               e.get("categoryName"), dep.get("name") if dep else "",
                                               dep.get("organizationName") if dep else ""))
        add("equipment", e.get("id"), e.get("model"), hay, {
            "room": e.get("room"), "departmentId": e.get("departmentId"),
            "departmentName": dep.get("name") if dep else None,
            "organizationName": dep.get("organizationName") if dep else None,
            "inventoryNumber": e.get("inventoryNumber"), "categoryName": e.get("categoryName"),
            "hasOpenRepair": e.get("hasOpenRepair"),
        })

    for c in refs.get("cartridges", []):
        hay = " ".join(str(x or "") for x in (c.get("modelName"), c.get("manufacturer"),
                                               c.get("colorName"), c.get("consumableTypeName")))
        add("cartridge", c.get("id"), c.get("modelName"), hay, {
            "inStock": c.get("inStock"), "manufacturer": c.get("manufacturer"),
            "color": c.get("colorName"), "consumableType": c.get("consumableTypeName"),
        })

    out.sort(key=lambda x: -x["score"])
    out = out[:max(1, min(limit, 50))]
    print(f"[tool] search_registry '{query}' -> {len(out)} совпадений")
    return {"query": query, "count": len(out), "results": out}



def _chat_from_ticket_payload(payload: dict, conn) -> tuple:
    """chat_id/messenger из payload (или из msg_id) для эскалаций."""
    chat_id = str(payload.get("chat_id") or "").strip()
    messenger = str(payload.get("messenger") or "").strip().lower()
    msg_id = payload.get("msg_id")
    if msg_id and not chat_id:
        try:
            row = conn.execute("SELECT source, subject FROM messages WHERE id=?", (int(msg_id),)).fetchone()
        except Exception:  # noqa: BLE001
            row = None
        if row:
            subject = row["subject"] or ""
            if row["source"] == "whatsapp" and subject.startswith("WhatsApp: "):
                chat_id = subject.split(": ", 1)[1]
                messenger = messenger or "whatsapp"
    if chat_id and not messenger:
        messenger = "whatsapp" if ("@lid" in chat_id or chat_id.endswith("@s.whatsapp.net")) else "telegram"
    return chat_id, messenger


def _chat_subject(messenger: str, chat_id: str) -> str:
    return f"WhatsApp: {chat_id}" if messenger == "whatsapp" else f"Telegram: {chat_id}"


def tool_get_chat_context(payload: dict) -> dict:
    """Карточка обращения: сообщения, вопросы/ответы, задачи и эскалации по чату."""
    conn = db()
    chat_id = str(payload.get("chat_id") or "").strip()
    msg_id = payload.get("msg_id")
    if not chat_id and msg_id:
        row = conn.execute("SELECT source, subject FROM messages WHERE id = ?", (int(msg_id),)).fetchone()
        if row and row["source"] == "whatsapp":
            subject = row["subject"] or ""
            chat_id = subject.split(": ", 1)[1] if ": " in subject else ""
    if not chat_id:
        raise ValueError("chat_id или msg_id обязателен")
    messenger = str(payload.get("messenger") or "").strip().lower()
    if not messenger:
        messenger = "whatsapp" if ("@lid" in chat_id or chat_id.endswith("@s.whatsapp.net")) else "telegram"
    limit = int(payload.get("limit") or 20)
    days = payload.get("days")

    dialogs = [dict(r) for r in conn.execute(
        """SELECT id, status, question, answer, created_at, answered_at FROM dialogs
           WHERE messenger=? AND chat_id=? ORDER BY id DESC LIMIT ?""",
        (messenger, chat_id, limit))]
    for d in dialogs:
        d["question"] = (d.get("question") or "")[:600]
        d["answer"] = (d.get("answer") or "")[:600]

    subject = _chat_subject(messenger, chat_id)
    sql_msg = """SELECT id, ts, sender_name, substr(body,1,600) AS body FROM messages
           WHERE source=? AND subject=?"""
    args_msg = [messenger, subject]
    if days:
        try:
            cutoff = (datetime.utcnow() - timedelta(days=float(days))).strftime("%Y-%m-%dT%H:%M:%S")
            sql_msg += " AND ts >= ?"
            args_msg.append(cutoff)
        except (TypeError, ValueError):
            pass
    sql_msg += " ORDER BY id DESC LIMIT ?"
    args_msg.append(limit)
    messages = [dict(r) for r in conn.execute(sql_msg, args_msg)]
    if not messages and messenger == "telegram" and payload.get("name"):
        messages = [dict(r) for r in conn.execute(
            """SELECT id, ts, sender_name, substr(body,1,600) AS body FROM messages
               WHERE source='telegram' AND sender_name=? ORDER BY id DESC LIMIT ?""",
            (str(payload.get("name")), limit))]

    task_ids = set()
    for d in dialogs:
        row = conn.execute("SELECT external_id FROM tool_exports WHERE kind='task' AND ref_key=?",
                           (f"dialog-{d['id']}",)).fetchone()
        if row:
            try:
                task_ids.add(int(row["external_id"]))
            except (TypeError, ValueError):
                pass
    for m in messages:
        row = conn.execute("SELECT id FROM tasks WHERE msg_id=? AND done=0", (m["id"],)).fetchone()
        if row:
            task_ids.add(int(row["id"]))
    tasks = []
    for tid in sorted(task_ids)[-10:]:
        row = conn.execute("SELECT id, text, planned_date, done FROM tasks WHERE id=?", (tid,)).fetchone()
        if row:
            tasks.append(dict(row))

    escs = [dict(r) for r in conn.execute(
        "SELECT id, kind, reason, status, created_at FROM escalations WHERE chat_id=? ORDER BY id DESC LIMIT 5",
        (chat_id,))]

    person = messages[0].get("sender_name") if messages else ""
    tickets = [dict(r) for r in conn.execute(
        """SELECT ticket_kind, number, last_status_name, closed, created_at FROM ticket_tracking
           WHERE chat_id=? ORDER BY id DESC LIMIT 10""", (chat_id,))]
    memories = [dict(r) for r in conn.execute(
        "SELECT key, value FROM memories ORDER BY updated_at DESC LIMIT 10")]
    print(f"[tool] get_chat_context chat={chat_id} dialogs={len(dialogs)} messages={len(messages)} tasks={len(tasks)} tickets={len(tickets)}")
    return {"chat_id": chat_id, "messenger": messenger, "person": person,
            "dialogs": dialogs, "messages": messages, "tasks": tasks, "escalations": escs,
            "tickets": tickets, "memories": memories}


def _notify_owner(text: str) -> bool:
    cfg = load_config()
    target = str(cfg.get("owner_chat_id") or cfg.get("reminder_chat") or "").strip()
    if not target:
        return False
    try:
        _send_to_bridge(cfg, "telegram", target, text)
        return True
    except Exception as exc:  # noqa: BLE001
        print(f"[escalation] не удалось уведомить владельца: {exc}")
        return False


def _record_escalation(kind: str, reason: str, payload: dict, chat_id: str = "",
                       messenger: str = "") -> int:
    conn = db()
    payload_json = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    row = conn.execute(
        "SELECT id FROM escalations WHERE status='open' AND kind=? AND chat_id=? AND payload=?",
        (kind, chat_id or "", payload_json)).fetchone()
    if row:
        return int(row["id"])
    cur = conn.execute(
        """INSERT INTO escalations (kind, messenger, chat_id, payload, reason, status, created_at)
           VALUES (?, ?, ?, ?, ?, 'open', ?)""",
        (kind, messenger or "", chat_id or "", payload_json, reason[:1000], now_iso()))
    conn.commit()
    eid = int(cur.lastrowid)
    text = ("⚠️ Asist24: нужна ваша помощь.\n" + reason[:900] +
            "\n\nКак только данные в ITSM появятся — заявка создастся автоматически.")
    if _notify_owner(text):
        conn.execute("UPDATE escalations SET notified_at=? WHERE id=?", (now_iso(), eid))
        conn.commit()
    print(f"[escalation] #{eid} {kind} chat={chat_id}")
    return eid


def retry_escalations(cfg: dict | None = None) -> dict:
    """Повторяет заблокированные заявки: если данные ITSM появились — создаёт заявку и пишет в чат."""
    cfg = cfg or load_config()
    ok, reason = dispatcher.enabled(cfg)
    if not ok:
        return {"ok": False, "error": reason}
    conn = db()
    rows = conn.execute("SELECT * FROM escalations WHERE status='open' ORDER BY id").fetchall()
    resolved = []
    for row in rows:
        try:
            payload = json.loads(row["payload"] or "{}")
        except json.JSONDecodeError:
            continue
        try:
            result = tool_create_dispatch_ticket(payload)
        except ValueError as exc:
            print(f"[escalation] #{row['id']} пока не готова: {str(exc)[:160]}")
            continue
        except Exception as exc:  # noqa: BLE001
            print(f"[escalation] #{row['id']} ошибка повтора: {exc}")
            continue
        conn.execute("UPDATE escalations SET status='resolved', resolved_at=? WHERE id=?",
                     (now_iso(), row["id"]))
        conn.commit()
        resolved.append({"id": row["id"], "ticket": result.get("ticket_id")})
        chat_id = row["chat_id"] or payload.get("chat_id") or ""
        messenger = row["messenger"] or payload.get("messenger") or ""
        text = _ticket_success_text(result, prefix="Хорошие новости: принтер теперь в реестре. ")
        if chat_id and messenger:
            try:
                _send_to_bridge(cfg, messenger, chat_id, text)
            except Exception as exc:  # noqa: BLE001
                print(f"[escalation] не удалось написать в чат: {exc}")
        _notify_owner("✅ Asist24: данные в ITSM появились, заявка создана: " + str(result.get("ticket_id")))
        print(f"[escalation] #{row['id']} решена: {result.get('ticket_id')}")
    return {"retried": len(rows), "resolved": resolved}


def _ticket_success_text(result: dict, prefix: str = "") -> str:
    text = prefix + f"Заявка на замену картриджа {result.get('ticket_id')} создана."
    purchase = result.get("purchase") or {}
    stock = result.get("stock")
    if purchase.get("number"):
        text += (f" На складе картриджа нет — оформил закупку {purchase['number']}"
                 f" на {purchase.get('quantity')} шт.")
    elif stock is not None:
        text += " Картридж есть на складе."
    return text






# ======== Статусы заявок, проактивные проверки, память ========

def _state_get(key: str, default: str = "") -> str:
    row = db().execute("SELECT value FROM agent_state WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def _state_set(key: str, value: str) -> None:
    conn = db()
    conn.execute(
        "INSERT INTO agent_state(key,value) VALUES (?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
    conn.commit()


def _days_since(iso: str) -> float:
    try:
        return (datetime.now() - datetime.fromisoformat(str(iso))).total_seconds() / 86400
    except Exception:  # noqa: BLE001
        return 0.0


def _track_insert(kind: str, number: str, chat_id: str, messenger: str, task_id) -> None:
    if not number:
        return
    conn = db()
    conn.execute(
        """INSERT OR IGNORE INTO ticket_tracking
           (ticket_kind, number, chat_id, messenger, task_id, created_at, updated_at)
           VALUES (?,?,?,?,?,?,?)""",
        (kind, str(number), chat_id or "", messenger or "", task_id if task_id else None,
         now_iso(), now_iso()))
    conn.commit()


_TERMINAL_WORDS = ("выполн", "отмен", "закрыт", "отклон", "поставлен", "выдан", "доставлен")


def check_ticket_statuses() -> dict:
    """Следит за статусами созданных заявок (CR/PR), пишет в чат при изменении."""
    cfg = load_config()
    ok, reason = dispatcher.enabled(cfg)
    if not ok:
        return {"ok": False, "error": reason}
    conn = db()
    rows = conn.execute("SELECT * FROM ticket_tracking WHERE closed=0").fetchall()
    if not rows:
        return {"checked": 0, "changed": 0}
    changed = 0
    for kind, fetch in (("cartridge", dispatcher.list_cartridge_requests),
                        ("procurement", dispatcher.list_procurement_requests),
                        ("repair", dispatcher.list_repair_requests)):
        current = [r for r in rows if r["ticket_kind"] == kind]
        if not current:
            continue
        try:
            items = fetch(cfg)
        except Exception as exc:  # noqa: BLE001
            print(f"[tracking] {kind} недоступен: {exc}")
            continue
        by_number = {str(i.get("requestNumber") or ""): i for i in items}
        for r in current:
            item = by_number.get(r["number"])
            if not item:
                continue
            if kind == "repair":
                status_name = str(item.get("stageName") or item.get("stage") or "")
            else:
                status_name = str(item.get("statusName") or item.get("status") or "")
            if not status_name or status_name == (r["last_status_name"] or ""):
                continue
            prev = r["last_status_name"] or ""
            conn.execute(
                "UPDATE ticket_tracking SET last_status_name=?, last_status=?, updated_at=? WHERE id=?",
                (status_name, str(item.get("status") or ""), now_iso(), r["id"]))
            changed += 1
            if prev and r["chat_id"] and r["messenger"]:
                try:
                    _send_to_bridge(cfg, r["messenger"], r["chat_id"],
                                    f"Статус заявки {r['number']}: {status_name}.")
                except Exception as exc:  # noqa: BLE001
                    print(f"[tracking] не удалось написать в чат: {exc}")
            if item.get("isClosed") or any(w in status_name.lower() for w in _TERMINAL_WORDS):
                conn.execute("UPDATE ticket_tracking SET closed=1 WHERE id=?", (r["id"],))
            # напоминание владельцу: закупка висит на согласовании > 24 ч
            if kind == "procurement" and "согласован" in status_name.lower() \
                    and not r["reminded_at"] and _days_since(r["created_at"]) >= 1:
                _notify_owner(
                    f"Asist24: закупка {r['number']} висит на согласовании больше суток. "
                    f"Проверьте, пожалуйста: https://itsm.dana-medical.ru/ProcurementRequests")
                conn.execute("UPDATE ticket_tracking SET reminded_at=? WHERE id=?", (now_iso(), r["id"]))
        conn.commit()
    if changed:
        print(f"[tracking] статусы изменились: {changed}")
    return {"checked": len(rows), "changed": changed}


def _owner_daily_digest(cfg: dict) -> str:
    conn = db()
    today = date.today().isoformat()
    messages = conn.execute(
        "SELECT COUNT(*) AS n FROM messages WHERE substr(created_at,1,10)=?", (today,)).fetchone()["n"]
    tasks = conn.execute(
        "SELECT COUNT(*) AS n FROM tasks WHERE substr(created_at,1,10)=?", (today,)).fetchone()["n"]
    dialogs = conn.execute(
        "SELECT COUNT(*) AS n FROM dialogs WHERE substr(created_at,1,10)=?", (today,)).fetchone()["n"]
    tickets = conn.execute(
        "SELECT COUNT(*) AS n FROM ticket_tracking WHERE substr(created_at,1,10)=?", (today,)).fetchone()["n"]
    open_tasks = conn.execute("SELECT COUNT(*) AS n FROM tasks WHERE done=0").fetchone()["n"]
    open_escal = conn.execute("SELECT COUNT(*) AS n FROM escalations WHERE status='open'").fetchone()["n"]
    text = (f"Asist24 — сводка за {today}\n"
            f"Сообщений за день: {messages}; задач создано: {tasks}; вопросов задано: {dialogs}; "
            f"заявок в ITSM: {tickets}.\n"
            f"Открытых задач: {open_tasks}; ждут вашего решения (эскалации): {open_escal}.")
    if open_escal:
        for r in conn.execute("SELECT id, chat_id, substr(reason,1,160) AS r FROM escalations WHERE status='open' LIMIT 5"):
            text += f"\n• #{r['id']} ({r['chat_id']}): {r['r']}"
    return text


def proactive_tick() -> dict:
    """Проактивность: напоминания по вопросам, низкий остаток, дневная сводка владельцу."""
    cfg = load_config()
    conn = db()
    out = {"reminders": 0, "stock_alert": False, "digest": False}
    today = date.today().isoformat()

    # 1) Напоминания по вопросам, на которые не ответили 2+ дня; закрываем через 5 дней
    try:
        rows = conn.execute(
            "SELECT id, messenger, chat_id, question, created_at FROM dialogs WHERE status='pending'").fetchall()
        for r in rows:
            age = _days_since(r["created_at"])
            if age >= 5:
                conn.execute("UPDATE dialogs SET status='expired' WHERE id=?", (r["id"],))
                continue
            if age >= 2 and _state_get(f"dialog_reminded:{r['id']}") != "1":
                try:
                    _send_to_bridge(cfg, r["messenger"], r["chat_id"],
                                    "Здравствуйте! Напоминаю про мой вопрос: " + (r["question"] or "")[:500])
                    _state_set(f"dialog_reminded:{r['id']}", "1")
                    out["reminders"] += 1
                except Exception as exc:  # noqa: BLE001
                    print(f"[proactive] напоминание не отправлено: {exc}")
        conn.commit()
    except Exception as exc:  # noqa: BLE001
        print(f"[proactive] dialogs: {exc}")

    # 2) Низкий остаток на складе — раз в день владельцу
    if _state_get("last_stock_alert") != today:
        try:
            refs = dispatcher.references(cfg)
            low = [c for c in refs.get("cartridges", []) if c.get("isLowStock")]
            if low:
                lines = [f"Asist24: низкий остаток картриджей ({len(low)} моделей):"]
                for c in low[:15]:
                    lines.append(f"• {c.get('modelName')} — {c.get('inStock', 0)} шт (мин. {c.get('minimumThreshold', '—')})")
                if len(low) > 15:
                    lines.append(f"…и ещё {len(low) - 15}")
                lines.append("Могу оформить закупку — скажите, какие модели и сколько.")
                _notify_owner("\n".join(lines))
                out["stock_alert"] = True
            _state_set("last_stock_alert", today)
        except Exception as exc:  # noqa: BLE001
            print(f"[proactive] stock: {exc}")

    # 3) Дневная сводка владельцу
    if _state_get("last_daily_digest") != today:
        try:
            _notify_owner(_owner_daily_digest(cfg))
            _state_set("last_daily_digest", today)
            out["digest"] = True
        except Exception as exc:  # noqa: BLE001
            print(f"[proactive] digest: {exc}")

    if out["reminders"] or out["stock_alert"] or out["digest"]:
        print(f"[proactive] {out}")
    return out


def tool_remember(payload: dict) -> dict:
    """Запомнить устойчивый факт (не привязывая сотрудника к отделу)."""
    key = str(payload.get("key") or "").strip()[:200]
    value = str(payload.get("value") or "").strip()[:1000]
    if not key or not value:
        raise ValueError("нужны key и value")
    conn = db()
    row = conn.execute("SELECT id FROM memories WHERE key=?", (key,)).fetchone()
    if row:
        conn.execute("UPDATE memories SET value=?, updated_at=? WHERE id=?", (value, now_iso(), row["id"]))
    else:
        conn.execute("INSERT INTO memories (key, value, source, created_at, updated_at) VALUES (?,?,?,?,?)",
                     (key, value, str(payload.get("source") or "agent"), now_iso(), now_iso()))
    conn.commit()
    print(f"[memory] remember: {key}")
    return {"key": key, "value": value}


def tool_recall(payload: dict) -> dict:
    query = str(payload.get("query") or "").strip()
    conn = db()
    if query:
        like = f"%{query}%"
        rows = conn.execute("SELECT key, value, updated_at FROM memories WHERE key LIKE ? OR value LIKE ? ORDER BY updated_at DESC LIMIT 20", (like, like)).fetchall()
    else:
        rows = conn.execute("SELECT key, value, updated_at FROM memories ORDER BY updated_at DESC LIMIT 20").fetchall()
    return {"query": query, "items": [dict(r) for r in rows]}






def tool_move_equipment(payload: dict) -> dict:
    """Перемещение техники в другой отдел/кабинет (акт создаётся в ITSM)."""
    cfg = load_config()
    ok, reason = dispatcher.enabled(cfg)
    if not ok:
        raise ValueError(reason)

    equipment_id = payload.get("equipment_id")
    model = str(payload.get("model") or payload.get("equipment") or "").strip()
    from_department = str(payload.get("department") or "").strip()
    from_room = str(payload.get("room") or "").strip()
    to_department = str(payload.get("to_department") or "").strip()
    to_room = str(payload.get("to_room") or payload.get("target_room") or "").strip()
    comment = str(payload.get("comment") or payload.get("reason") or "").strip()

    if not to_department:
        raise ValueError("не указан отдел назначения (to_department)")
    if not to_room:
        raise ValueError("не указан кабинет назначения (to_room)")
    target_id = dispatcher.find_department(cfg, to_department)
    if not target_id:
        names = ", ".join(str(d.get("name")) for d in dispatcher.references(cfg).get("departments", []))
        raise ValueError(f"отдел назначения «{to_department}» не найден. Доступные отделы: {names}")
    to_room = dispatcher.checked_room(cfg, target_id, to_room)

    eq = None
    if equipment_id:
        try:
            eq = next((e for e in dispatcher.equipment_list(cfg) if int(e.get("id") or 0) == int(equipment_id)), None)
        except dispatcher.DispatcherError as exc:
            raise ValueError(str(exc)) from exc
        if not eq:
            raise ValueError(f"техника с id {equipment_id} не найдена в реестре")
    else:
        if not model:
            raise ValueError("укажите модель техники (model) или equipment_id")
        try:
            items = dispatcher.equipment_list(cfg)
        except dispatcher.DispatcherError as exc:
            raise ValueError(str(exc)) from exc
        def nrm(v): return "".join(ch for ch in str(v or "").lower() if ch.isalnum())
        cand = [e for e in items if nrm(model) and (nrm(model) in nrm(e.get("model")) or nrm(e.get("model")) in nrm(model))]
        if from_department:
            fd = dispatcher.find_department(cfg, from_department)
            if fd:
                cand = [e for e in cand if int(e.get("departmentId") or 0) == int(fd)]
        if from_room:
            cand = [e for e in cand if nrm(e.get("room")) == nrm(from_room)]
        if not cand:
            raise ValueError(f"техника «{model}» не найдена в реестре" + (f" (отдел {from_department}, кабинет {from_room})" if from_department or from_room else ""))
        if len(cand) > 1:
            lines = "; ".join(f"id {e.get('id')}: {e.get('model')}, {e.get('room')}, отдел {(e.get('departmentName') or e.get('departmentId'))}" for e in cand[:10])
            raise ValueError(f"нашлось несколько единиц техники — уточните инвентарный номер или кабинет: {lines}")
        eq = cand[0]

    if int(eq.get("departmentId") or 0) == int(target_id) and str(eq.get("room") or "") == to_room:
        raise ValueError("техника уже находится в этом отделе и кабинете")

    try:
        result = dispatcher.move_equipment(cfg, int(eq["id"]), int(target_id), to_room, comment=comment)
    except dispatcher.DispatcherError as exc:
        raise ValueError(str(exc)) from exc

    print(f"[tool] move_equipment #{eq['id']} -> {to_department}, {to_room}, act {result.get('actNumber')}")
    return {"equipment_id": eq.get("id"), "model": eq.get("model"), "act_number": result.get("actNumber"),
            "from_department": eq.get("departmentName") or eq.get("departmentId"), "from_room": eq.get("room"),
            "to_department": result.get("toDepartmentName") or to_department, "to_room": result.get("toRoom") or to_room,
            "moved_ids": result.get("movedIds") or [], "comment": comment}




def _case_stage(ctx: dict) -> str:
    """Вычисляемая стадия кейса по данным чата (state machine-каркас для автоконтекста)."""
    dialogs = ctx.get("dialogs") or []
    tickets = ctx.get("tickets") or []
    esc = ctx.get("escalations") or []
    if any(d.get("status") == "pending" for d in dialogs):
        return "ждём ответа на уточнение"
    if any(d.get("status") == "answered" for d in dialogs):
        return "получен ответ — обработать"
    open_t = [t for t in tickets if not t.get("closed")]
    if open_t:
        return "заявка в работе: " + ", ".join(
            f"{t.get('number')} ({t.get('last_status_name') or '—'})" for t in open_t[:3])
    if any(str(e.get("status")) in ("open", "pending", "new") for e in esc):
        return "эскалация (ждём устранения)"
    return "нет активного кейса"


def tool_context_digest(payload: dict | None = None) -> dict:
    """Автошапка активных обращений для промта (без вызова LLM)."""
    payload = payload or {}
    conn = db()
    chats = []
    # Сначала чаты с неразобранными сообщениями (диалога по ним может ещё не быть) —
    # иначе агент видит сообщение без контекста (инцидент 23.12, 216320457064555@lid).
    for r in conn.execute(
            """SELECT source AS messenger, subject FROM messages
               WHERE analyzed = 0 AND source IN ('whatsapp','telegram')
               ORDER BY id DESC LIMIT 30""").fetchall():
        subj = str(r["subject"] or "")
        if ": " not in subj:
            continue
        key = (r["messenger"], subj.split(": ", 1)[1])
        if key not in chats:
            chats.append(key)
        if len(chats) >= 5:
            break
    rows = conn.execute("SELECT messenger, chat_id FROM dialogs ORDER BY id DESC LIMIT 60").fetchall()
    for r in rows:
        key = (r["messenger"], r["chat_id"])
        if key not in chats:
            chats.append(key)
        if len(chats) >= 5:
            break
    if not chats:
        return {"text": "АВТОКОНТЕКСТ: активных обращений нет.", "chats": 0}
    parts = [
        "АВТОКОНТЕКСТ ОБРАЩЕНИЙ (автоматически, " + now_iso()[:16].replace("T", " ") + "; свежие данные из БД).",
        "Это текущее состояние — не задавай уже заданные вопросы. Детали — get_chat_context.",
        "",
    ]
    for messenger, chat_id in chats:
        try:
            ctx = tool_get_chat_context({"chat_id": chat_id, "messenger": messenger, "limit": 25, "days": 2})
        except Exception:  # noqa: BLE001
            continue
        head = f"— {messenger} {chat_id}"
        if ctx.get("person"):
            head += f" ({ctx['person']})"
        parts.append(head)
        parts.append("   СТАДИЯ: " + _case_stage(ctx))
        for d in (ctx.get("dialogs") or [])[:4]:
            q = (d.get("question") or "").replace("\n", " ")[:180]
            a = (d.get("answer") or "").replace("\n", " ")[:120] or "—"
            parts.append(f"   диалог #{d['id']} [{d['status']}]: В: {q} | О: {a}")
        msgs = list(reversed((ctx.get("messages") or [])[:25]))
        if msgs:
            parts.append("   переписка за 2 дня (старые→новые):")
            for m in msgs:
                who = str(m.get("sender_name") or "").replace("\n", " ")[:30]
                parts.append("    " + str(m.get("ts") or "")[:16].replace("T", " ") + " " + who + ": "
                             + (m.get("body") or "").replace("\n", " ")[:220])
        for t in (ctx.get("tasks") or [])[:5]:
            parts.append(f"   задача #{t['id']}{' (готова)' if t.get('done') else ''}: {(t.get('text') or '')[:120]}")
        for t in (ctx.get("tickets") or [])[:5]:
            parts.append(f"   заявка {t.get('number')} [{t.get('last_status_name') or 'новая'}]")
        for e in (ctx.get("escalations") or [])[:2]:
            parts.append(f"   эскалация #{e['id']} [{e.get('status')}]: {(e.get('reason') or '')[:100]}")
        parts.append("")
    text = "\n".join(parts).strip()
    if len(text) > 14000:
        text = text[:14000] + "\n…(сокращено)"
    return {"text": text, "chats": len(chats)}



# ======== Гибридный RAG: история ITSM (FTS5) ========

ITSM_WEB = "https://itsm.dana-medical.ru"
HISTORY_SYNC_INTERVAL = 600


def _itsm_doc_url(kind: str, item_id) -> str:
    path = {"cartridge": "CartridgeRequests", "repair": "RepairRequests",
            "procurement": "ProcurementRequests", "equipment": "Equipment"}.get(kind, "")
    return f"{ITSM_WEB}/{path}/Details/{item_id}" if path and item_id else ""


def _make_doc(kind, doc_key, number, title, body, **kw):
    return {"doc_key": doc_key, "kind": kind, "number": str(number or ""),
            "title": (title or "")[:300], "body": (body or "")[:5000], **kw}


def _history_docs_from_api(cfg: dict) -> tuple:
    """Собирает документы истории из доступных API ITSM. Возвращает (docs, errors, kinds)."""
    docs = []
    errors = []
    kinds = {}
    try:
        for it in dispatcher.list_cartridge_requests(cfg):
            num = it.get("requestNumber") or ""
            body = " | ".join(str(x) for x in (
                it.get("description"), "принтер: " + str(it.get("printerModel") or ""),
                "картридж: " + str(it.get("cartridgeModelName") or ""),
                "отдел: " + str(it.get("departmentName") or ""), "кабинет: " + str(it.get("room") or ""),
                "тип: " + str(it.get("issueTypeName") or ""), "приоритет: " + str(it.get("priorityName") or ""),
                "автор: " + str(it.get("userName") or ""), "статус: " + str(it.get("statusName") or ""),
            ) if x and str(x).strip())
            docs.append(_make_doc("cartridge", f"cartridge:{num or it.get('id')}", num,
                                  f"Заявка на картридж {num} — {it.get('room') or ''} — {it.get('cartridgeModelName') or ''}",
                                  body, department_id=it.get("departmentId"), equipment_id=it.get("printerId"),
                                  equipment_title=it.get("printerModel"), document_date=str(it.get("createdAt") or "")[:19],
                                  status=str(it.get("statusName") or ""), url=_itsm_doc_url("cartridge", it.get("id"))))
        kinds["cartridge"] = sum(1 for d in docs if d["kind"] == "cartridge")
    except Exception as exc:  # noqa: BLE001
        errors.append(f"cartridge: {exc}")
    try:
        n0 = len(docs)
        for it in dispatcher.list_repair_requests(cfg):
            num = it.get("requestNumber") or ""
            body = " | ".join(str(x) for x in (
                it.get("faultDescription"), "техника: " + str(it.get("equipmentTitle") or ""),
                it.get("inventoryNumber"), "отдел: " + str(it.get("departmentName") or ""),
                "кабинет: " + str(it.get("room") or ""), "тип: " + str(it.get("requestTypeName") or ""),
                "стадия: " + str(it.get("stageName") or ""), "диагностика: " + str(it.get("diagnosticResult") or ""),
                "сервис: " + str(it.get("serviceCenterInfo") or ""), "отчёт: " + str(it.get("completionReport") or ""),
                "приоритет: " + str(it.get("priorityName") or ""),
            ) if x and str(x).strip())
            docs.append(_make_doc("repair", f"repair:{num or it.get('id')}", num,
                                  f"Ремонт {num} — {it.get('equipmentTitle') or ''} — {it.get('room') or ''}",
                                  body, department_id=it.get("departmentId"), equipment_id=it.get("equipmentId"),
                                  equipment_title=it.get("equipmentTitle"), document_date=str(it.get("createdAt") or "")[:19],
                                  status=str(it.get("stageName") or ""), url=_itsm_doc_url("repair", it.get("id"))))
        kinds["repair"] = len(docs) - n0
    except Exception as exc:  # noqa: BLE001
        errors.append(f"repair: {exc}")
    try:
        n0 = len(docs)
        for it in dispatcher.list_procurement_requests(cfg):
            num = it.get("requestNumber") or ""
            body = " | ".join(str(x) for x in (
                it.get("itemTitle"), it.get("justification"), it.get("specifications"),
                "отдел: " + str(it.get("departmentName") or ""), "статус: " + str(it.get("statusName") or ""),
                "кол-во: " + str(it.get("quantity") or ""),
            ) if x and str(x).strip())
            docs.append(_make_doc("procurement", f"procurement:{num or it.get('id')}", num,
                                  f"Закупка {num} — {it.get('itemTitle') or ''}",
                                  body, department_id=it.get("departmentId"), equipment_id=None,
                                  equipment_title=it.get("itemTitle"), document_date=str(it.get("createdAt") or "")[:19],
                                  status=str(it.get("statusName") or ""), url=_itsm_doc_url("procurement", it.get("id"))))
        kinds["procurement"] = len(docs) - n0
    except Exception as exc:  # noqa: BLE001
        errors.append(f"procurement: {exc}")
    try:
        n0 = len(docs)
        refs = dispatcher.references(cfg)
        depts = {int(d.get("id") or 0): d.get("name") for d in refs.get("departments", [])}
        for e in dispatcher.equipment_list(cfg):
            dept = depts.get(int(e.get("departmentId") or 0), "")
            body = " | ".join(str(x) for x in (
                e.get("model"), e.get("categoryName"), "инв. номер: " + str(e.get("inventoryNumber") or ""),
                "отдел: " + str(dept), "кабинет: " + str(e.get("room") or ""),
                "открытый ремонт" if e.get("hasOpenRepair") else "",
            ) if x and str(x).strip())
            docs.append(_make_doc("equipment", f"equipment:{e.get('id')}", e.get("inventoryNumber") or "",
                                  f"Техника: {e.get('model')} — {e.get('room') or ''} — {dept}",
                                  body, department_id=e.get("departmentId"), equipment_id=e.get("id"),
                                  equipment_title=e.get("model"), document_date="", status="",
                                  url=_itsm_doc_url("equipment", e.get("id"))))
        kinds["equipment"] = len(docs) - n0
    except Exception as exc:  # noqa: BLE001
        errors.append(f"equipment: {exc}")
    try:
        n0 = len(docs)
        events = dispatcher.list_equipment_events(cfg)
        for ev in events:
            eid = ev.get("equipmentId")
            body = " | ".join(str(x) for x in (
                ev.get("typeName"), "техника: " + str(ev.get("model") or ev.get("equipmentTitle") or ""),
                "инв. номер: " + str(ev.get("inventoryNumber") or ""),
                "из: " + str(ev.get("fromDepartmentName") or "") + " каб. " + str(ev.get("fromRoom") or ""),
                "в: " + str(ev.get("toDepartmentName") or "") + " каб. " + str(ev.get("toRoom") or ""),
                "акт: " + str(ev.get("documentNumber") or ""), ev.get("comment") or "",
                ev.get("userName") or "",
            ) if x and str(x).strip())
            docs.append(_make_doc("event", f"event:{ev.get('id')}", ev.get("documentNumber") or "",
                                  f"Событие техники: {ev.get('typeName') or ''} — {ev.get('model') or ''} — {ev.get('toRoom') or ''}",
                                  body, department_id=ev.get("toDepartmentId") or ev.get("fromDepartmentId"),
                                  equipment_id=eid, equipment_title=ev.get("model"), document_date=str(ev.get("timestamp") or "")[:19],
                                  status=str(ev.get("typeName") or ""), url=_itsm_doc_url("equipment", eid)))
        kinds["event"] = len(docs) - n0
    except Exception as exc:  # noqa: BLE001
        if "404" not in str(exc):
            errors.append(f"events: {exc}")
    return docs, errors, kinds


def sync_itsm_history(force: bool = False) -> dict:
    """Синхронизирует историю ITSM в локальные itsm_docs + FTS5 (не чаще раза в 10 мин)."""
    cfg = load_config()
    ok, reason = dispatcher.enabled(cfg)
    if not ok:
        return {"ok": False, "error": reason}
    now = time.time()
    try:
        last = float(_state_get("itsm_history_synced_at") or 0)
    except ValueError:
        last = 0.0
    if not force and now - last < HISTORY_SYNC_INTERVAL:
        return {"skipped": True, "ago": int(now - last)}
    docs, errors, kinds = _history_docs_from_api(cfg)
    conn = db()
    conn.execute("DELETE FROM itsm_docs")
    conn.execute("DELETE FROM itsm_fts")
    stamp = now_iso()
    for d in docs:
        conn.execute(
            """INSERT OR REPLACE INTO itsm_docs (doc_key, kind, number, title, body, department_id,
                   equipment_id, equipment_title, document_date, status, url, synced_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (d["doc_key"], d["kind"], d.get("number", ""), d.get("title", ""), d.get("body", ""),
             d.get("department_id"), d.get("equipment_id"), d.get("equipment_title"),
             d.get("document_date", ""), d.get("status", ""), d.get("url", ""), stamp))
        conn.execute("INSERT INTO itsm_fts (doc_key, title, body) VALUES (?,?,?)",
                     (d["doc_key"], d.get("title", ""), d.get("body", "")))
    conn.commit()
    _state_set("itsm_history_synced_at", str(int(now)))
    print(f"[history] synced docs={len(docs)} kinds={kinds} errors={errors}")
    return {"docs": len(docs), "kinds": kinds, "errors": errors}


def _history_fts_query(tokens: list) -> str:
    """FTS5-запрос: точные слова + усечённые префиксы (грубая морфология: жалобы→жалоб*, принтер→принт*)."""
    parts = set()
    for t in tokens:
        parts.add('"' + t + '"')
        if len(t) >= 5:
            parts.add('"' + t[:-1] + '"*')
        if len(t) >= 7:
            parts.add('"' + t[:-2] + '"*')
    return " OR ".join(sorted(parts))


def tool_search_itsm_history(payload: dict) -> dict:
    """Поиск по истории ITSM: FTS5 (префиксы под морфологию) + LIKE-fallback по подстроке."""
    query = str(payload.get("query") or "").strip()
    if not query:
        raise ValueError("query обязателен")
    limit = int(payload.get("limit") or 5)
    kind = str(payload.get("kind") or "").strip()
    conn = db()
    toks = re.findall(r"[0-9a-zа-яё]+", query.lower())
    toks = [t for t in toks if len(t) >= 2][:12] or toks[:12]
    if not toks:
        return {"query": query, "count": 0, "results": []}
    match = _history_fts_query(toks)
    sql = """SELECT d.doc_key, d.kind, d.number, d.title, d.body, d.document_date, d.status, d.url,
                    d.equipment_id, d.equipment_title,
                    snippet(itsm_fts, 2, '[', ']', '…', 12) AS snip
             FROM itsm_fts JOIN itsm_docs d ON d.doc_key = itsm_fts.doc_key
             WHERE itsm_fts MATCH ?"""
    args = [match]
    if kind:
        sql += " AND d.kind = ?"
        args.append(kind)
    sql += " ORDER BY bm25(itsm_fts) LIMIT ?"
    args.append(max(1, min(limit, 20)))
    try:
        rows = conn.execute(sql, args).fetchall()
    except sqlite3.OperationalError as exc:
        print(f"[history] fts error: {exc}")
        rows = []
    results = [{"kind": r["kind"], "number": r["number"], "title": r["title"],
                "date": r["document_date"], "status": r["status"], "url": r["url"],
                "snippet": (r["snip"] or r["body"] or "")[:500],
                "equipment_id": r["equipment_id"], "equipment": r["equipment_title"]}
               for r in rows]
    if not results:
        # fallback: подстрока в любом месте слова (например «1102» → «P1102», «лазер» → «ЛазерJet»)
        clauses = " OR ".join("(d.title LIKE ? OR d.body LIKE ?)" for _ in toks)
        sql2 = ("SELECT d.kind, d.number, d.title, d.body, d.document_date, d.status, d.url, "
                "d.equipment_id, d.equipment_title FROM itsm_docs d WHERE (" + clauses + ")")
        args2 = []
        for t in toks:
            args2 += ["%" + t + "%", "%" + t + "%"]
        if kind:
            sql2 += " AND d.kind = ?"
            args2.append(kind)
        sql2 += " LIMIT ?"
        args2.append(max(1, min(limit, 20)))
        try:
            rows2 = conn.execute(sql2, args2).fetchall()
        except sqlite3.OperationalError as exc:
            print(f"[history] like error: {exc}")
            rows2 = []
        results = [{"kind": r["kind"], "number": r["number"], "title": r["title"],
                    "date": r["document_date"], "status": r["status"], "url": r["url"],
                    "snippet": (r["body"] or "")[:500],
                    "equipment_id": r["equipment_id"], "equipment": r["equipment_title"]}
                   for r in rows2]
        if results:
            print(f"[history] search '{query}' -> LIKE fallback {len(results)}")
    print(f"[history] search '{query}' -> {len(results)}")
    return {"query": query, "count": len(results), "results": results}





# ======== Веб-поиск (DuckDuckGo Lite) для вопросов о ценах ========

WEB_PRICE_DOMAINS = (
    ("DNS", "dns-shop.ru"),
    ("Яндекс Маркет", "market.yandex.ru"),
    ("Авито", "avito.ru"),
    ("Ozon", "ozon.ru"),
    ("Wildberries", "wildberries.ru"),
)
_WEB_CACHE = {}


def _web_store(url: str) -> str:
    """Название магазина, если домен в белом списке, иначе пустая строка."""
    from urllib.parse import urlparse
    host = (urlparse(url).hostname or "").lower()
    for name, dom in WEB_PRICE_DOMAINS:
        if host == dom or host.endswith("." + dom):
            return name
    return ""


def _parse_ddg_lite(page: str, limit: int = 5) -> list:
    """Разбирает HTML lite.duckduckgo.com в список {title, url, snippet}."""
    import html as _html
    from urllib.parse import parse_qs, urlparse
    anchors = re.findall(r"<a\b[^>]*class='result-link'[^>]*>.*?</a>", page, flags=re.S)
    snips = re.findall(r"<td class='result-snippet'>(.*?)</td>", page, flags=re.S)
    out = []
    for i, a in enumerate(anchors[:limit]):
        hm = re.search(r'href="([^"]+)"', a)
        if not hm:
            continue
        href = _html.unescape(hm.group(1))
        if href.startswith("//"):
            href = "https:" + href
        if "uddg=" in href:
            try:
                values = parse_qs(urlparse(href).query).get("uddg") or []
                if values:
                    href = values[0]
            except Exception:  # noqa: BLE001
                pass
        title = _html.unescape(re.sub(r"<[^>]+>", " ", a))
        title = re.sub(r"\s+", " ", title).strip()
        snippet = ""
        if i < len(snips):
            snippet = _html.unescape(re.sub(r"<[^>]+>", " ", snips[i]))
            snippet = re.sub(r"\s+", " ", snippet).strip()
        out.append({"title": title[:240], "url": href[:500], "snippet": snippet[:500]})
    return out


def _json_object_at(text: str, start: int):
    """Возвращает сбалансированный JSON-объект, начинающийся с text[start] == '{'."""
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return text[start:i + 1]
    return None


def _parse_yandex_market(page: str, limit: int = 5) -> list:
    """Достаёт оферты (title, price) из HTML Яндекс Маркета (data-zone-data)."""
    import html as _html
    import json as _json
    decoded = _html.unescape(page)
    out = []
    seen = set()
    for m in re.finditer(r'data-zone-data="\{', decoded):
        chunk = _json_object_at(decoded, m.end() - 1)
        if not chunk:
            continue
        try:
            d = _json.loads(chunk)
        except Exception:  # noqa: BLE001
            continue
        if d.get("type") != "offer":
            continue
        title = str(d.get("title") or "").strip()
        price = d.get("price")
        model_id = d.get("modelId")
        if not title or price in (None, "") or not model_id:
            continue
        url = f"https://market.yandex.ru/product/{model_id}"
        if url in seen:
            continue
        seen.add(url)
        out.append({"title": title[:240], "url": url,
                    "snippet": f"цена {price} ₽ · Яндекс Маркет"})
        if len(out) >= limit:
            break
    return out


def _ddg_search(query: str, limit: int = 10) -> list:
    """DuckDuckGo Lite; бросает RuntimeError, если антибот/ошибка."""
    url = "https://lite.duckduckgo.com/lite/?q=" + quote(query) + "&kl=ru-ru"
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/120 Safari/537.36",
        "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        page = resp.read().decode("utf-8", "replace")
    low = page.lower()
    if "anomaly-modal" in low or "challenge" in low:
        raise RuntimeError("DuckDuckGo просит капчу (антибот)")
    return _parse_ddg_lite(page, limit)


def _yandex_market_search(query: str, limit: int = 5) -> list:
    url = "https://market.yandex.ru/search?text=" + quote(query)
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/120 Safari/537.36",
        "Accept-Language": "ru-RU,ru;q=0.9"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        page = resp.read().decode("utf-8", "replace")
    return _parse_yandex_market(page, limit)


def _web_price_value(text: str):
    """Число цены из текста: «цена 440 ₽», «от 669 рублей» → 440 / 669."""
    m = re.search(r"(\d[\d\s\u00a0]{1,10})\s*(?:₽|руб)", text or "", flags=re.IGNORECASE)
    if not m:
        return None
    digits = re.sub(r"\D", "", m.group(1))
    return int(digits) if digits else None


def tool_web_search(payload: dict) -> dict:
    """Поиск цен ТОЛЬКО по 5 магазинам: DNS, Яндекс Маркет, Авито, Ozon, Wildberries.

    DDG Lite → фильтр по белому списку; при антиботе/пусто → Яндекс Маркет напрямую.
    """
    query = str(payload.get("query") or "").strip()
    if not query:
        raise ValueError("query обязателен")
    limit = max(1, min(int(payload.get("limit") or 5), 10))
    cache_key = query.lower()
    now = time.time()
    hit = _WEB_CACHE.get(cache_key)
    errors = []
    results = []
    if hit and now - hit[0] < 1800:
        results = hit[1]
    else:
        sites = " OR ".join("site:" + dom for _, dom in WEB_PRICE_DOMAINS)
        for qq in (f"{query} ({sites})", query):
            try:
                raw = _ddg_search(qq, 20)
            except Exception as exc:  # noqa: BLE001
                errors.append(str(exc)[:120])
                continue
            results = [r for r in raw if _web_store(r.get("url", ""))]
            if results:
                break
        if not results:
            try:
                results = _yandex_market_search(query, limit)
            except Exception as exc:  # noqa: BLE001
                errors.append("Яндекс Маркет: " + str(exc)[:120])
        clean = []
        seen = set()
        for r in results:
            u = r.get("url", "")
            if u in seen:
                continue
            seen.add(u)
            r = dict(r)
            r["store"] = _web_store(u)
            clean.append(r)
        results = clean[:limit]
        if results:
            _WEB_CACHE[cache_key] = (now, results)
        if errors:
            print(f"[web] ошибки: {errors}")
    for r in results:
        r.setdefault("store", _web_store(r.get("url", "")))
        if not isinstance(r.get("price"), (int, float)):
            value = _web_price_value(r.get("snippet") or "")
            if value is not None:
                r["price"] = value
    priced = sorted([r for r in results if isinstance(r.get("price"), (int, float))],
                    key=lambda x: x["price"])
    best = priced[0] if priced else (results[0] if results else None)
    print(f"[web] search '{query}' -> {len(results)} (5 магазинов), best: "
          f"{(best or {}).get('price')} {(best or {}).get('store')}")
    return {"query": query, "count": len(results), "results": results, "best": best,
            "restricted_to": [name for name, _ in WEB_PRICE_DOMAINS]}


def main():
    parser = argparse.ArgumentParser(description="Локальный сервер мобильного ассистента")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--demo", action="store_true", help="добавить демо-письма")
    args = parser.parse_args()

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    init_db()
    apply_llm_env(load_config())
    if args.demo:
        added = seed_demo()
        print(f"Демо-писем добавлено: {added}")

    stop = threading.Event()
    threading.Thread(target=scheduler_loop, args=(stop,), daemon=True).start()

    httpd = ThreadingHTTPServer((args.host, args.port), Handler)
    httpd.daemon_threads = True
    print()
    print("  Ассистент запущен")
    print(f"  Локально:  http://127.0.0.1:{args.port}")
    for ip in lan_ips():
        print(f"  Телефон:   http://{ip}:{args.port}")
    print(f"  База:      {DB_FILE}")
    print("  Остановка: Ctrl+C")
    print()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nОстановлено.")
    finally:
        stop.set()
        httpd.server_close()


if __name__ == "__main__":
    main()
