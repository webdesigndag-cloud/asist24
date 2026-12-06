#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dispatcher.py — интеграция с внешним диспетчером заявок.

Диспетчер будет перенесён на другой сервер/домен, поэтому адрес, путь, способ
авторизации и имена полей задаются в настройках Asist24, а не в коде.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

DEFAULT_PATH = "/api/tickets"
DEFAULT_FIELDS = {
    "external_id": "external_id",
    "title": "title",
    "description": "description",
    "type": "type",
    "priority": "priority",
    "due_date": "due_date",
    "location": "location",
    "contact": "contact",
    "source": "source",
}


class DispatcherError(RuntimeError):
    pass


def _base(cfg: dict) -> str:
    return str(cfg.get("dispatcher_url") or "").strip().rstrip("/")


def ready(cfg: dict) -> tuple[bool, str]:
    if not cfg.get("dispatcher_enabled"):
        return False, "синхронизация с диспетчером выключена"
    if not _base(cfg):
        return False, "не задан адрес диспетчера"
    return True, ""


def _headers(cfg: dict) -> dict:
    headers = {"Content-Type": "application/json", "User-Agent": "Asist24/1.0"}
    token = str(cfg.get("dispatcher_token") or "").strip()
    if token:
        header = str(cfg.get("dispatcher_auth_header") or "Authorization").strip()
        scheme = str(cfg.get("dispatcher_auth_scheme") or "Bearer").strip()
        headers[header] = f"{scheme} {token}".strip()
    return headers


def _field_map(cfg: dict) -> dict:
    mapping = dict(DEFAULT_FIELDS)
    raw = str(cfg.get("dispatcher_field_map") or "").strip()
    if raw:
        try:
            custom = json.loads(raw)
            if isinstance(custom, dict):
                mapping.update({k: str(v) for k, v in custom.items() if v})
        except json.JSONDecodeError:
            pass
    return mapping


def build_payload(cfg: dict, ticket: dict) -> dict:
    mapping = _field_map(cfg)
    payload = {}
    for key, target in mapping.items():
        value = ticket.get(key)
        if value in (None, ""):
            continue
        payload[target] = value
    extra = ticket.get("extra")
    if isinstance(extra, dict):
        payload.update(extra)
    return payload


def create_ticket(cfg: dict, ticket: dict) -> dict:
    """Отправляет заявку в диспетчер. Возвращает {id, url, raw}."""
    ok, reason = ready(cfg)
    if not ok:
        raise DispatcherError(reason)

    url = _base(cfg) + str(cfg.get("dispatcher_path") or DEFAULT_PATH)
    method = str(cfg.get("dispatcher_method") or "POST").upper()
    payload = build_payload(cfg, ticket)
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(url, data=body, headers=_headers(cfg), method=method)
    try:
        with urllib.request.urlopen(request, timeout=int(cfg.get("dispatcher_timeout") or 30)) as response:
            raw = response.read().decode("utf-8", "replace")
            status = response.status
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:400]
        raise DispatcherError(f"HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise DispatcherError(f"сеть недоступна: {exc.reason}") from exc

    ticket_id = ""
    ticket_url = ""
    try:
        data = json.loads(raw) if raw.strip() else {}
        if isinstance(data, dict):
            ticket_id = str(data.get("id") or data.get("number") or data.get("ticket_id")
                            or data.get("key") or "")[:80]
            ticket_url = str(data.get("url") or data.get("link") or "")[:300]
    except json.JSONDecodeError:
        pass
    print(f"[dispatcher] заявка отправлена status={status} id={ticket_id or '—'}")
    return {"id": ticket_id, "url": ticket_url, "status": status, "raw": raw[:300]}


def ping(cfg: dict) -> dict:
    ok, reason = ready(cfg)
    if not ok:
        return {"ok": False, "error": reason}
    url = _base(cfg) + str(cfg.get("dispatcher_health_path") or "/health")
    request = urllib.request.Request(url, headers=_headers(cfg), method="GET")
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return {"ok": True, "status": response.status,
                    "body": response.read().decode("utf-8", "replace")[:200]}
    except urllib.error.HTTPError as exc:
        return {"ok": False, "status": exc.code,
                "error": exc.read().decode("utf-8", "replace")[:200]}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}
