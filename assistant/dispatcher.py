#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dispatcher.py — интеграция с диспетчером заявок (DispatchService).

Контракт взят из проекта Dispetcher:
  POST /api/auth/login            {username, password} -> {token}
  GET  /api/reference/departments -> [{id, name, ...}]
  GET  /api/reference/printers    -> [{id, modelName, room, departmentId, ...}]
  GET  /api/reference/cartridges  -> реестр моделей картриджей
  POST /api/cartridge-requests    {departmentId, room, printerId, cartridgeModelId, issueType, priority, description}
  POST /api/repair-requests       {departmentId, room, equipmentId?, equipmentTitle?, equipmentCategory, requestType, priority, faultDescription}
  GET  /api/inventory/summary     -> {items: [{id, modelName, inStock, ...}]}
  POST /api/procurement-requests  {departmentId, category: 4, justification, priority, items: [{cartridgeModelId, quantity}], sourceCartridgeRequestId?}

Картридж обязан быть из реестра — создать новый нельзя.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

DEFAULT_TIMEOUT = 30
REFS_TTL = 3600
_TOKEN_CACHE: dict = {}


def cached_token(cfg: dict) -> str:
    key = (str(cfg.get("dispatcher_url") or "").rstrip("/"),
           str(cfg.get("dispatcher_login") or ""))
    item = _TOKEN_CACHE.get(key)
    if item and item[1] > time.time():
        return item[0]
    return ""


def store_token(cfg: dict, token: str) -> None:
    key = (str(cfg.get("dispatcher_url") or "").rstrip("/"),
           str(cfg.get("dispatcher_login") or ""))
    _TOKEN_CACHE[key] = (token, time.time() + 3300)


class DispatcherError(RuntimeError):
    pass


def _base(cfg: dict) -> str:
    return str(cfg.get("dispatcher_url") or "").strip().rstrip("/")


def enabled(cfg: dict) -> tuple[bool, str]:
    if not cfg.get("dispatcher_enabled"):
        return False, "синхронизация с диспетчером выключена"
    if not _base(cfg):
        return False, "не задан адрес диспетчера"
    return True, ""


def _request(cfg: dict, method: str, path: str, payload: dict | None = None,
             token: str | None = None, form: tuple | None = None) -> dict:
    url = _base(cfg) + path
    headers = {"Accept": "application/json", "User-Agent": "Asist24/1.0"}
    data = None
    if form is not None:
        filename, content, mime = form
        boundary = "----Asist24Form"
        data = b"".join([
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"; "
            f"filename=\"{filename}\"\r\nContent-Type: {mime}\r\n\r\n".encode(),
            content,
            f"\r\n--{boundary}--\r\n".encode(),
        ])
        headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
    elif payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"

    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=DEFAULT_TIMEOUT) as response:
            raw = response.read().decode("utf-8", "replace")
            return json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:400]
        raise DispatcherError(f"HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise DispatcherError(f"сеть недоступна: {exc.reason}") from exc


def login(cfg: dict) -> str:
    """Логин по логину/паролю, токен кешируется в настройках."""
    cached = str(cfg.get("dispatcher_token") or "").strip()
    if cached:
        return cached
    memory = cached_token(cfg)
    if memory:
        return memory
    username = str(cfg.get("dispatcher_login") or "").strip()
    password = str(cfg.get("dispatcher_password") or "").strip()
    if not username or not password:
        raise DispatcherError("не заданы логин и пароль диспетчера")
    data = _request(cfg, "POST", "/api/auth/login",
                    {"username": username, "password": password})
    token = str(data.get("token") or "")
    if not token:
        raise DispatcherError(f"вход не выполнен: {data.get('message') or data}")
    store_token(cfg, token)
    return token


def _api(cfg: dict, method: str, path: str, payload: dict | None = None) -> dict:
    token = login(cfg)
    try:
        return _request(cfg, method, path, payload, token=token)
    except DispatcherError as exc:
        if "HTTP 401" in str(exc) and cfg.get("dispatcher_login"):
            # токен мог истечь — входим заново
            data = _request(cfg, "POST", "/api/auth/login",
                            {"username": cfg.get("dispatcher_login"),
                             "password": cfg.get("dispatcher_password")})
            token = str(data.get("token") or "")
            if token:
                store_token(cfg, token)
                cfg["dispatcher_token"] = token
                cfg["dispatcher_refs"] = {}
                cfg["dispatcher_refs_at"] = 0
            return _request(cfg, method, path, payload, token=token)
        raise


def references(cfg: dict, force: bool = False) -> dict:
    """Реестры: отделы, принтеры, модели картриджей (кеш на час). Техника — equipment_list."""
    cached = cfg.get("dispatcher_refs") or {}
    stamp = float(cfg.get("dispatcher_refs_at") or 0)
    if not force and cached and time.time() - stamp < REFS_TTL:
        return cached

    refs = {}
    for key, path in (("departments", "/api/reference/departments"),
                      ("printers", "/api/reference/printers"),
                      ("cartridges", "/api/reference/cartridges")):
        try:
            data = _api(cfg, "GET", path)
            refs[key] = data.get("data") or data.get("Data") or data
        except DispatcherError as exc:
            print(f"[dispatcher] реестр {key}: {exc}")
            refs[key] = cached.get(key, [])
    return refs


def _norm(value: str) -> str:
    return "".join(ch for ch in str(value or "").lower() if ch.isalnum())


def match_cartridge(cfg: dict, model: str) -> dict | None:
    """Ищет модель картриджа в реестре (точное или частичное совпадение)."""
    if not model:
        return None
    needle = _norm(model)
    best = None
    for item in references(cfg).get("cartridges", []):
        name = str(item.get("modelName") or item.get("name") or item.get("model") or "")
        hay = _norm(name)
        if not hay:
            continue
        if hay == needle:
            return item
        if needle in hay or hay in needle:
            best = best or item
    return best


def match_printer(cfg: dict, model: str, room: str | None = None,
                  department_id: int | None = None) -> dict | None:
    needle = _norm(model)
    for item in references(cfg).get("printers", []):
        name = _norm(item.get("modelName") or item.get("model") or "")
        item_room = _norm(item.get("room") or "")
        if department_id and item.get("departmentId") not in (None, department_id):
            continue
        model_ok = (needle in name or name in needle) if needle else True
        room_ok = (item_room == _norm(room)) if room else True
        if model_ok and room_ok:
            return item
    return None


def printer_candidates(cfg: dict, model: str = "", room: str | None = None,
                       department_id: int | None = None) -> list:
    """Все подходящие принтеры отдела/кабинета; model — модель или инвентарный номер."""
    needle = _norm(model)
    out: list = []
    for item in references(cfg).get("printers", []):
        if department_id and item.get("departmentId") not in (None, department_id):
            continue
        item_room = _norm(item.get("room") or "")
        if room and item_room != _norm(room):
            continue
        name = _norm(item.get("modelName") or item.get("model") or "")
        inv = _norm(item.get("inventoryNumber") or "")
        if needle and not (needle in name or name in needle or (inv and needle in inv)):
            continue
        out.append(item)
    return out


def _printer_supports_cartridge(item: dict, cartridge_id: int) -> bool:
    if int(item.get("defaultCartridgeId") or 0) == cartridge_id:
        return True
    for supply in (item.get("supplies") or []):
        if int(supply.get("cartridgeModelId") or 0) == cartridge_id:
            return True
    return False


def resolve_cartridge_printer(cfg: dict, cartridge: dict, room: str | None,
                              department_id: int, printer: str | None = None,
                              printer_id: int | None = None) -> dict | None:
    """Выбирает принтер для заявки на картридж; при неоднозначности — ошибка со списком."""
    candidates = printer_candidates(cfg, "" if printer_id else (printer or ""), room, department_id)
    if printer_id:
        candidates = [c for c in candidates if int(c.get("id") or 0) == int(printer_id)]
    if len(candidates) == 1:
        return candidates[0]
    if len(candidates) > 1:
        cid = int(cartridge.get("id") or 0)
        fits = [c for c in candidates if _printer_supports_cartridge(c, cid)]
        if len(fits) == 1:
            return fits[0]
        if fits:
            candidates = fits
        labels = [f"{c.get('modelName') or c.get('model') or 'принтер'} (инв. {c.get('inventoryNumber') or '—'})"
                  for c in candidates]
        raise DispatcherError(
            f"несколько подходящих принтеров в кабинете «{room or ''}»: {'; '.join(labels)}. "
            f"Уточните, на каком именно принтере/МФУ нужно заменить картридж (модель и инвентарный номер), "
            f"и передайте printer или equipment_id выбранного принтера.")
    return None


def _department_id(cfg: dict, explicit: int | None) -> int:
    if explicit:
        return int(explicit)
    configured = cfg.get("dispatcher_department_id")
    if configured:
        return int(configured)
    refs = references(cfg).get("departments", [])
    if len(refs) == 1:
        return int(refs[0]["id"])
    raise DispatcherError(
        "не задан отдел диспетчера: укажите dispatcher_department_id или название")


def find_department(cfg: dict, name: str | None) -> int | None:
    if not name:
        return None
    needle = _norm(name)
    for item in references(cfg).get("departments", []):
        if _norm(item.get("name")) == needle:
            return int(item["id"])
    for item in references(cfg).get("departments", []):
        if needle and needle in _norm(item.get("name")):
            return int(item["id"])
    return None


def _require_department(cfg: dict, department: str | None) -> int:
    """Отдел из названия; если название не найдено — ошибка со списком отделов ITSM."""
    if department:
        found = find_department(cfg, department)
        if found:
            return found
        names = ", ".join(str(d.get("name")) for d in references(cfg).get("departments", []))
        raise DispatcherError(
            f"отдел «{department}» не найден в реестре ITSM. Уточните отдел у собеседника; "
            f"доступные отделы: {names}")
    return _department_id(cfg, None)


def department_name(cfg: dict, department_id: int) -> str:
    for d in references(cfg).get("departments", []):
        if int(d.get("id") or 0) == int(department_id or 0):
            return str(d.get("name") or f"#{department_id}")
    return f"#{department_id}"


def rooms_for(cfg: dict, department_id: int) -> list[dict]:
    """Справочник кабинетов отдела (DepartmentRooms ITSM)."""
    data = _api(cfg, "GET", f"/api/reference/rooms?departmentId={int(department_id)}")
    return data.get("data") or data.get("Data") or []


def all_rooms(cfg: dict) -> list[dict]:
    """Все кабинеты всех отделов (GET /api/reference/rooms без departmentId)."""
    data = _api(cfg, "GET", "/api/reference/rooms")
    return data.get("data") or data.get("Data") or []


def checked_room(cfg: dict, department_id: int, room: str | None) -> str:
    """Кабинет должен быть в справочнике отдела. Возвращает каноническое название."""
    value = (room or "").strip()
    label = department_name(cfg, department_id)
    try:
        rooms = rooms_for(cfg, department_id)
    except DispatcherError as exc:
        print(f"[dispatcher] справочник кабинетов недоступен: {exc}")
        return value
    names = [str(r.get("roomNumber") or "").strip() for r in rooms if str(r.get("roomNumber") or "").strip()]
    if not names:
        return value or "—"
    if not value or value in ("—", "-"):
        raise DispatcherError(
            f"не указан кабинет. Кабинеты отдела «{label}»: {', '.join(names)}")
    needle = _norm(value)
    for name in names:
        if _norm(name) == needle:
            return name
    for name in names:
        hay = _norm(name)
        if hay and (needle in hay or hay in needle):
            return name
    raise DispatcherError(
        f"кабинет «{value}» не найден в справочнике отдела «{label}». "
        f"Уточните кабинет у собеседника; доступные кабинеты: {', '.join(names)}")


def create_cartridge_request(cfg: dict, *, room: str, model: str,
                             description: str, priority: str = "normal",
                             issue_type: int = 0, department: str | None = None,
                             printer: str | None = None,
                             printer_id: int | None = None) -> dict:
    cartridge = match_cartridge(cfg, model)
    if not cartridge:
        raise DispatcherError(
            f"модель «{model}» не найдена в реестре картриджей — выберите из реестра")
    dept_id = _require_department(cfg, department)
    room = checked_room(cfg, dept_id, room)
    equipment = resolve_cartridge_printer(cfg, cartridge, room, dept_id, printer=printer, printer_id=printer_id)
    payload = {
        "departmentId": dept_id,
        "room": room or "—",
        "printerId": int(equipment["id"]) if equipment else 0,
        "cartridgeModelId": int(cartridge["id"]),
        "issueType": int(issue_type),
        "priority": _priority(priority),
        "description": description[:500],
    }
    if not equipment:
        label = department_name(cfg, dept_id)
        dept_printers = [str(p.get("modelName") or "") for p in references(cfg).get("printers", [])
                         if int(p.get("departmentId") or 0) == int(dept_id)]
        if not dept_printers:
            raise DispatcherError(
                f"в отделе «{label}» (кабинет «{room}») в реестре ITSM нет ни одного принтера. "
                f"Модель и фото уточнять бесполезно: принтер нужно добавить в реестр оборудования ITSM "
                f"(это делает администратор). Сообщи об этом пользователю и НЕ задавай повторный вопрос "
                f"про модель или фото наклейки.")
        raise DispatcherError(
            f"принтер не найден в реестре отдела «{label}» — уточните модель/кабинет. "
            f"Принтеры отдела: {', '.join(dept_printers)}")
    data = _api(cfg, "POST", "/api/cartridge-requests", payload)
    result = _created(data, "cartridge")
    result["url"] = f"{_base(cfg)}/CartridgeRequests/Details/{result['id']}"
    # Для проверки остатка и авто-закупки
    result["cartridge_model_id"] = int(cartridge["id"])
    result["cartridge_name"] = str(cartridge.get("modelName") or model)
    result["department_id"] = int(dept_id)
    result["room"] = room
    result["printer_id"] = int(equipment["id"]) if equipment else 0
    return result


def inventory_summary(cfg: dict) -> dict:
    """Остатки склада по моделям картриджей (inStock уже за вычетом резервов)."""
    data = _api(cfg, "GET", "/api/inventory/summary")
    return data.get("data") or data.get("Data") or {}


def stock_for(cfg: dict, cartridge_model_id: int) -> dict | None:
    """Строка склада для модели картриджа; None — если склад недоступен/модель не найдена."""
    try:
        summary = inventory_summary(cfg)
    except DispatcherError as exc:
        print(f"[dispatcher] склад недоступен: {exc}")
        return None
    for item in summary.get("items", []) or []:
        if int(item.get("id") or 0) == int(cartridge_model_id or 0):
            return item
    return None


def create_procurement_request(cfg: dict, *, department_id: int, cartridge_model_id: int,
                               quantity: int, justification: str,
                               priority: str = "normal",
                               source_cartridge_request_id: object = None) -> dict:
    """Создаёт заявку на закупку картриджей (партия, категория 4) через /api/procurement-requests."""
    quantity = int(quantity)
    if quantity < 1:
        raise DispatcherError("количество для закупки должно быть не меньше 1")
    payload = {
        "departmentId": int(department_id),
        "category": 4,  # ProcurementCategory.CartridgeBatch
        "quantity": quantity,
        "justification": (justification or "")[:1000],
        "priority": _priority(priority),
        "items": [{"cartridgeModelId": int(cartridge_model_id), "quantity": quantity}],
    }
    try:
        source_id = int(source_cartridge_request_id or 0)
        if source_id > 0:
            payload["sourceCartridgeRequestId"] = source_id
    except (TypeError, ValueError):
        pass
    data = _api(cfg, "POST", "/api/procurement-requests", payload)
    result = _created(data, "procurement")
    result["url"] = f"{_base(cfg)}/ProcurementRequests/Details/{result['id']}"
    result["quantity"] = quantity
    return result


def equipment_list(cfg: dict, department_id: int | None = None) -> list:
    """Техника подразделения (или вся видимая) из /api/equipment — обходит все страницы."""
    out: list = []
    page = 1
    while page <= 50:
        path = f"/api/equipment?pageSize=200&page={page}"
        if department_id:
            path += f"&departmentId={int(department_id)}"
        data = _api(cfg, "GET", path)
        out.extend(data.get("data") or data.get("Data") or [])
        if not (data.get("pagination") or {}).get("hasNext"):
            break
        page += 1
    return out


def match_equipment(cfg: dict, department_id: int, model: str, room: str | None = None) -> dict | None:
    """Находит технику отдела по модели (и кабинету) из реестра."""
    needle = _norm(model)
    if not needle:
        return None
    for e in equipment_list(cfg, department_id):
        name = _norm(e.get("model") or e.get("modelName") or "")
        if not name:
            continue
        if needle in name or name in needle:
            if not room or _norm(e.get("room")) == _norm(room):
                return e
    return None


def move_equipment(cfg: dict, equipment_id: int, target_department_id: int,
                   target_room: str, comment: str = "", move_attached: bool = True) -> dict:
    """Перемещение техники в другой отдел/кабинет с актом (POST /api/equipment/{id}/move)."""
    payload = {
        "targetDepartmentId": int(target_department_id),
        "targetRoom": target_room,
        "moveAttached": bool(move_attached),
        "comment": (comment or "")[:500] or None,
    }
    data = _api(cfg, "POST", f"/api/equipment/{int(equipment_id)}/move", payload)
    if data.get("success") is False:
        raise DispatcherError(str(data.get("message") or "ITSM отклонил перемещение"))
    result = data.get("data") or {}
    print(f"[dispatcher] перемещение equipment={equipment_id} -> {result.get('toDepartmentName')}, "
          f"{result.get('toRoom')}, акт {result.get('actNumber')}")
    return result


def create_repair_request(cfg: dict, *, room: str, description: str,
                          equipment_title: str = "", priority: str = "normal",
                          equipment_id: int | None = None,
                          department: str | None = None,
                          request_type: int = 0, category: int = 0,
                          inventory_number: str | None = None,
                          serial_number: str | None = None) -> dict:
    dept_id = _require_department(cfg, department)
    room = checked_room(cfg, dept_id, room)
    # Для установки (requestType=3) не ищем и не передаём equipmentId: ITSM иначе
    # переведёт найденную единицу в «На диагностике» (R-8, 23.12.2026).
    if not equipment_id and equipment_title and int(request_type) != 3:
        try:
            matched = match_equipment(cfg, dept_id, equipment_title, room)
            if matched:
                equipment_id = matched.get("id")
        except DispatcherError as exc:
            print(f"[dispatcher] поиск техники: {exc}")
    payload = {
        "departmentId": dept_id,
        "room": room or "—",
        "equipmentId": int(equipment_id) if equipment_id else None,
        "equipmentTitle": (equipment_title or "")[:200] or None,
        "equipmentCategory": int(category),
        "requestType": int(request_type),
        "priority": _priority(priority),
        "faultDescription": description[:1000],
        "inventoryNumber": (inventory_number or "").strip()[:50] or None,
        "serialNumber": (serial_number or "").strip()[:100] or None,
    }
    data = _api(cfg, "POST", "/api/repair-requests", payload)
    result = _created(data, "repair")
    result["url"] = f"{_base(cfg)}/RepairRequests/Details/{result['id']}"
    return result


def _priority(value: str) -> int:
    return {"low": 0, "normal": 1, "high": 2, "critical": 3}.get(str(value).lower(), 1)


def _created(data: dict, kind: str) -> dict:
    payload = data.get("data") or data.get("Data") or {}
    number = payload.get("requestNumber") or payload.get("number")
    request_id = payload.get("id")
    if data.get("success") is False:
        raise DispatcherError(str(data.get("message") or "диспетчер отклонил заявку"))
    print(f"[dispatcher] заявка {kind} создана: {number or request_id}")
    return {"id": str(request_id or ""), "number": str(number or ""),
            "url": "", "raw": data}


def list_repair_requests(cfg: dict) -> list:
    """Все заявки на ремонт (включая закрытые) для трекинга статусов."""
    out = []
    page = 1
    while page <= 10:
        data = _api(cfg, "GET", f"/api/repair-requests?scope=all&page={page}")
        out.extend(data.get("data") or [])
        if not (data.get("pagination") or {}).get("hasNext"):
            break
        page += 1
    return out


def _list_all(cfg: dict, path: str) -> list:
    """Все страницы списка заявок ITSM."""
    out = []
    page = 1
    while page <= 10:
        data = _api(cfg, "GET", f"{path}?page={page}")
        out.extend(data.get("data") or [])
        if not (data.get("pagination") or {}).get("hasNext"):
            break
        page += 1
    return out


def list_cartridge_requests(cfg: dict) -> list:
    return _list_all(cfg, "/api/cartridge-requests")


def list_procurement_requests(cfg: dict) -> list:
    return _list_all(cfg, "/api/procurement-requests")


def list_equipment_events(cfg: dict) -> list:
    """История событий техники (R-7.2): /api/equipment-events?afterId=...; 404 → пустой список."""
    out = []
    after = 0
    for _ in range(50):
        data = _api(cfg, "GET", f"/api/equipment-events?afterId={after}&pageSize=200")
        items = data.get("data") or []
        out.extend(items)
        if not (data.get("pagination") or {}).get("hasNext") or not items:
            break
        after = max(int(i.get("id") or 0) for i in items) or after
        if after <= 0:
            break
    return out


def ping(cfg: dict) -> dict:
    ok, reason = enabled(cfg)
    if not ok:
        return {"ok": False, "error": reason}
    try:
        login(cfg)
        refs = references(cfg, force=True)
        return {"ok": True, "departments": len(refs.get("departments", [])),
                "printers": len(refs.get("printers", [])),
                "cartridges": len(refs.get("cartridges", []))}
    except DispatcherError as exc:
        return {"ok": False, "error": str(exc)}
