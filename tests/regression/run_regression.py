#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Регрессионный стенд Asist24 (оффлайн, без прод-данных и без LLM).

Запуск:  python tools/regression/run_regression.py

Что делает:
  * поднимает мок ITSM на локальном порту из fixtures/itsm_snapshot.json
    (departments, printers, cartridges, rooms, equipment — снимок 19.12.2026);
  * открывает временную БД Asist24 (схема из app.init_db());
  * гоняет сценарии из реальных инцидентов: поиск по реестрам, «приветствие — не ответ»,
    повторные уточнения, закрытие answered-диалогов, пагинация equipment, re-login;
  * печатает PASS/FAIL по каждому кейсу и сводку. Код возврата 1, если что-то упало.

Добавлять кейсы — в список TESTS ниже (функция без аргументов, assert'ы внутри).
"""
import json
import shutil
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]           # D:\Asist
sys.path.insert(0, str(ROOT / "assistant"))

import app          # noqa: E402
import dispatcher   # noqa: E402

SNAPSHOT = json.loads((HERE / "fixtures" / "itsm_snapshot.json").read_text(encoding="utf-8"))
SEEN_PATHS = []
TMP = None
CFG = None
REPAIR_REQUESTS = []

# ---------------------------------------------------------------- мок ITSM


class ItsmHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        return

    def _json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path == "/api/auth/login":
            return self._json(200, {"success": True, "token": "mock-token"})
        if self.path == "/api/repair-requests":
            length = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            except Exception:
                body = {}
            if (not body.get("departmentId") or not str(body.get("room") or "").strip()
                    or not str(body.get("faultDescription") or "").strip()):
                return self._json(400, {"success": False, "message": "Заполните отдел, кабинет и описание поломки."})
            rec = {"id": 1000 + len(REPAIR_REQUESTS),
                   "requestNumber": "REP-2026-%04d" % (len(REPAIR_REQUESTS) + 1),
                   "createdAt": "2026-12-20T09:00:00", "departmentId": body.get("departmentId"),
                   "departmentName": "Офис", "room": body.get("room"), "equipmentId": body.get("equipmentId"),
                   "equipmentTitle": body.get("equipmentTitle"), "stage": 0, "stageName": "Новая",
                   "isClosed": False, "faultDescription": body.get("faultDescription"),
                   "requestType": body.get("requestType"),
                   "equipmentCategory": body.get("equipmentCategory"),
                   "inventoryNumber": body.get("inventoryNumber"), "serialNumber": body.get("serialNumber")}
            REPAIR_REQUESTS.append(rec)
            return self._json(200, {"success": True, "data": rec,
                                    "message": "Заявка " + rec["requestNumber"] + " зарегистрирована"})
        return self._json(404, {"success": False, "message": "not found"})

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        SEEN_PATHS.append(u.path)

        def ok(data):
            return self._json(200, {"success": True, "data": data})

        if u.path == "/api/reference/departments":
            return ok(SNAPSHOT["departments"])
        if u.path == "/api/reference/printers":
            return self._json(200, {"success": True, "data": SNAPSHOT["printers"]})
        if u.path == "/api/reference/cartridges":
            return ok(SNAPSHOT["cartridges"])
        if u.path == "/api/reference/rooms":
            rooms = SNAPSHOT["rooms"]
            if "departmentId" in q:
                dep = int(q["departmentId"][0])
                rooms = [r for r in rooms if int(r.get("departmentId") or 0) == dep]
            return ok(rooms)
        if u.path == "/api/repair-requests":
            return self._json(200, {"success": True, "data": list(REPAIR_REQUESTS),
                                    "pagination": {"page": 1, "pageSize": 50, "totalCount": len(REPAIR_REQUESTS),
                                                   "totalPages": 1, "hasNext": False}})
        if u.path == "/api/equipment":
            items = list(SNAPSHOT["equipment"])
            if "departmentId" in q:
                dep = int(q["departmentId"][0])
                items = [e for e in items if int(e.get("departmentId") or 0) == dep]
            if q.get("search"):
                s = q["search"][0].lower()
                items = [e for e in items if s in " ".join(str(e.get(k) or "") for k in ("model", "room", "inventoryNumber")).lower()]
            try:
                page = int(q.get("page", ["1"])[0])
                page_size = int(q.get("pageSize", ["50"])[0])
            except ValueError:
                return self._json(400, {"success": False, "message": "bad page"})
            page = max(1, page)
            page_size = max(1, min(200, page_size))
            total = len(items)
            start = (page - 1) * page_size
            chunk = items[start:start + page_size]
            return self._json(200, {
                "success": True,
                "data": chunk,
                "pagination": {"page": page, "pageSize": page_size, "totalCount": total,
                               "totalPages": (total + page_size - 1) // page_size,
                               "hasNext": start + page_size < total},
            })
        return self._json(404, {"success": False, "message": "not found"})


# ---------------------------------------------------------------- окружение


def setup():
    global TMP, CFG
    TMP = Path(tempfile.mkdtemp(prefix="asist-regression-"))
    (TMP / "attachments").mkdir()
    app.DATA = TMP
    app.CONFIG_FILE = TMP / "config.json"
    app.DB_FILE = TMP / "assistant.db"
    app.ATTACH_DIR = TMP / "attachments"
    app.init_db()

    server = ThreadingHTTPServer(("127.0.0.1", 0), ItsmHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    CFG = {
        "dispatcher_enabled": True,
        "dispatcher_url": f"http://127.0.0.1:{port}",
        "dispatcher_login": "asist",
        "dispatcher_password": "mock",
        "dispatcher_token": "",
        "dispatcher_department_id": 0,
        "procurement_quantity": 3,
    }
    # все функции app читают конфиг через load_config — подменяем на тестовый словарь
    app.load_config = lambda: CFG
    return server


# ---------------------------------------------------------------- кейсы


def search(query):
    return app.tool_search_registry({"query": query, "limit": 50})


def test_search_buhgalteria_room_to_department():
    """Инцидент 18.12: «бухгалтерия» — это кабинет отдела Офис, а не отдел."""
    res = search("бухгалтерия")["results"]
    assert res, "пусто"
    top = res[0]
    assert top["type"] == "room" and top["name"] == "Бухгалтерия", top
    assert top.get("departmentName") == "Офис", top


def test_search_dahadaeva_departments():
    names = {r["name"] for r in search("Дахадаева")["results"] if r["type"] == "department"}
    for exp in ("Офис", "Клиника", "Оптика Очевидно МАХ"):
        assert exp in names, (exp, names)


def test_search_p1102_equipment_184():
    res = search("P1102")["results"]
    hit = [r for r in res if r["type"] == "equipment" and r.get("id") == 184]
    assert hit and hit[0].get("room") == "Бухгалтерия", res[:5]


def test_search_ce285a_cartridge():
    names = {r["name"] for r in search("CE285A")["results"] if r["type"] == "cartridge"}
    assert "CE285A" in names, names


def test_search_inventory_number():
    res = search("INV-2026-00183")["results"]
    assert any(r["type"] == "equipment" and r.get("id") == 184 for r in res), res[:5]


def test_search_department_office():
    res = search("Офис")["results"]
    assert any(r["type"] == "department" and r.get("name") == "Офис" for r in res)


def test_search_printer_models():
    res = search("EPSON")["results"]
    assert any(r["type"] == "printer" for r in res), res[:5]


def test_search_by_organization():
    for org in ("Глаз Алмаз", "Детский Абилити Центр"):
        res = search(org)["results"]
        depts = [r for r in res if r["type"] == "department"]
        assert depts, (org, res[:5])
        assert any(r.get("organizationName") == org for r in depts), (org, depts[:2])
    res = search("Дана")["results"]
    assert any(r["type"] == "department" and r.get("organizationName") == "Дана" for r in res)


def test_web_search_parser():
    html = (
        '<a rel="nofollow" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.ru%2Fcart&rut=1" '
        "class='result-link'>Картридж CE285A</a>"
        "<td class='result-snippet'><b>CE285A</b> цена от 669 рублей</td>"
    )
    r = app._parse_ddg_lite(html, 5)
    assert r and r[0]["url"] == "https://example.ru/cart" and "669" in r[0]["snippet"], r


def test_web_whitelist():
    assert app._web_store("https://www.dns-shop.ru/catalog/x") == "DNS"
    assert app._web_store("https://market.yandex.ru/product/1") == "Яндекс Маркет"
    assert app._web_store("https://www.avito.ru/x") == "Авито"
    assert app._web_store("https://www.ozon.ru/x") == "Ozon"
    assert app._web_store("https://www.wildberries.ru/x") == "Wildberries"
    assert app._web_store("https://www.idealo.de/x") == ""


def test_parse_yandex_market():
    page = ('<div data-zone-data="{&quot;type&quot;:&quot;offer&quot;,&quot;price&quot;:440,'
            '&quot;title&quot;:&quot;Картридж CE285A&quot;,&quot;modelId&quot;:5741407352}"></div>')
    r = app._parse_yandex_market(page, 5)
    assert r and r[0]["snippet"].startswith("цена 440") and "5741407352" in r[0]["url"], r


def test_web_price_value():
    assert app._web_price_value("цена 440 ₽ · Яндекс Маркет") == 440
    assert app._web_price_value("цена от 669 рублей") == 669
    assert app._web_price_value("от 1 216 ₽") == 1216
    assert app._web_price_value("нет цены") is None


def test_analyze_pending_skips_chats():
    conn = app.db()
    conn.execute(
        "INSERT INTO messages (source, ext_id, ts, sender, sender_name, subject, body, folder, attachments, analyzed, created_at) "
        "VALUES ('whatsapp','reg-wa-test','2026-12-22T10:00:00Z','Test','Test','WhatsApp: reg-test@lid','тест','whatsapp','',0,'2026-12-22T10:00:00')")
    conn.commit()
    app.analyze_pending(limit=5)
    row = conn.execute("SELECT analyzed FROM messages WHERE ext_id='reg-wa-test'").fetchone()
    assert row["analyzed"] == 0, dict(row)


def test_clarification_marks_messages_analyzed():
    conn = app.db()
    cur = conn.execute(
        "INSERT INTO messages (source, ext_id, ts, sender, sender_name, subject, body, folder, attachments, analyzed, created_at) "
        "VALUES ('whatsapp','reg-clar-test','2026-12-22T10:00:00Z','T','T','WhatsApp: reg-clar@lid','тест','whatsapp','',0,'2026-12-22T10:00:00')")
    mid = cur.lastrowid
    conn.commit()
    orig = app._send_to_bridge
    app._send_to_bridge = lambda *a, **k: {"ok": True, "id": "m"}
    try:
        app.tool_send_clarification({"messenger": "whatsapp", "chat_id": "reg-clar@lid",
                                     "question": "Какой отдел?", "original_message_id": mid})
        assert conn.execute("SELECT analyzed FROM messages WHERE id=?", (mid,)).fetchone()["analyzed"] == 1
    finally:
        app._send_to_bridge = orig


def test_chat_topic_filter():
    assert app._chat_topic_relevant("картридж закончился")
    assert app._chat_topic_relevant("принтер не печатает")
    assert app._chat_topic_relevant("компьютер не включается")
    assert app._chat_topic_relevant("тонера нет")
    assert app._chat_topic_relevant("заправить чернила")
    assert app._chat_topic_relevant("не печатает")
    assert not app._chat_topic_relevant("он запечатанный")
    assert app._chat_topic_relevant("бумага застряла")
    assert not app._chat_topic_relevant("Свет дали")
    assert not app._chat_topic_relevant("спасибо")
    assert not app._chat_topic_relevant("да")
    conn = app.db()
    cur = conn.execute(
        "INSERT INTO messages (source, ext_id, ts, sender, sender_name, subject, body, folder, attachments, analyzed, created_at) "
        "VALUES ('whatsapp','reg-topic-test','2026-12-22T10:00:00Z','T','T','WhatsApp: reg-topic@lid','Свет дали','whatsapp','',0,'2026-12-22T10:00:00')")
    mid = cur.lastrowid
    conn.commit()
    app._skip_irrelevant_chat_messages(conn)
    assert conn.execute("SELECT analyzed FROM messages WHERE id=?", (mid,)).fetchone()["analyzed"] == 1


def test_clean_outgoing_text():
    assert app._clean_outgoing_text("Понял 🙂") == "Понял"
    c = app._clean_outgoing_text("Отправил заявку. Чем могу помочь ещё?")
    assert "помочь" not in c and "Отправил заявку" in c, c
    assert "обращайтесь" not in app._clean_outgoing_text("Готово. Обращайтесь!")
    assert "эмодзи" not in app._clean_outgoing_text("Готово 👍")


def test_dismiss_is_soft():
    conn = app.db()
    cur = conn.execute(
        "INSERT INTO messages (source, ext_id, ts, sender, sender_name, subject, body, folder, attachments, analyzed, created_at) "
        "VALUES ('whatsapp','reg-dismiss-test','2026-12-23T10:31:09Z','.','.','WhatsApp: reg-dismiss@lid','нашли монитор','whatsapp','',0,'2026-12-23T10:31:09')")
    mid = cur.lastrowid
    conn.commit()
    app.tool_dismiss_message({"msg_id": mid})
    row = conn.execute("SELECT hidden, analyzed FROM messages WHERE id=?", (mid,)).fetchone()
    assert row is not None and row["hidden"] == 1 and row["analyzed"] == 1, dict(row) if row else None


def _new_dialog(chat_id, question="Q?", messenger="whatsapp"):
    conn = app.db()
    cur = conn.execute(
        "INSERT INTO dialogs (original_msg_id, messenger, chat_id, question, status, created_at) VALUES (0, ?, ?, ?, 'pending', ?)",
        (messenger, chat_id, question, app.now_iso()))
    conn.commit()
    return cur.lastrowid


def _dialog(did):
    return app.db().execute("SELECT * FROM dialogs WHERE id=?", (did,)).fetchone()


def test_greeting_is_not_answer():
    """Инцидент 12.12: «Рашид здравствуйте» не должно закрывать вопрос."""
    did = _new_dialog("reg-greet@lid")
    n = app._match_dialogs(app.db(), "whatsapp", "reg-greet@lid", "Рашид здравствуйте", 1)
    assert n == 0 and _dialog(did)["status"] == "pending", (_dialog(did)["status"], n)


def test_filler_is_not_answer():
    did = _new_dialog("reg-filler@lid")
    for text in ("Ок", "Сейчас", "да", "+"):
        assert app._match_dialogs(app.db(), "whatsapp", "reg-filler@lid", text, 2) == 0
    assert _dialog(did)["status"] == "pending"


def test_substantive_answer_closes_dialog():
    did = _new_dialog("reg-answer@lid")
    n = app._match_dialogs(app.db(), "whatsapp", "reg-answer@lid", "hp laserjet p1102\nв бухглатерии", 3)
    d = _dialog(did)
    assert n == 1 and d["status"] == "answered" and "p1102" in d["answer"], dict(d)


def test_office_room_answer_closes_dialog():
    did = _new_dialog("reg-office@lid")
    n = app._match_dialogs(app.db(), "whatsapp", "reg-office@lid", "Офис, дахадаева 2 этаж, бухгалтерия", 4)
    assert n == 1 and _dialog(did)["status"] == "answered"


def test_counter_question_is_answer():
    """«а какие есть?» — реплика собеседника, диалог считается отвеченным (агент решает дальше)."""
    did = _new_dialog("reg-counter@lid")
    n = app._match_dialogs(app.db(), "whatsapp", "reg-counter@lid", "а какие есть?", 5)
    assert n == 1 and _dialog(did)["status"] == "answered"


def test_clarification_duplicate_guard():
    """Не задавать новый вопрос, пока висит открытый по этому чату."""
    calls = []
    orig = app._send_to_bridge
    app._send_to_bridge = lambda cfg, messenger, chat_id, text: calls.append(text) or {"ok": True, "id": "m1"}
    try:
        r1 = app.tool_send_clarification({"messenger": "whatsapp", "chat_id": "reg-dup@lid", "question": "Первый вопрос?"})
        assert r1["status"] == "pending" and len(calls) == 1
        r2 = app.tool_send_clarification({"messenger": "whatsapp", "chat_id": "reg-dup@lid", "question": "Второй вопрос?"})
        assert r2.get("duplicate") and r2["dialog_id"] == r1["dialog_id"], r2
        assert len(calls) == 1, "повторный вопрос не должен уходить в чат"
    finally:
        app._send_to_bridge = orig


def test_new_clarification_closes_answered_dialog():
    """Инцидент 18.12 (петля): новый вопрос закрывает старый answered-диалог."""
    conn = app.db()
    old = conn.execute("SELECT id FROM dialogs WHERE chat_id='reg-dup@lid' ORDER BY id DESC LIMIT 1").fetchone()["id"]
    conn.execute("UPDATE dialogs SET status='answered' WHERE id=?", (old,))
    conn.commit()
    calls = []
    orig = app._send_to_bridge
    app._send_to_bridge = lambda cfg, messenger, chat_id, text: calls.append(text) or {"ok": True, "id": "m2"}
    try:
        r = app.tool_send_clarification({"messenger": "whatsapp", "chat_id": "reg-dup@lid", "question": "Уточните, пожалуйста, отдел?"})
        assert r["dialog_id"] != old and len(calls) == 1, r
        assert _dialog(old)["status"] == "expired", _dialog(old)["status"]
    finally:
        app._send_to_bridge = orig


def test_references_no_legacy_equipment_call():
    """R-4: references() не должен дёргать /api/reference/equipment."""
    SEEN_PATHS.clear()
    dispatcher.references(CFG, force=True)
    assert not any("reference/equipment" in p for p in SEEN_PATHS), SEEN_PATHS


def test_equipment_list_covers_all_200():
    """R-3: пагинация — видим все 200 единиц техники."""
    got = dispatcher.equipment_list(CFG)
    assert len(got) == len(SNAPSHOT["equipment"]) == 200, len(got)


def test_equipment_list_page_loop_unit():
    """R-3 unit: при hasNext=True обходим все страницы (pageSize=200)."""
    calls = []
    orig = dispatcher._api

    def fake(cfg, method, path, payload=None):
        calls.append(path)
        if "page=1" in path:
            return {"data": [{"id": 1}], "pagination": {"hasNext": True}}
        return {"data": [{"id": 2}], "pagination": {"hasNext": False}}

    dispatcher._api = fake
    try:
        assert [e["id"] for e in dispatcher.equipment_list(CFG)] == [1, 2]
        assert all("pageSize=200" in c for c in calls), calls
    finally:
        dispatcher._api = orig


def test_relogin_updates_token_and_cache():
    """R-5: при 401 перелогин обновляет токен в cfg и сбрасывает кэш ссылок."""
    seen = []

    def fake_request(cfg, method, path, payload=None, token=None):
        seen.append((path, token))
        if path == "/api/auth/login":
            return {"token": "NEW"}
        if token == "OLD":
            raise dispatcher.DispatcherError("HTTP 401: unauthorized")
        return {"data": []}

    orig = dispatcher._request
    dispatcher._request = fake_request
    cfg = {"dispatcher_login": "asist", "dispatcher_password": "x", "dispatcher_token": "OLD",
           "dispatcher_refs": {"stale": 1}, "dispatcher_refs_at": 123}
    try:
        assert dispatcher._api(cfg, "GET", "/api/equipment?page=1") == {"data": []}
        assert cfg["dispatcher_token"] == "NEW" and cfg["dispatcher_refs"] == {} and cfg["dispatcher_refs_at"] == 0
    finally:
        dispatcher._request = orig


def test_history_search_prefix_and_fallback():
    """RAG: префиксы под морфологию (жалобы→жалоба) + LIKE-fallback по подстроке (1102→P1102)."""
    conn = app.db()
    conn.execute("DELETE FROM itsm_docs")
    conn.execute("DELETE FROM itsm_fts")
    conn.execute(
        "INSERT INTO itsm_docs (doc_key, kind, number, title, body, document_date, status, url) "
        "VALUES ('test:1','repair','REP-1','Ремонт принтера HP LaserJet P1102','Жалоба: не работает после замены картриджа CE285A','2026-12-19','Новая','')")
    conn.execute(
        "INSERT INTO itsm_fts (doc_key, title, body) VALUES ('test:1','Ремонт принтера HP LaserJet P1102','Жалоба: не работает после замены картриджа CE285A')")
    conn.commit()
    r = app.tool_search_itsm_history({"query": "жалобы"})
    assert r["count"] >= 1, r
    r2 = app.tool_search_itsm_history({"query": "1102"})
    assert r2["count"] >= 1, r2
    r3 = app.tool_search_itsm_history({"query": "CE285A", "kind": "repair"})
    assert r3["count"] >= 1, r3


def test_repair_e2e_mock():
    """Ремонт end-to-end на моке: создание REP → трекинг → смена стадии → чат → закрытие."""
    REPAIR_REQUESTS.clear()
    conn = app.db()
    conn.execute("DELETE FROM ticket_tracking")
    conn.commit()
    sent = []
    orig = app._send_to_bridge
    app._send_to_bridge = lambda cfg, m, c, t: sent.append((m, c, t)) or {"ok": True}
    try:
        r = app.tool_create_dispatch_ticket({
            "type": "repair", "department": "Офис", "location": "Бухгалтерия",
            "model": "HP LaserJet P1102", "description": "Не печатает после замены картриджа",
            "chat_id": "reg-repair@lid", "messenger": "whatsapp", "ref": "reg-repair:1",
        })
        num = r.get("ticket_id") or ""
        assert num.startswith("REP-2026-"), r
        assert REPAIR_REQUESTS and REPAIR_REQUESTS[0].get("equipmentId") == 184, REPAIR_REQUESTS
        row = conn.execute("SELECT * FROM ticket_tracking WHERE number=?", (num,)).fetchone()
        assert row and row["ticket_kind"] == "repair" and row["closed"] == 0, dict(row) if row else None

        c1 = app.check_ticket_statuses()
        assert c1["changed"] >= 1, c1
        REPAIR_REQUESTS[0]["stageName"] = "В работе"
        c2 = app.check_ticket_statuses()
        assert c2["changed"] >= 1, c2
        assert any("В работе" in t for _, _, t in sent), sent
        REPAIR_REQUESTS[0]["stageName"] = "Выполнена"
        REPAIR_REQUESTS[0]["isClosed"] = True
        c3 = app.check_ticket_statuses()
        assert c3["changed"] >= 1, c3
        assert conn.execute("SELECT closed FROM ticket_tracking WHERE number=?", (num,)).fetchone()["closed"] == 1
        r2 = app.tool_create_dispatch_ticket({
            "type": "repair", "department": "Офис", "location": "Бухгалтерия",
            "model": "HP LaserJet P1102", "description": "Установка: монитор BenQ",
            "chat_id": "reg-repair@lid", "messenger": "whatsapp", "ref": "reg-repair:3",
            "request_type": 3,
        })
        assert r2.get("ticket_id", "").startswith("REP-"), r2
        assert REPAIR_REQUESTS[-1].get("requestType") == 3, REPAIR_REQUESTS[-1]
        assert REPAIR_REQUESTS[-1].get("equipmentId") is None, REPAIR_REQUESTS[-1]
        r3 = app.tool_create_dispatch_ticket({
            "type": "repair", "department": "Офис", "location": "Бухгалтерия",
            "model": "Монитор BenQ", "description": "Установка монитора",
            "chat_id": "reg-repair@lid", "messenger": "whatsapp", "ref": "reg-repair:4",
            "request_type": 3,
        })
        assert REPAIR_REQUESTS[-1].get("equipmentCategory") == 2, REPAIR_REQUESTS[-1]  # monitor category 2
        r4 = app.tool_create_dispatch_ticket({
            "type": "repair", "department": "Офис", "location": "Бухгалтерия",
            "model": "Ноутбук Lenovo", "description": "Не включается",
            "chat_id": "reg-repair@lid", "messenger": "whatsapp", "ref": "reg-repair:5",
        })
        assert r4.get("ticket_id", "").startswith("REP-"), r4
        assert REPAIR_REQUESTS[-1].get("requestType") == 0
        assert REPAIR_REQUESTS[-1].get("equipmentCategory") == 7, REPAIR_REQUESTS[-1]
        r5 = app.tool_create_dispatch_ticket({
            "type": "repair", "department": "Офис", "location": "Бухгалтерия",
            "model": "Монитор BenQ", "description": "Установка монитора",
            "chat_id": "reg-repair@lid", "messenger": "whatsapp", "ref": "reg-repair:6",
            "request_type": 3, "inventory_number": "inv-REG-001", "serial_number": "SN-001",
        })
        assert r5.get("ticket_id", "").startswith("REP-"), r5
        assert REPAIR_REQUESTS[-1].get("inventoryNumber") == "inv-REG-001", REPAIR_REQUESTS[-1]
        assert REPAIR_REQUESTS[-1].get("serialNumber") == "SN-001", REPAIR_REQUESTS[-1]
        r6 = app.tool_create_dispatch_ticket({
            "type": "repair", "department": "Офис", "location": "Бухгалтерия",
            "model": "EPSON L3160", "equipment_id": 16, "description": "Замятие бумаги",
            "chat_id": "reg-repair@lid", "messenger": "whatsapp", "ref": "reg-repair:7",
        })
        assert r6.get("ticket_id", "").startswith("REP-"), r6
        assert REPAIR_REQUESTS[-1].get("equipmentId") == 16, REPAIR_REQUESTS[-1]
        # equipment_id 16 → category 0 из карточки (мок), хотя по тексту «EPSON L3160/Замятие бумаги» было бы 6
        assert REPAIR_REQUESTS[-1].get("equipmentCategory") == 0, REPAIR_REQUESTS[-1]
    finally:
        app._send_to_bridge = orig


def test_cartridge_printer_selection():
    """Картридж: при нескольких принтерах в кабинете выбор по картриджу/инв. номеру, иначе ошибка-список."""
    cb = next(c for c in SNAPSHOT["cartridges"] if c.get("modelName") == "CB435")
    ce = next(c for c in SNAPSHOT["cartridges"] if c.get("modelName") == "CE285A")
    cart_cb = dispatcher.match_cartridge(CFG, "CB435")
    cart_ce = dispatcher.match_cartridge(CFG, "CE285A")
    p = dispatcher.resolve_cartridge_printer(CFG, cart_cb, "Касса", 22)  # CB435 → id 98
    assert p and p["id"] == 98, p
    p2 = dispatcher.resolve_cartridge_printer(CFG, cart_ce, "Регистратура 1 этаж", 7)  # CE285A → id 33
    assert p2 and p2["id"] == 33, p2
    p3 = dispatcher.resolve_cartridge_printer(CFG, cart_cb, "Касса", 22, printer="INV-2026-00097")
    assert p3 and p3["id"] == 98, p3
    p4 = dispatcher.resolve_cartridge_printer(CFG, cart_cb, "Касса", 22, printer_id=98)
    assert p4 and p4["id"] == 98, p4
    try:
        dispatcher.resolve_cartridge_printer(CFG, cart_ce, "Касса", 22)
        raise AssertionError("ожидалась ошибка неоднозначности")
    except dispatcher.DispatcherError as exc:
        assert "несколько подходящих принтеров" in str(exc), str(exc)
        assert "INV-2026-00097" in str(exc) and "INV-2026-00099" in str(exc), str(exc)


TESTS = [
    ("search: бухгалтерия → кабинет Офиса", test_search_buhgalteria_room_to_department),
    ("search: Дахадаева → отделы", test_search_dahadaeva_departments),
    ("search: P1102 → техника 184 (Бухгалтерия)", test_search_p1102_equipment_184),
    ("search: CE285A → картридж", test_search_ce285a_cartridge),
    ("search: инв. номер INV-2026-00183", test_search_inventory_number),
    ("search: отдел Офис", test_search_department_office),
    ("search: принтеры EPSON", test_search_printer_models),
    ("диалог: приветствие — не ответ", test_greeting_is_not_answer),
    ("диалог: «ок/сейчас/да/+» — не ответ", test_filler_is_not_answer),
    ("диалог: «hp laserjet p1102…» — ответ", test_substantive_answer_closes_dialog),
    ("диалог: «Офис, бухгалтерия» — ответ", test_office_room_answer_closes_dialog),
    ("диалог: встречный вопрос — ответ", test_counter_question_is_answer),
    ("уточнения: дубль не отправляется", test_clarification_duplicate_guard),
    ("уточнения: новый вопрос закрывает answered", test_new_clarification_closes_answered_dialog),
    ("R-4: нет вызова /api/reference/equipment", test_references_no_legacy_equipment_call),
    ("R-3: equipment_list = 200 (пагинация)", test_equipment_list_covers_all_200),
    ("R-3 unit: обход страниц", test_equipment_list_page_loop_unit),
    ("R-5: re-login обновляет токен/кэш", test_relogin_updates_token_and_cache),
    ("RAG: префиксы + LIKE-fallback поиска истории", test_history_search_prefix_and_fallback),
    ("search: организации Глаз Алмаз / Детский Абилити Центр / Дана", test_search_by_organization),
    ("web_search: парсер DDG Lite (цена в сниппете, uddg→url)", test_web_search_parser),
    ("web_search: белый список 5 магазинов", test_web_whitelist),
    ("web_search: парсер Яндекс Маркета", test_parse_yandex_market),
    ("web_search: извлечение цены из сниппета", test_web_price_value),
    ("чаты: analyze_pending не трогает WhatsApp/Telegram (их ведёт DSH-агент)", test_analyze_pending_skips_chats),
    ("уточнение: сообщения чата помечаются analyzed=1 (нет цикла по pending)", test_clarification_marks_messages_analyzed),
    ("фильтр тем: только картридж/тонер/краска/принтер/компьютер", test_chat_topic_filter),
    ("исходящие: без эмодзи и дежурных любезностей", test_clean_outgoing_text),
    ("dismiss: мягкое скрытие (hidden=1), текст остаётся для контекста", test_dismiss_is_soft),
    ("РЕМОНТ e2e (мок): REP → трекинг → стадия → чат → закрытие", test_repair_e2e_mock),
    ("КАРТРИДЖ: выбор принтера среди нескольких в кабинете (по картриджу/инв.№), иначе ошибка-список", test_cartridge_printer_selection),
]


def main():
    server = setup()
    passed = failed = 0
    fails = []
    for name, fn in TESTS:
        try:
            fn()
            passed += 1
            print(f"  PASS  {name}")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            fails.append((name, repr(exc)))
            print(f"  FAIL  {name}: {exc!r}")
    server.shutdown()
    shutil.rmtree(TMP, ignore_errors=True)
    print(f"\nИтог: {passed}/{passed + failed} PASS" + (f", FAIL: {len(fails)}" if fails else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
