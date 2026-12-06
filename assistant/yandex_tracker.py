#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""yandex_tracker.py — создание задач в Яндекс.Трекере через REST API v2.

Авторизация: OAuth-токен (id.yandex.ru → Безопасность → OAuth) и ID организации
(для Яндекс 360 — X-Org-ID, для Yandex Cloud — X-Cloud-Org-ID).
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

BASE = "https://api.tracker.yandex.net/v2"


class TrackerError(RuntimeError):
    pass


def _request(token: str, org_id: str, method: str, path: str,
             payload: dict | None = None, cloud: bool = False) -> dict:
    url = BASE + path
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload else None
    headers = {
        "Authorization": f"OAuth {token}",
        "Content-Type": "application/json",
        "User-Agent": "Asist24/1.0",
    }
    if org_id:
        headers["X-Cloud-Org-ID" if cloud else "X-Org-ID"] = org_id
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=40) as response:
            raw = response.read().decode("utf-8")
            return json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:400]
        if exc.code == 401:
            raise TrackerError(
                "401: токен не принят. Нужен OAuth-токен Яндекс Трекера "
                "(не пароль приложения).") from exc
        if exc.code == 403:
            raise TrackerError(
                f"403: нет доступа. Проверьте ID организации (X-Org-ID) и права. {detail}") from exc
        if exc.code == 404:
            raise TrackerError(f"404: не найдено (очередь/путь). {detail}") from exc
        raise TrackerError(f"HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise TrackerError(f"сеть недоступна: {exc.reason}") from exc


def ping(token: str, org_id: str, cloud: bool = False) -> dict:
    data = _request(token, org_id, "GET", "/myself", cloud=cloud)
    return {"login": data.get("login") or data.get("uid"), "display": data.get("display")}


def queues(token: str, org_id: str, cloud: bool = False) -> list[dict]:
    try:
        data = _request(token, org_id, "GET", "/queues?page=1&perPage=50", cloud=cloud)
    except TrackerError:
        return []
    items = data if isinstance(data, list) else data.get("items", [])
    return [{"key": item.get("key"), "name": item.get("name")} for item in items]


def create_issue(token: str, org_id: str, queue: str, summary: str,
                 description: str = "", deadline: str | None = None,
                 priority: str | None = None, cloud: bool = False,
                 assignee: str | None = None) -> dict:
    payload: dict = {"queue": queue, "summary": summary[:250]}
    if description:
        payload["description"] = description[:10000]
    if deadline:
        payload["deadline"] = deadline
    if assignee:
        payload["assignee"] = assignee
    if priority in ("low", "normal", "high", "critical"):
        # в организациях набор приоритетов свой; эти есть в стандартном
        mapping = {"low": "minor", "normal": "normal",
                   "high": "important", "critical": "critical"}
        payload["priority"] = mapping.get(priority, "normal")
    try:
        data = _request(token, org_id, "POST", "/issues", payload, cloud=cloud)
    except TrackerError as exc:
        # приоритет может отсутствовать в организации — повторяем без него
        message = str(exc).lower()
        if ("priority" in message or "приорит" in message) and "priority" in payload:
            payload.pop("priority", None)
            data = _request(token, org_id, "POST", "/issues", payload, cloud=cloud)
        else:
            raise
    return {"key": data.get("key"), "id": data.get("id"), "url": f"https://tracker.yandex.ru/{data.get('key')}"}


def upload_attachment(token: str, org_id: str, issue_key: str, filename: str,
                      data: bytes, cloud: bool = False) -> bool:
    """Прикрепляет файл к задаче Трекера (multipart/form-data)."""
    import uuid

    boundary = "----Asist24" + uuid.uuid4().hex
    safe = (filename or "file").replace('"', "_")[:100]
    body = b"".join([
        f'--{boundary}\r\n'
        f'Content-Disposition: form-data; name="file"; filename="{safe}"\r\n'
        f'Content-Type: application/octet-stream\r\n\r\n'.encode("utf-8"),
        data,
        f"\r\n--{boundary}--\r\n".encode("utf-8"),
    ])
    headers = {
        "Authorization": f"OAuth {token}",
        "Content-Type": f"multipart/form-data; boundary={boundary}",
        "User-Agent": "Asist24/1.0",
    }
    if org_id:
        headers["X-Cloud-Org-ID" if cloud else "X-Org-ID"] = org_id
    request = urllib.request.Request(
        f"{BASE}/issues/{issue_key}/attachments", data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status in (200, 201)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        raise TrackerError(f"вложение не загружено (HTTP {exc.code}): {detail}") from exc
