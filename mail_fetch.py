#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""mail_fetch.py - выгрузка писем из Яндекс.Почты по IMAP для последующего анализа.

Пароль приложения НЕ хранится в скрипте. Введите его локально (ввод скрыт),
либо положите в переменные окружения YANDEX_LOGIN / YANDEX_APP_PASSWORD,
либо в файл mail_auth.txt рядом со скриптом (две строки: login=..., password=...).

Скрипт только читает: письма не помечаются прочитанными (BODY.PEEK),
ничего не отправляется и не удаляется.

Примеры:
    python mail_fetch.py --check
    python mail_fetch.py --sender rcrmzrd@mail.ru --limit 20 --since 2026-01-01
    python mail_fetch.py --list-folders
    python mail_fetch.py --parse-file пример.eml      # офлайн-тест разбора
"""

import argparse
import base64
import email
import getpass
import html as html_mod
import imaplib
import json
import os
import re
import socket
import ssl
import sys
import time
from datetime import datetime, timezone
from email.header import decode_header
from email.utils import getaddresses, parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path

try:  # локальная зона для дат писем
    from zoneinfo import ZoneInfo

    LOCAL_TZ = ZoneInfo("Europe/Moscow")
except Exception:  # pragma: no cover
    LOCAL_TZ = timezone.utc

DEFAULT_HOST = "imap.yandex.ru"
DEFAULT_PORT = 993


# --------------------------------------------------------------------------
# MIME / UTF-7 helpers
# --------------------------------------------------------------------------
def imap_utf7_encode(text: str) -> str:
    """Кодирование имени папки в modified UTF-7 (RFC 3501)."""
    out, buf = [], []

    def flush():
        if buf:
            raw = "".join(buf).encode("utf-16-be")
            enc = base64.b64encode(raw).decode("ascii").rstrip("=")
            out.append("&" + enc.replace("/", ",") + "-")
            buf.clear()

    for ch in text:
        if 0x20 <= ord(ch) <= 0x7E:
            flush()
            out.append("&-" if ch == "&" else ch)
        else:
            buf.append(ch)
    flush()
    return "".join(out)


def imap_utf7_decode(text: str) -> str:
    res, i = [], 0
    while i < len(text):
        if text[i] == "&":
            j = text.find("-", i + 1)
            if j == -1:
                res.append(text[i:])
                break
            chunk = text[i + 1:j]
            if not chunk:
                res.append("&")
            else:
                b64 = chunk.replace(",", "/")
                b64 += "=" * ((4 - len(b64) % 4) % 4)
                try:
                    res.append(base64.b64decode(b64).decode("utf-16-be"))
                except Exception:
                    res.append(text[i:j + 1])
            i = j + 1
        else:
            res.append(text[i])
            i += 1
    return "".join(res)


def decode_words(value: str) -> str:
    chunks = []
    for part, charset in decode_header(str(value)):
        if isinstance(part, bytes):
            try:
                chunks.append(part.decode(charset or "utf-8", "replace"))
            except LookupError:
                chunks.append(part.decode("utf-8", "replace"))
        else:
            chunks.append(part)
    return re.sub(r"\s+", " ", "".join(chunks)).strip()


def header(msg, name: str) -> str:
    value = msg.get(name)
    return decode_words(value) if value is not None else ""


class _HTMLToText(HTMLParser):
    BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5",
             "h6", "blockquote", "table", "section", "article"}
    SKIP = {"script", "style", "head", "title"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip += 1
        elif tag in self.BLOCK:
            self.parts.append("\n")
        elif tag in ("td", "th"):
            self.parts.append(" | ")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)

    def text(self):
        raw = "".join(self.parts)
        raw = re.sub(r"[ \t\u00a0]+", " ", raw)
        raw = re.sub(r"\n\s*\n\s*\n+", "\n\n", raw)
        return raw.strip()


def html_to_text(markup: str) -> str:
    parser = _HTMLToText()
    try:
        parser.feed(markup)
        return parser.text()
    except Exception:
        return html_mod.unescape(re.sub(r"<[^>]+>", " ", markup))


def extract_parts(msg):
    """Возвращает (plain, html, attachments[(name, bytes)])."""
    plain, rich, attachments = [], [], []
    for part in msg.walk():
        if part.get_content_maintype() == "multipart":
            continue
        filename = _decode_filename(part) if part.get_filename() else ""
        disposition = (part.get_content_disposition() or "").lower()
        is_file = disposition == "attachment" or (
            filename and part.get_content_maintype() != "text")
        if is_file:
            data = part.get_payload(decode=True)
            if data is not None:
                attachments.append((filename or "file", data))
            continue
        ctype = part.get_content_type()
        if ctype not in ("text/plain", "text/html"):
            continue
        payload = part.get_payload(decode=True)
        if payload is None:
            continue
        charset = part.get_content_charset() or "utf-8"
        try:
            text = payload.decode(charset, "replace")
        except LookupError:
            text = payload.decode("utf-8", "replace")
        (plain if ctype == "text/plain" else rich).append(text)
    return plain, rich, attachments


def _decode_filename(part) -> str:
    raw = part.get_filename()
    if not raw:
        return "attachment"
    out = []
    for chunk, charset in decode_header(raw):
        if isinstance(chunk, bytes):
            try:
                out.append(chunk.decode(charset or "utf-8", "replace"))
            except LookupError:
                out.append(chunk.decode("utf-8", "replace"))
        else:
            out.append(chunk)
    return "".join(out).strip() or "attachment"


def letter_date(msg):
    raw = msg.get("Date")
    if raw:
        try:
            dt = parsedate_to_datetime(str(raw))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(LOCAL_TZ)
        except Exception:
            pass
    return datetime.now(LOCAL_TZ)


def collapse(text: str, limit: int = 400) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[:limit].rstrip() + " ..."


def slugify(text: str, limit: int = 40) -> str:
    text = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_")
    return (text[:limit] or "letter").lower()


# --------------------------------------------------------------------------
# Разбор одного письма
# --------------------------------------------------------------------------
def parse_letter(raw: bytes, uid: str, folder: str, max_body: int):
    msg = email.message_from_bytes(raw)
    plain, rich, attachments = extract_parts(msg)

    body = "\n\n".join(p.strip() for p in plain if p.strip()).strip()
    if not body and rich:
        body = "\n\n".join(html_to_text(h) for h in rich if h.strip()).strip()

    body_full = body
    truncated = len(body) > max_body
    if truncated:
        body = body[:max_body].rstrip() + "\n\n[... обрезано, всего %d символов]" % len(body_full)

    senders = getaddresses([str(msg.get("From", ""))])
    from_addr = senders[0][1] if senders else ""
    from_name = decode_words(senders[0][0]) if senders else ""
    rcpts = [addr for _, addr in getaddresses([str(msg.get("To", ""))]) if addr]

    dt = letter_date(msg)
    return {
        "uid": uid,
        "folder": folder,
        "date": dt.strftime("%Y-%m-%d %H:%M"),
        "date_iso": dt.isoformat(),
        "from": from_addr,
        "from_name": from_name,
        "to": ", ".join(rcpts),
        "subject": header(msg, "Subject"),
        "message_id": header(msg, "Message-ID"),
        "body": body,
        "body_chars": len(body_full),
        "attachments": attachments,
        "truncated": truncated,
    }


def write_letter(letter, outdir: Path, index: int, save_attachments: bool) -> str:
    letters_dir = outdir / "letters"
    letters_dir.mkdir(parents=True, exist_ok=True)
    stamp = letter["date_iso"][:19].replace(":", "").replace("T", "_").replace("-", "")
    name = f"{stamp}_uid{letter['uid']}_{slugify(letter['subject'])}.md"

    lines = [
        f"# Письмо {index}",
        "",
        f"- **Дата:** {letter['date']}",
        f"- **От:** {letter['from_name']} <{letter['from']}>".strip(),
        f"- **Кому:** {letter['to']}",
        f"- **Тема:** {letter['subject'] or '(без темы)'}",
        f"- **Папка:** {letter['folder']}",
        f"- **UID:** {letter['uid']}",
        f"- **Размер текста:** {letter['body_chars']} символов",
        f"- **Вложения:** {', '.join(n for n, _ in letter['attachments']) or 'нет'}",
        "",
        "## Текст",
        "",
        letter["body"] or "_(пустое тело письма)_",
    ]
    path = letters_dir / name
    path.write_text("\n".join(lines), encoding="utf-8")

    if save_attachments and letter["attachments"]:
        att_dir = outdir / "attachments" / path.stem
        att_dir.mkdir(parents=True, exist_ok=True)
        for fname, data in letter["attachments"]:
            safe = re.sub(r"[\\/:*?\"<>|]+", "_", fname).strip() or "file"
            (att_dir / safe).write_bytes(data)

    return str(path.relative_to(outdir))


def build_index(letters, paths, outdir: Path):
    rows = []
    for i, (letter, rel) in enumerate(zip(letters, paths), start=1):
        rows.append({
            "n": i,
            "date": letter["date"],
            "from": letter["from"],
            "subject": letter["subject"] or "(без темы)",
            "file": rel,
            "attachments": [n for n, _ in letter["attachments"]],
            "snippet": collapse(letter["body"], 300),
        })

    out = ["# Выгрузка писем для анализа", "",
           f"- Сформировано: {datetime.now(LOCAL_TZ).strftime('%Y-%m-%d %H:%M')}",
           f"- Писем: {len(rows)}", ""]
    for row in rows:
        out += [
            f"## {row['n']}. {row['date']} - {row['subject']}",
            "",
            f"- От: {row['from']}",
            f"- Файл: `{row['file']}`",
            f"- Вложения: {', '.join(row['attachments']) or 'нет'}",
            "",
            f"> {row['snippet']}",
            "",
        ]
    (outdir / "index.md").write_text("\n".join(out), encoding="utf-8")
    (outdir / "letters.json").write_text(
        json.dumps([{k: v for k, v in l.items() if k != "attachments"} |
                    {"attachments": [n for n, _ in l["attachments"]]} for l in letters],
                   ensure_ascii=False, indent=2), encoding="utf-8")
    return rows


# --------------------------------------------------------------------------
# IMAP
# --------------------------------------------------------------------------
def send_id(imap):
    """Яндекс требует RFC 2971 ID перед работой с папками."""
    try:
        imaplib.Commands["ID"] = ("NONAUTH", "AUTH", "SELECTED")
        imap._simple_command("ID", '("name" "dsh-mail-fetch" "version" "1.0")')
        imap._untagged_response("OK", [None], "ID")
    except Exception:
        pass


class _IPv4Mixin:
    """Подключение по IPv4 с возможностью идти через туннель.

    connect_host — куда реально подключаться (например host.docker.internal),
    host остаётся именем сервера для TLS (SNI и проверка сертификата).
    """

    connect_host = None

    def _target(self):
        return self.connect_host or self.host

    def _ipv4_socket(self, timeout):
        target = self._target()
        try:
            info = socket.getaddrinfo(target, self.port, socket.AF_INET,
                                      socket.SOCK_STREAM)
            address = info[0][4][0]
            return socket.create_connection((address, self.port), timeout)
        except OSError:
            return socket.create_connection((target, self.port), timeout)


class IPv4IMAP4_SSL(_IPv4Mixin, imaplib.IMAP4_SSL):
    """IMAP с неявным TLS (порт 993)."""

    def __init__(self, host, port, connect_host=None, timeout=None, **kwargs):
        self.connect_host = connect_host
        super().__init__(host, port, timeout=timeout, **kwargs)

    def _create_socket(self, timeout):
        sock = self._ipv4_socket(timeout)
        return self.ssl_context.wrap_socket(sock, server_hostname=self.host)


class IPv4IMAP4_STARTTLS(_IPv4Mixin, imaplib.IMAP4):
    """IMAP с явным STARTTLS (порт 143)."""

    def __init__(self, host, port, connect_host=None, timeout=None, ssl_context=None):
        self.connect_host = connect_host
        self._ssl_context = ssl_context or ssl.create_default_context()
        super().__init__(host, port, timeout=timeout)

    def _create_socket(self, timeout):
        return self._ipv4_socket(timeout)

    def upgrade_tls(self):
        self.starttls(ssl_context=self._ssl_context)


def imap_connect(host: str, port: int, login: str, password: str,
                 connect_host: str | None = None, tls: str = "ssl"):
    ctx = ssl.create_default_context()
    if tls == "starttls":
        imap = IPv4IMAP4_STARTTLS(host, port, connect_host=connect_host,
                                  timeout=45, ssl_context=ctx)
        imap.upgrade_tls()
    else:
        imap = IPv4IMAP4_SSL(host, port, connect_host=connect_host,
                             ssl_context=ctx, timeout=45)
    try:
        imap.login(login, password)
    except imaplib.IMAP4.error as exc:
        raise RuntimeError(
            "Не удалось войти (%s).\n"
            "Проверьте:\n"
            "  1) включён ли доступ по IMAP: mail.yandex.ru -> Настройки -> "
            "Почтовые программы -> 'Разрешить доступ к почтовому ящику с помощью "
            "почтовых клиентов';\n"
            "  2) используется ли ПАРОЛЬ ПРИЛОЖЕНИЯ (id.yandex.ru -> Безопасность -> "
            "Пароли приложений -> Почта), а не основной пароль аккаунта;\n"
            "  3) верно ли указан логин (полный адрес вида user@yandex.ru)." % exc
        ) from exc
    send_id(imap)
    return imap


def get_credentials(args):
    login = args.login or os.environ.get("YANDEX_LOGIN", "").strip()
    password = os.environ.get("YANDEX_APP_PASSWORD", "").strip()

    auth_file = Path(args.auth_file)
    if (not login or not password) and auth_file.exists():
        for line in auth_file.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip().lower()
            if key in ("login", "user", "email") and not login:
                login = value.strip()
            elif key in ("password", "app_password", "pass") and not password:
                password = value.strip()

    if not login:
        try:
            login = input("Логин Яндекс.Почты (полный адрес): ").strip()
        except EOFError:
            raise SystemExit(
                "Нет интерактивного ввода. Задайте YANDEX_LOGIN и "
                "YANDEX_APP_PASSWORD или создайте mail_auth.txt.")
    if not password:
        try:
            password = getpass.getpass("Пароль приложения (ввод скрыт): ").strip()
        except EOFError:
            raise SystemExit(
                "Нет интерактивного ввода пароля. Задайте YANDEX_APP_PASSWORD "
                "или создайте mail_auth.txt.")
    if not login or not password:
        raise SystemExit("Логин и пароль обязательны.")
    return login, password


def folder_names(imap):
    typ, data = imap.list()
    names = []
    if typ != "OK":
        return names
    for item in data or []:
        if not item:
            continue
        text = item.decode("utf-8", "replace") if isinstance(item, bytes) else str(item)
        m = re.match(r'\((?P<flags>[^)]*)\)\s+"(?P<delim>[^"]*)"\s+(?P<name>.+)$', text)
        if not m:
            continue
        name = m.group("name").strip().strip('"')
        names.append(imap_utf7_decode(name))
    return names


def imap_search(imap, sender: str, since: str | None):
    criteria = ["FROM", '"%s"' % sender]
    if since:
        criteria += ["SINCE", since]
    typ, data = imap.uid("SEARCH", None, *criteria)
    if typ != "OK":
        raise SystemExit("Поиск не удался: %s" % data)
    uids = [u.decode() for u in (data[0] or b"").split() if u]
    return uids


def fetch_raw(imap, uid: str):
    typ, data = imap.uid("FETCH", uid, "(BODY.PEEK[])")
    if typ != "OK":
        return None
    for item in data or []:
        if isinstance(item, tuple) and len(item) >= 2:
            return item[1]
    return None


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------
def imap_since(value: str) -> str:
    try:
        dt = datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        raise SystemExit("--since ожидает формат YYYY-MM-DD, получено: %s" % value)
    months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
              "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    return "%02d-%s-%d" % (dt.day, months[dt.month - 1], dt.year)


def print_table(rows):
    def clip(text, width):
        text = str(text)
        return text if len(text) <= width else text[: width - 1] + "…"

    print()
    print("%3s  %-16s  %-28s  %s" % ("#", "Дата", "От", "Тема"))
    print("-" * 100)
    for row in rows:
        print("%3d  %-16s  %-28s  %s" % (
            row["n"], row["date"], clip(row["from"], 28), clip(row["subject"], 60)))
    print()


def cmd_parse_file(args):
    path = Path(args.parse_file)
    if not path.exists():
        raise SystemExit("Файл не найден: %s" % path)
    letter = parse_letter(path.read_bytes(), "local", "file", args.max_body)
    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)
    rel = write_letter(letter, outdir, 1, args.attachments)
    rows = build_index([letter], [rel], outdir)
    print_table(rows)
    print("Готово (офлайн-режим): %s" % (outdir / "index.md").resolve())


def cmd_list_folders(args):
    login, password = get_credentials(args)
    imap = imap_connect(args.host, args.port, login, password)
    try:
        for name in folder_names(imap):
            print(name)
    finally:
        try:
            imap.logout()
        except Exception:
            pass


def cmd_check(args):
    login, password = get_credentials(args)
    imap = imap_connect(args.host, args.port, login, password)
    try:
        folders = folder_names(imap)
        print("Вход выполнен: %s" % login)
        print("Папки: %s" % ", ".join(folders))
        for folder in [f.strip() for f in args.folders.split(",") if f.strip()]:
            box = imap_utf7_encode(folder)
            typ, _ = imap.select(box, readonly=True)
            if typ != "OK":
                print("  %-16s -> нет доступа" % folder)
                continue
            uids = imap_search(imap, args.sender, imap_since(args.since) if args.since else None)
            print("  %-16s -> писем от %s: %d" % (folder, args.sender, len(uids)))
    finally:
        try:
            imap.logout()
        except Exception:
            pass


def cmd_fetch(args):
    login, password = get_credentials(args)
    imap = imap_connect(args.host, args.port, login, password)
    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)

    letters, rel_paths = [], []
    try:
        for folder in [f.strip() for f in args.folders.split(",") if f.strip()]:
            box = imap_utf7_encode(folder)
            typ, _ = imap.select(box, readonly=True)
            if typ != "OK":
                print("Пропуск папки %s: нет доступа" % folder, file=sys.stderr)
                continue
            uids = imap_search(imap, args.sender, imap_since(args.since) if args.since else None)
            uids = uids[-args.limit:] if args.limit else uids
            print("Папка %s: найдено %d писем, выгружаю..." % (folder, len(uids)))
            for uid in uids:
                raw = fetch_raw(imap, uid)
                if raw is None:
                    continue
                letters.append(parse_letter(raw, uid, folder, args.max_body))
                time.sleep(args.delay)
    finally:
        try:
            imap.logout()
        except Exception:
            pass

    if not letters:
        print("Писем от %s не найдено." % args.sender)
        return

    letters.sort(key=lambda l: l["date_iso"])
    for i, letter in enumerate(letters, start=1):
        rel_paths.append(write_letter(letter, outdir, i, args.attachments))

    rows = build_index(letters, rel_paths, outdir)
    print_table(rows)
    print("Выгружено писем: %d" % len(rows))
    print("Индекс: %s" % (outdir / "index.md").resolve())
    print("Дальше: попросите агента прочитать эти файлы и сделать разбор.")


def build_parser():
    p = argparse.ArgumentParser(
        description="Выгрузка писем из Яндекс.Почты по IMAP в файлы для анализа.")
    p.add_argument("--host", default=DEFAULT_HOST)
    p.add_argument("--port", type=int, default=DEFAULT_PORT)
    p.add_argument("--login", default=None, help="полный адрес Яндекс.Почты")
    p.add_argument("--auth-file", default="mail_auth.txt",
                   help="файл с login=/password= (необязательно)")
    p.add_argument("--sender", default="rcrmzrd@mail.ru", help="фильтр по отправителю")
    p.add_argument("--folders", default="INBOX", help="папки через запятую")
    p.add_argument("--limit", type=int, default=20, help="сколько последних писем (0 = все)")
    p.add_argument("--since", default=None, help="только письма с даты YYYY-MM-DD")
    p.add_argument("--out", default="mail_dump", help="папка для результата")
    p.add_argument("--max-body", type=int, default=20000, help="обрезка текста письма")
    p.add_argument("--attachments", action="store_true", help="сохранять вложения")
    p.add_argument("--delay", type=float, default=0.3, help="пауза между письмами, сек")
    p.add_argument("--check", action="store_true",
                   help="только проверить вход и посчитать письма")
    p.add_argument("--list-folders", action="store_true", help="показать папки ящика")
    p.add_argument("--parse-file", default=None,
                   help="офлайн: разобрать локальный .eml без подключения")
    return p


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    args = build_parser().parse_args()

    try:
        if args.parse_file:
            cmd_parse_file(args)
        elif args.list_folders:
            cmd_list_folders(args)
        elif args.check:
            cmd_check(args)
        else:
            cmd_fetch(args)
    except (socket.timeout, TimeoutError):
        raise SystemExit("Таймаут соединения с %s. Проверьте сеть/VPN." % args.host)
    except ssl.SSLError as exc:
        raise SystemExit("Ошибка TLS: %s" % exc)
    except ConnectionRefusedError:
        raise SystemExit("Порт %s закрыт на %s." % (args.port, args.host))
    except KeyboardInterrupt:
        raise SystemExit("Прервано пользователем.")


if __name__ == "__main__":
    main()
