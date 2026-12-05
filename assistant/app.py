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
from urllib.parse import parse_qs, unquote, urlparse

BASE = Path(__file__).resolve().parent
ROOT = BASE.parent
STATIC = BASE / "static"
DATA = BASE / "data"
CONFIG_FILE = DATA / "config.json"       # в облаке живёт в volume
LEGACY_CONFIG = BASE / "config.json"     # старый путь, для локального запуска
DB_FILE = DATA / "assistant.db"

sys.path.insert(0, str(ROOT))
import mail_fetch as mf  # noqa: E402
from analyze import analyze_message, provider_status  # noqa: E402

PRIORITY_ORDER = {"high": 0, "medium": 1, "normal": 2, "low": 3}

DEFAULT_CONFIG = {
    "login": "",
    "password": "",
    "sender": "rcrmzrd@mail.ru",
    "folders": "INBOX",
    "limit": 20,
    "digest_time": "09:00",
    "last_digest_date": "",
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
    conn.commit()


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


# --------------------------------------------------------------------------
# mail collection
# --------------------------------------------------------------------------
def collect_mail(cfg: dict) -> dict:
    """Читает письма по IMAP и складывает новые в базу. Возвращает статистику."""
    if not cfg.get("login") or not cfg.get("password"):
        raise RuntimeError("Не заданы логин и пароль приложения в настройках.")

    stats = {"fetched": 0, "new": 0, "folders": []}
    imap = mf.imap_connect("imap.yandex.ru", 993, cfg["login"], cfg["password"])
    try:
        for folder in [f.strip() for f in str(cfg.get("folders") or "INBOX").split(",") if f.strip()]:
            box = mf.imap_utf7_encode(folder)
            typ, _ = imap.select(box, readonly=True)
            if typ != "OK":
                stats["folders"].append({"folder": folder, "error": "нет доступа"})
                continue
            uids = mf.imap_search(imap, cfg["sender"], None)
            uids = uids[-int(cfg.get("limit") or 20):]
            added = 0
            for uid in uids:
                raw = mf.fetch_raw(imap, uid)
                if raw is None:
                    continue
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


def analyze_pending(limit: int = 40) -> int:
    conn = db()
    rows = conn.execute(
        "SELECT * FROM messages WHERE analyzed = 0 ORDER BY ts DESC LIMIT ?", (limit,)
    ).fetchall()
    done = 0
    for row in rows:
        try:
            result = analyze_message(row["subject"], row["sender"], row["body"],
                                     chat=(row["source"] == "whatsapp"))
        except Exception:
            traceback.print_exc()
            continue
        conn.execute(
            """INSERT OR REPLACE INTO analyses
               (msg_id, summary, priority, deadline, asks, actions, risks, links, engine)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (row["id"], result["summary"], result["priority"],
             result.get("deadline"), json.dumps(result.get("asks", []), ensure_ascii=False),
             json.dumps(result.get("actions", []), ensure_ascii=False),
             json.dumps(result.get("risks", []), ensure_ascii=False),
             json.dumps(result.get("links", []), ensure_ascii=False),
             result.get("engine", "heuristic")),
        )
        for action in result.get("actions", []):
            conn.execute(
                """INSERT OR IGNORE INTO tasks
                   (msg_id, text, due, priority, done, created_at)
                   VALUES (?,?,?,?,0,?)""",
                (row["id"], action, result.get("deadline"),
                 result.get("priority", "normal"), now_iso()),
            )
        conn.execute("UPDATE messages SET analyzed = 1 WHERE id = ?", (row["id"],))
        done += 1
    conn.commit()
    return done


def refresh(cfg: dict) -> dict:
    with _lock:
        stats = collect_mail(cfg)
        stats["analyzed"] = analyze_pending()
        stats["at"] = now_iso()
        return stats


# --------------------------------------------------------------------------
# digest
# --------------------------------------------------------------------------
def row_to_message(row) -> dict:
    conn = db()
    analysis = conn.execute(
        "SELECT * FROM analyses WHERE msg_id = ?", (row["id"],)).fetchone()
    tasks = conn.execute(
        "SELECT id, text, due, priority, done FROM tasks WHERE msg_id = ? ORDER BY id",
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
        "attachments": [a for a in (row["attachments"] or "").split(", ") if a],
        "analyzed": bool(row["analyzed"]),
        "analysis": None,
        "tasks": [dict(t) for t in tasks],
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
        }
    return data


def digest(limit: int = 50, source: str | None = None) -> dict:
    conn = db()
    query = "SELECT * FROM messages"
    params: list = []
    if source:
        query += " WHERE source = ?"
        params.append(source)
    query += " ORDER BY ts DESC LIMIT ?"
    params.append(limit)
    messages = [row_to_message(r) for r in conn.execute(query, params).fetchall()]

    open_tasks = conn.execute(
        """SELECT t.*, m.subject, m.sender, m.source FROM tasks t
           LEFT JOIN messages m ON m.id = t.msg_id
           WHERE t.done = 0
           ORDER BY (t.due IS NULL), t.due, t.id""").fetchall()

    counts = conn.execute(
        """SELECT COUNT(*) AS total,
                  SUM(CASE WHEN analyzed = 0 THEN 1 ELSE 0 END) AS pending
           FROM messages""").fetchone()

    return {
        "generated_at": now_iso(),
        "counts": {"messages": counts["total"] or 0,
                   "pending": counts["pending"] or 0,
                   "open_tasks": len(open_tasks)},
        "messages": messages,
        "tasks": [dict(t) for t in open_tasks],
    }


def task_stats() -> dict:
    conn = db()
    row = conn.execute(
        "SELECT COUNT(*) total, SUM(done) done FROM tasks").fetchone()
    return {"total": row["total"] or 0, "done": row["done"] or 0}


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

    def _require_auth(self, path: str) -> bool:
        protected = path == "/app.apk" or (path.startswith("/api/") and path != "/api/health")
        if protected and not self._authorized():
            self._json({"error": "Требуется токен доступа", "need_token": True}, 401)
            return False
        return True

    # routing -------------------------------------------------------------
    def do_GET(self):
        path = unquote(urlparse(self.path).path)
        try:
            if not self._require_auth(path):
                return
            if path == "/api/state":
                cfg = load_config()
                safe = {k: v for k, v in cfg.items() if k != "password"}
                safe["has_credentials"] = bool(cfg.get("login") and cfg.get("password"))
                safe["tasks"] = task_stats()
                safe["llm"] = provider_status()
                return self._json(safe)
            if path == "/api/digest":
                return self._json(digest())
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
                for key in ("login", "password", "sender", "folders", "digest_time"):
                    if key in payload and payload[key] is not None:
                        cfg[key] = str(payload[key]).strip()
                if "limit" in payload:
                    cfg["limit"] = max(1, min(500, int(payload["limit"])))
                save_config(cfg)
                return self._json({"ok": True, "has_credentials": bool(cfg["login"] and cfg["password"])})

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

            if path == "/api/tasks/toggle":
                payload = self._body()
                task_id = int(payload["id"])
                done = 1 if payload.get("done") else 0
                conn = db()
                conn.execute("UPDATE tasks SET done = ? WHERE id = ?", (done, task_id))
                conn.commit()
                return self._json({"ok": True, "tasks": task_stats()})

            if path == "/api/tasks/add":
                payload = self._body()
                text = str(payload.get("text") or "").strip()
                if not text:
                    return self._json({"error": "Пустая задача"}, 400)
                conn = db()
                conn.execute(
                    "INSERT OR IGNORE INTO tasks (msg_id, text, due, priority, done, created_at) "
                    "VALUES (NULL, ?, ?, ?, 0, ?)",
                    (text[:300], payload.get("due") or None,
                     payload.get("priority") or "normal", now_iso()))
                conn.commit()
                return self._json({"ok": True, "digest": digest()})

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
            target = str(cfg.get("digest_time") or "09:00")
            now = datetime.now()
            today = now.date().isoformat()
            if (now.strftime("%H:%M") == target
                    and cfg.get("last_digest_date") != today
                    and cfg.get("login") and cfg.get("password")):
                print(f"[scheduler] утренняя сводка {target}")
                refresh(cfg)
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
