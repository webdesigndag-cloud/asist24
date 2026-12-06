#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""yandex_calendar.py — запись задач в Яндекс.Календарь по CalDAV.

Авторизация: логин и пароль приложения типа «Календарь»
(id.yandex.ru → Безопасность → Пароли приложений → Календарь).
Пароль «Почта» для CalDAV не подходит.
"""

from __future__ import annotations

import base64
import http.client
import ssl
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse
from xml.etree import ElementTree as ET

HOST = "caldav.yandex.ru"
NS = {
    "d": "DAV:",
    "c": "urn:ietf:params:xml:ns:caldav",
}

PROPFIND_PRINCIPAL = """<?xml version="1.0" encoding="utf-8"?>
<d:propfind xmlns:d="DAV:"><d:prop><d:current-user-principal/></d:prop></d:propfind>"""

PROPFIND_HOME = """<?xml version="1.0" encoding="utf-8"?>
<d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">
  <d:prop><c:calendar-home-set/></d:prop>
</d:propfind>"""

PROPFIND_CALENDARS = """<?xml version="1.0" encoding="utf-8"?>
<d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">
  <d:prop><d:resourcetype/><d:displayname/></d:prop>
</d:propfind>"""


class CalendarError(RuntimeError):
    pass


class Client:
    def __init__(self, login: str, password: str, timeout: int = 30):
        self.login = login
        self.password = password
        self.timeout = timeout
        token = base64.b64encode(f"{login}:{password}".encode()).decode()
        self.auth = "Basic " + token
        self.context = ssl.create_default_context()

    # ------------------------------------------------------------ transport
    def _request(self, method: str, url: str, body: bytes = b"",
                 headers: dict | None = None) -> tuple[int, dict, bytes]:
        parsed = urlparse(url)
        conn = http.client.HTTPSConnection(parsed.hostname, parsed.port or 443,
                                           context=self.context, timeout=self.timeout)
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query
        all_headers = {
            "Authorization": self.auth,
            "User-Agent": "Asist24/1.0",
            "Depth": "0",
            "Content-Type": "application/xml; charset=utf-8",
        }
        all_headers.update(headers or {})
        conn.request(method, path, body=body, headers=all_headers)
        response = conn.getresponse()
        data = response.read()
        result = (response.status, dict(response.getheaders()), data)
        conn.close()
        return result


    def _absolute(self, href: str) -> str:
        """CalDAV отдаёт относительные пути — приводим к полному URL."""
        if not href:
            return href
        if href.startswith("http://") or href.startswith("https://"):
            return href
        if not href.startswith("/"):
            href = "/" + href
        return f"https://{HOST}{href}"

    # ------------------------------------------------------------ discovery
    def calendars(self) -> list[dict]:
        status, _, data = self._request(
            "PROPFIND", f"https://{HOST}/", PROPFIND_PRINCIPAL.encode())
        if status not in (207, 200):
            raise CalendarError(self._explain(status, data))
        principal = self._find_href(data, "current-user-principal")
        if not principal:
            raise CalendarError("не удалось определить principal (проверьте логин/пароль)")

        status, _, data = self._request("PROPFIND", self._absolute(principal),
                                       PROPFIND_HOME.encode())
        if status not in (207, 200):
            raise CalendarError(self._explain(status, data))
        home = self._find_href(data, "calendar-home-set")
        if not home:
            raise CalendarError("не удалось найти calendar-home-set")

        status, _, data = self._request(
            "PROPFIND", self._absolute(home), PROPFIND_CALENDARS.encode(), {"Depth": "1"})
        if status not in (207, 200):
            raise CalendarError(self._explain(status, data))

        result = []
        root = ET.fromstring(data)
        for response in root.findall("d:response", NS):
            href = response.findtext("d:href", default="", namespaces=NS)
            props = response.find("d:propstat/d:prop", NS)
            if props is None or not href:
                continue
            resourcetype = props.find("d:resourcetype", NS)
            if resourcetype is None or resourcetype.find("c:calendar", NS) is None:
                continue
            name = props.findtext("d:displayname", default="", namespaces=NS)
            result.append({"href": href, "name": name or href.rstrip("/").split("/")[-1]})
        return result

    @staticmethod
    def _find_href(data: bytes, tag: str) -> str | None:
        """Ищет href у элемента по локальному имени (пространства имён разные)."""
        try:
            root = ET.fromstring(data)
        except ET.ParseError:
            return None
        for element in root.iter():
            if element.tag.split("}")[-1] != tag:
                continue
            for child in element:
                if child.tag.split("}")[-1] == "href" and child.text:
                    return child.text.strip()
        return None

    @staticmethod
    def _explain(status: int, data: bytes) -> str:
        if status == 401:
            return ("401: неверный логин или пароль. Для CalDAV нужен пароль приложения "
                    "типа «Календарь» (не «Почта»), и он активируется до 2–3 часов.")
        if status == 403:
            return "403: доступ запрещён (проверьте права аккаунта)"
        snippet = data[:200].decode("utf-8", "replace")
        return f"HTTP {status}: {snippet}"

    # ------------------------------------------------------------ события
    def create_event(self, calendar_href: str, summary: str, description: str,
                     start: datetime, minutes: int = 60, uid: str | None = None,
                     attachments: list | None = None) -> str:
        uid = uid or str(uuid.uuid4())
        end = start + timedelta(minutes=minutes)
        ics = build_ics(uid, summary, description, start, end, attachments)
        base = calendar_href
        if base.startswith(f"https://{HOST}"):
            base = base[len(f"https://{HOST}"):]
        href = base.rstrip("/") + "/" + uid + ".ics"
        status, _, data = self._request(
            "PUT", self._absolute(href), ics.encode("utf-8"),
            {"Content-Type": "text/calendar; charset=utf-8",
             "If-None-Match": "*"})
        if status not in (200, 201, 204):
            raise CalendarError(self._explain(status, data))
        return uid

    def delete_event(self, href: str) -> None:
        self._request("DELETE", f"https://{HOST}{href}", b"")


def _escape(text: str) -> str:
    return (text or "").replace("\\", "\\\\").replace(";", "\\;")\
        .replace(",", "\\,").replace("\n", "\\n")


def _local_tz():
    """Москва без перехода на летнее время; zoneinfo может отсутствовать в slim-образе."""
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo("Europe/Moscow")
    except Exception:  # noqa: BLE001
        return timezone(timedelta(hours=3))


def _utc(moment: datetime) -> str:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=_local_tz())
    return moment.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def build_ics(uid: str, summary: str, description: str,
              start: datetime, end: datetime, attachments: list | None = None) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    files = attachments or []
    if files:
        lines = []
        for item in files:
            name = str(item.get("name") or "файл")
            url = str(item.get("url") or "")
            lines.append(f"- {name}: {url}" if url else f"- {name}")
        description = (description or "") + "\n\nФайлы из письма:\n" + "\n".join(lines)
    attach_lines = [
        f"ATTACH;VALUE=URI:{item.get('url')}"
        for item in files if item.get("url")
    ]
    return "\r\n".join([
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Asist24//Assistant//RU",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "BEGIN:VEVENT",
        f"UID:{uid}",
        f"DTSTAMP:{stamp}",
        f"DTSTART:{_utc(start)}",
        f"DTEND:{_utc(end)}",
        f"SUMMARY:{_escape(summary)}",
        f"DESCRIPTION:{_escape(description)}",
        *attach_lines,
        "TRANSP:OPAQUE",
        "END:VEVENT",
        "END:VCALENDAR",
        "",
    ])
