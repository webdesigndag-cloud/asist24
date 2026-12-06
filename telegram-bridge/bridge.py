#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Telegram-мост Asist24 (MTProto, без бота).

Работает как ещё одно устройство аккаунта: QR-вход, чтение всех диалогов,
буфер новых сообщений и отправка. HTTP API для приложения:

  GET  /status         — состояние входа, QR, счётчики
  GET  /qr.png         — PNG с QR для привязки
  POST /password       — пароль 2FA, если включён
  GET  /messages?since=N — новые сообщения из буфера
  POST /send           — отправить сообщение {chat_id, text}
  POST /logout         — завершить сессию
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import qrcode
from telethon import TelegramClient
from telethon.errors import SessionPasswordNeededError

DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))
API_ID = int(os.environ.get("TG_API_ID", "0") or 0)
API_HASH = os.environ.get("TG_API_HASH", "").strip()
PORT = int(os.environ.get("PORT", "3002"))
SESSION_FILE = DATA_DIR / "telegram.session"
BUFFER_FILE = DATA_DIR / "messages.json"
MEDIA_DIR = DATA_DIR / "media"
MAX_MESSAGES = 2000
# для тестов: пропускать ли собственные сообщения
INCLUDE_OUT = os.environ.get("TG_INCLUDE_OUT") == "1"

DATA_DIR.mkdir(parents=True, exist_ok=True)
MEDIA_DIR.mkdir(parents=True, exist_ok=True)

state = {
    "authorized": False,
    "me": None,
    "qr_png": None,
    "qr_url": None,
    "needs_password": False,
    "last_ids": {},
    "seq": 0,
    "messages": [],
    "last_error": None,
    "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
}

loop: asyncio.AbstractEventLoop | None = None
client: TelegramClient | None = None
qr_login = None


# ------------------------------------------------------------------ storage
def load_buffer() -> None:
    if not BUFFER_FILE.exists():
        return
    try:
        data = json.loads(BUFFER_FILE.read_text(encoding="utf-8"))
        loaded = data.get("messages", [])[-MAX_MESSAGES:]
        state["messages"] = [item for item in loaded if not item.get("is_group")]
        state["seq"] = int(data.get("seq", len(state["messages"])))
        state["last_ids"] = {int(k): int(v) for k, v in (data.get("last_ids") or {}).items()}
    except Exception as exc:  # noqa: BLE001
        print("не удалось прочитать буфер:", exc)


def save_buffer() -> None:
    try:
        BUFFER_FILE.write_text(json.dumps({
            "seq": state["seq"],
            "last_ids": state["last_ids"],
            "messages": state["messages"][-MAX_MESSAGES:],
        }, ensure_ascii=False), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        print("не удалось сохранить буфер:", exc)


def make_qr(url: str) -> None:
    image = qrcode.make(url)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    state["qr_png"] = buffer.getvalue()
    state["qr_url"] = url


# ------------------------------------------------------------------ telegram
async def dialog_title(entity) -> str:
    title = getattr(entity, "title", None)
    if title:
        return title
    first = getattr(entity, "first_name", "") or ""
    last = getattr(entity, "last_name", "") or ""
    name = f"{first} {last}".strip()
    if name:
        return name
    username = getattr(entity, "username", None)
    return f"@{username}" if username else "Telegram"


async def wait_for_login() -> None:
    """Ждём сканирования QR; при 2FA переключаемся на ввод пароля."""
    global qr_login
    while True:
        try:
            await qr_login.wait(timeout=40)
            break
        except asyncio.TimeoutError:
            try:
                await qr_login.recreate()
                make_qr(qr_login.url)
                print("[tg] QR обновлён")
            except Exception as exc:  # noqa: BLE001
                print("[tg] не удалось обновить QR:", exc)
                state["last_error"] = str(exc)
                return
        except SessionPasswordNeededError:
            state["needs_password"] = True
            print("[tg] требуется пароль 2FA")
            return
        except Exception as exc:  # noqa: BLE001
            state["last_error"] = str(exc)
            print("[tg] ошибка ожидания входа:", exc)
            return

    await on_authorized()


async def on_authorized() -> None:
    global qr_login
    state["authorized"] = True
    state["needs_password"] = False
    state["qr_png"] = None
    state["qr_url"] = None
    qr_login = None
    me = await client.get_me()
    state["me"] = {
        "id": me.id,
        "name": " ".join(filter(None, [me.first_name, me.last_name])),
        "username": me.username,
        "phone": me.phone,
    }
    print("[tg] вход выполнен:", state["me"])
    asyncio.create_task(poll_messages())


async def poll_messages() -> None:
    """Каждые 15 секунд забираем новые сообщения из диалогов."""
    while True:
        try:
            if not client or not await client.is_user_authorized():
                await asyncio.sleep(10)
                continue
            if not state["last_ids"]:
                dialogs = await client.get_dialogs(limit=50)
                for dialog in dialogs:
                    async for message in client.iter_messages(dialog.entity, limit=1):
                        state["last_ids"][dialog.entity.id] = max(
                            state["last_ids"].get(dialog.entity.id, 0), message.id)
                save_buffer()
                print(f"[tg] стартовые позиции по {len(state['last_ids'])} чатам")
                await asyncio.sleep(5)
                continue

            dialogs = await client.get_dialogs(limit=50)
            collected = []
            for dialog in dialogs:
                entity = dialog.entity
                title = await dialog_title(entity)
                is_group = bool(getattr(entity, "megagroup", False)
                                or getattr(entity, "broadcast", False)
                                or type(entity).__name__ in ("Chat", "Channel"))
                # только личные переписки: группы, каналы, боты и «Избранное» пропускаем
                if is_group:
                    continue
                if type(entity).__name__ == "User" and (
                        getattr(entity, "bot", False) or getattr(entity, "is_self", False)):
                    continue
                chat_last = state["last_ids"].get(entity.id, 0)
                async for message in client.iter_messages(entity, min_id=chat_last, limit=30):
                    text = (message.raw_text or "").strip()
                    attachments = []
                    if message.photo or message.document:
                        try:
                            saved = await client.download_media(message, file=str(MEDIA_DIR))
                            if saved:
                                name = Path(saved).name
                                if message.document and getattr(message.file, "name", None):
                                    original = str(message.file.name)
                                    safe = "".join(
                                        ch if ch.isalnum() or ch in "._- " else "_"
                                        for ch in original)[:120] or name
                                    target = MEDIA_DIR / safe
                                    try:
                                        Path(saved).replace(target)
                                        name = safe
                                    except OSError:
                                        pass
                                mime = "image/jpeg"
                                if message.document:
                                    mime = str(getattr(message.document, "mime_type", "") or "application/octet-stream")
                                attachments.append({"filename": name, "mime": mime})
                        except Exception as exc:  # noqa: BLE001
                            print("[tg] фото не скачано:", exc)
                    if not text and not attachments:
                        continue
                    if not text:
                        text = "[фото]"
                    if message.out and not INCLUDE_OUT:
                        continue
                    sender = "вы"
                    if message.sender:
                        sender = " ".join(filter(None, [
                            getattr(message.sender, "first_name", "") or "",
                            getattr(message.sender, "last_name", "") or ""])).strip() \
                            or getattr(message.sender, "title", "") \
                            or getattr(message.sender, "username", "") or "участник"
                    collected.append({
                        "id": message.id,
                        "chat": title,
                        "chat_id": entity.id,
                        "is_group": is_group,
                        "sender": sender,
                        "text": text[:4000],
                        "attachments": attachments,
                        "ts": message.date.isoformat(),
                    })
                    state["last_ids"][entity.id] = max(chat_last, message.id)

            print(f"[tg] цикл: диалогов={len(dialogs)}, новых={len(collected)}")
            if collected:
                collected.sort(key=lambda item: item["ts"])
                for item in collected:
                    state["seq"] += 1
                    item["seq"] = state["seq"]
                    state["messages"].append(item)
                state["messages"] = state["messages"][-MAX_MESSAGES:]
                save_buffer()
                print(f"[tg] новых сообщений: {len(collected)}")
        except Exception as exc:  # noqa: BLE001
            state["last_error"] = str(exc)
            print("[tg] ошибка опроса:", exc)
        await asyncio.sleep(15)


async def start_client() -> None:
    global client, qr_login
    if not API_ID or not API_HASH:
        state["last_error"] = "не заданы TG_API_ID / TG_API_HASH"
        print("[tg]", state["last_error"])
        return
    client = TelegramClient(str(SESSION_FILE), API_ID, API_HASH)
    await client.connect()
    if await client.is_user_authorized():
        await on_authorized()
        return
    qr_login = await client.qr_login()
    make_qr(qr_login.url)
    print("[tg] QR готов, откройте /qr.png")
    asyncio.create_task(wait_for_login())


def submit(coro, timeout: int = 40):
    """Вызов корутины из HTTP-потока в общий asyncio-loop."""
    if loop is None:
        raise RuntimeError("loop не запущен")
    future = asyncio.run_coroutine_threadsafe(coro, loop)
    return future.result(timeout=timeout)


# ------------------------------------------------------------------ HTTP
def json_response(handler, code: int, payload: dict) -> None:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(code)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


class Handler(BaseHTTPRequestHandler):
    server_version = "Asist24Telegram/1.0"

    def log_message(self, fmt, *args):
        return

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except Exception:  # noqa: BLE001
            return {}

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/health":
            return json_response(self, 200, {"ok": True})
        if url.path == "/status":
            return json_response(self, 200, {
                "authorized": state["authorized"],
                "me": state["me"],
                "qrAvailable": bool(state["qr_png"]),
                "needsPassword": state["needs_password"],
                "seq": state["seq"],
                "buffered": len(state["messages"]),
                "lastError": state["last_error"],
            })
        if url.path == "/qr.png":
            if not state["qr_png"]:
                return json_response(self, 404, {
                    "error": "уже подключено" if state["authorized"] else "QR не готов"})
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(state["qr_png"])))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(state["qr_png"])
            return
        if url.path.startswith("/media/"):
            name = os.path.basename(url.path)
            file = MEDIA_DIR / name
            if not file.exists():
                return json_response(self, 404, {"error": "нет файла"})
            data = file.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg" if name.lower().endswith((".jpg", ".jpeg")) else "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if url.path == "/messages":
            query = parse_qs(url.query)
            since = int((query.get("since") or ["0"])[0])
            items = [item for item in state["messages"] if item["seq"] > since][:200]
            return json_response(self, 200, {"messages": items, "seq": state["seq"]})
        return json_response(self, 404, {"error": "not found"})

    def do_POST(self):
        url = urlparse(self.path)
        payload = self._body()
        if url.path == "/password":
            password = str(payload.get("password") or "")
            if not password:
                return json_response(self, 400, {"error": "пустой пароль"})

            async def sign_in():
                try:
                    await client.sign_in(password=password)
                    await on_authorized()
                    return {"ok": True}
                except Exception as exc:  # noqa: BLE001
                    return {"ok": False, "error": str(exc)}

            return json_response(self, 200, submit(sign_in()))
        if url.path == "/send":
            chat_id = payload.get("chat_id")
            text = str(payload.get("text") or "").strip()
            if not chat_id or not text:
                return json_response(self, 400, {"error": "нужны chat_id и text"})

            async def send():
                try:
                    message = await client.send_message(int(chat_id), text)
                    return {"ok": True, "id": message.id}
                except Exception as exc:  # noqa: BLE001
                    return {"ok": False, "error": str(exc)}

            return json_response(self, 200, submit(send()))
        if url.path == "/logout":
            async def logout():
                try:
                    await client.log_out()
                except Exception:  # noqa: BLE001
                    pass
                return {"ok": True}
            submit(logout())
            return json_response(self, 200, {"ok": True})
        return json_response(self, 404, {"error": "not found"})


def run_http() -> None:
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    server.daemon_threads = True
    server.serve_forever()


def main() -> None:
    global loop
    load_buffer()
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.create_task(start_client())
    threading.Thread(target=run_http, daemon=True).start()
    print(f"[tg] мост слушает :{PORT}, данные в {DATA_DIR}")
    loop.run_forever()


if __name__ == "__main__":
    main()
