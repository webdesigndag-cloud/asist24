#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""analyze.py — семантический разбор сообщений (Email, WhatsApp, Telegram).

Роль: персональный ассистент по продуктивности. Классифицирует сообщение
(спам / информационное / задача / событие), извлекает суть, отправителя,
дедлайн, приоритет, категорию и формирует задачи для календаря.

Два режима:
  1) LLM (DeepSeek / Claude / Gemini) — если есть ключ;
  2) эвристика — если ключа нет или провайдер вернул ошибку.
"""

from __future__ import annotations

import json
import os
import re
import traceback
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

REQUEST_MARKERS = (
    "прошу", "просим", "просьба", "необходимо", "нужно", "требуется", "требуем",
    "подтвердите", "предоставьте", "пришлите", "направьте", "согласуйте",
    "оплатите", "заполните", "проверьте", "свяжитесь", "позвоните", "ответьте",
    "уточните", "исправьте", "подпишите", "загрузите", "перезвоните", "сообщите",
    "верните", "сдайте", "приложите", "укажите", "сделайте", "пожалуйста",
    "скинь", "скиньте", "пришли", "напиши", "напишите", "посмотри", "посмотрите",
    "проверь", "подтверди", "согласуй", "отправь", "отправьте", "уточни",
    "позвони", "передай", "передайте", "напомни",
    "prepare", "please", "send", "confirm", "approve", "review", "sign",
)

URGENT_MARKERS = (
    "срочно", "критично", "немедленно", "просроч", "штраф", "блокир", "авари",
    "asap", "urgent", "critical", "penalty", "overdue", "сегодня",
)

SPAM_MARKERS = (
    "отписаться", "unsubscribe", "реклама", "акция", "скидк", "распродаж",
    "промокод", "выиграл", "выигрыш", "кредит под", "заработок", "заработке",
    "казино", "ставки", "похудеть", "чудо-средство", "спам", "newsletter",
    "маркетинг", "вебинар бесплатно", "регистрация на вебинар",
)

FYI_MARKERS = (
    "уведомление", "уведомляем", "информируем", "напоминаем", "чек", "квитанц",
    "выписк", "заказ №", "доставк", "посылка", "зачислен", "списан",
    "подтверждение оплаты", "оплата прошла", "не отвечайте",
)

EVENT_MARKERS = (
    "встреча", "созвон", "совещани", "конференц", "вебинар", "собеседовани",
    "приглашаем", "календар", "zoom", "google meet", "telemost", "митинг",
    "планёрк", "планерк", "созвонимся", "встретимся",
)

FINANCE_MARKERS = (
    "оплат", "счёт", "счет", "счёт-фактур", "платёж", "платеж", "штраф",
    "налог", "бюджет", "деньги", "подписк", "возврат средств", "кредит",
    "зарплат", "аванс", "баланс",
)

HEALTH_MARKERS = (
    "врач", "анализ", "клиник", "здоров", "лекарств", "привив", "больниц",
    "стоматолог", "терапевт", "рецепт",
)

WORK_MARKERS = (
    "договор", "отчёт", "отчет", "проект", "клиент", "заказчик", "совещан",
    "задач", "смет", "акт", "презентац", "документ", "согласован", "тендер",
    "поставк", "контракт",
)

BOT_MARKERS = ("noreply", "no-reply", "donotreply", "do-not-reply", "bot",
               "notification", "notify", "robot", "mailer")

RISK_MARKERS = (
    "иначе", "в противном случае", "не сможем", "приведёт", "приведет",
    "риск", "претензи", "расторг", "приостанов", "отказ", "неустойк",
)

MONTHS = {
    "января": 1, "февраля": 2, "марта": 3, "апреля": 4, "мая": 5, "июня": 6,
    "июля": 7, "августа": 8, "сентября": 9, "октября": 10, "ноября": 11,
    "декабря": 12,
}

DATE_RE = re.compile(r"\b(\d{1,2})[.\-/](\d{1,2})(?:[.\-/](\d{2,4}))?\b")
DAY_MONTH_RE = re.compile(r"\b(\d{1,2})\s+(" + "|".join(MONTHS) + r")\b", re.I)
REL_RE = re.compile(r"\b(сегодня|завтра|послезавтра|в течение\s+(\d+)\s*(?:дн|дней|дня|рабочих))\b", re.I)
TIME_RE = re.compile(r"\b(?:в\s+)?([01]?\d|2[0-3])[:.]([0-5]\d)\b")
URL_RE = re.compile(r"https?://[^\s<>\")]+", re.I)

GREETING_RE = re.compile(
    r"^(здравствуйте|добрый день|добрый вечер|доброе утро|привет|"
    r"уважаемые|уважаемый|коллеги|доброго времени|с уважением|спасибо|благодарю)",
    re.I)

CATEGORY_LABELS = {
    "work": "Работа", "personal": "Личное", "finance": "Финансы",
    "health": "Здоровье", "other": "Прочее",
}
KIND_LABELS = {
    "spam": "Спам", "fyi": "Информационное", "task": "Задача", "event": "Встреча",
}


# ---------------------------------------------------------------- утилиты
def _sentences(text: str) -> list[str]:
    text = re.sub(r"\r", "", text or "")
    chunks = re.split(r"(?<=[.!?…])\s+|\n+", text)
    out = []
    for chunk in chunks:
        chunk = re.sub(r"\s+", " ", chunk).strip(" \t-–—•*")
        if len(chunk) >= 3:
            out.append(chunk)
    return out


def _fix_year(day: int, month: int, year: int | None, today: date) -> date | None:
    for candidate_year in ([year] if year else [today.year, today.year + 1]):
        if candidate_year is None:
            continue
        if candidate_year < 100:
            candidate_year += 2000
        try:
            candidate = date(candidate_year, month, day)
        except ValueError:
            continue
        if candidate >= today - timedelta(days=30):
            return candidate
    return None


def find_deadline(text: str, today: date) -> date | None:
    found: list[date] = []
    for match in DATE_RE.finditer(text or ""):
        day, month = int(match.group(1)), int(match.group(2))
        year = int(match.group(3)) if match.group(3) else None
        if 1 <= day <= 31 and 1 <= month <= 12:
            value = _fix_year(day, month, year, today)
            if value:
                found.append(value)
    for match in DAY_MONTH_RE.finditer(text or ""):
        value = _fix_year(int(match.group(1)), MONTHS[match.group(2).lower()], None, today)
        if value:
            found.append(value)
    for match in REL_RE.finditer(text or ""):
        word = match.group(1).lower()
        if word == "сегодня":
            found.append(today)
        elif word == "завтра":
            found.append(today + timedelta(days=1))
        elif word == "послезавтра":
            found.append(today + timedelta(days=2))
        elif match.group(2):
            found.append(today + timedelta(days=int(match.group(2))))
    return min(found) if found else None


def find_time(text: str) -> str | None:
    match = TIME_RE.search(text or "")
    if not match:
        return None
    return f"{int(match.group(1)):02d}:{match.group(2)}"


def _clean_action(sentence: str, chat: bool = False) -> str:
    text = sentence.strip(" .!?…")
    if chat:
        text = re.sub(r"^[^:\n]{1,40}:\s*", "", text)
    text = re.sub(r"^(итак|также|и ещё|и еще|кроме того)[,\s]+", "", text, flags=re.I)
    text = re.sub(
        r"^(прошу|просим|просьба|необходимо|нужно|требуется|требуем|пожалуйста)[,\s:]*",
        "", text, flags=re.I)
    text = re.sub(r"^(вас|вашу|ваш)\s+", "", text, flags=re.I)
    text = re.sub(r",?\s*(пожалуйста|плиз|будьте добры|заранее спасибо),?\s*", " ",
                  text, flags=re.I)
    text = re.sub(r"\s+", " ", text).strip(" ,—-")
    if not text:
        return sentence.strip(" .!?…")[:160]
    return text[0].upper() + text[1:]


def _hit(text: str, markers) -> bool:
    low = (text or "").lower()
    return any(marker in low for marker in markers)


# ---------------------------------------------------------------- эвристика
def heuristic(text: str, subject: str = "", sender: str = "", chat: bool = False,
              attachment_text: str = "") -> dict:
    today = date.today()
    body = (text or "")
    if attachment_text:
        body = body + "\n\n" + attachment_text
    sentences = _sentences(body)
    lowered = body.lower()

    spam_score = sum(1 for m in SPAM_MARKERS if m in lowered)
    fyi_score = sum(1 for m in FYI_MARKERS if m in lowered)
    event_score = sum(1 for m in EVENT_MARKERS if m in lowered)

    asks: list[str] = []
    for sentence in sentences:
        low = sentence.lower()
        if _hit(sentence, ("не нужно", "не требуется", "не надо", "нет необходимости")) and "?" not in sentence:
            continue
        if any(m in low for m in REQUEST_MARKERS) or ("?" in sentence and len(sentence) < 400):
            asks.append(_clean_action(sentence, chat))
    seen, uniq_asks = set(), []
    for ask in asks:
        key = ask.lower()[:80]
        if key not in seen:
            seen.add(key)
            uniq_asks.append(ask[:180])

    deadline = find_deadline(body, today)
    event_time = find_time(body)
    risks = [s for s in sentences if any(m in s.lower() for m in RISK_MARKERS)][:3]
    links = sorted(set(URL_RE.findall(body)))[:10]

    # --- классификация
    kind = "task"
    if spam_score >= 2:
        kind = "spam"
    elif event_score >= 1 and (event_time or deadline):
        kind = "event"
    elif fyi_score >= 1 and not uniq_asks:
        kind = "fyi"
    elif not uniq_asks and not deadline:
        kind = "fyi"

    # --- категория
    category = "work"
    if _hit(body, FINANCE_MARKERS):
        category = "finance"
    elif _hit(body, HEALTH_MARKERS):
        category = "health"
    elif not _hit(body, WORK_MARKERS) and _hit(body, ("семь", "дом", "друг", "отпуск", "билет")):
        category = "personal"

    # --- роль отправителя
    low_sender = (sender or "").lower()
    if any(marker in low_sender for marker in BOT_MARKERS):
        sender_role = "bot"
    elif any(marker in low_sender for marker in ("team", "support", "info", "sales", "hr")):
        sender_role = "colleague"
    else:
        sender_role = "unknown"

    if kind in ("spam", "fyi") and category not in ("finance", "health"):
        category = "other"

    if not uniq_asks:
        deadline = None

    # --- приоритет
    priority = "normal"
    if _hit(body, URGENT_MARKERS):
        priority = "high"
    if deadline:
        days_left = (deadline - today).days
        if days_left <= 1:
            priority = "high"
        elif days_left <= 7 and priority == "normal":
            priority = "medium"
    if kind == "spam" or kind == "fyi":
        priority = "low"
    if kind == "spam":
        uniq_asks = []

    meaningful = [s for s in sentences
                  if not GREETING_RE.match(s.strip()) and len(s) > 15
                  and not (chat and re.match(r"^(вы|me)\s*:", s.strip(), re.I))]
    if meaningful:
        summary = " ".join(meaningful[:2])[:320]
    elif sentences:
        summary = " ".join(sentences[:2])[:320]
    else:
        summary = subject or "(пустое сообщение)"

    event_start = None
    if kind == "event":
        day = deadline or today
        event_start = f"{day.isoformat()}T{event_time or '10:00'}"

    theses = [s for s in meaningful[:4]] or ([summary] if summary else [])
    steps_heuristic = uniq_asks[:4]
    return {
        "kind": kind,
        "summary": summary,
        "theses": theses,
        "task_title": steps_heuristic[0] if steps_heuristic else "",
        "steps": steps_heuristic,
        "asks": uniq_asks[:7],
        "actions": uniq_asks[:7],
        "risks": risks,
        "deadline": deadline.isoformat() if deadline else None,
        "priority": priority,
        "category": category,
        "sender_role": sender_role,
        "event_start": event_start,
        "event_end": None,
        "links": links,
        "engine": "heuristic",
    }


# ---------------------------------------------------------------- LLM
PROMPT = """Ты — продвинутый персональный ассистент и специалист по продуктивности.
Управляешь входящим потоком: Email, WhatsApp, Telegram. Проводишь семантический
анализ, выделяешь сущности и превращаешь сообщения в структурированный план
действий для календаря.

Верни СТРОГО JSON без пояснений и без markdown:
{
  "kind": "spam" | "fyi" | "task" | "event",
  "summary": "суть в одном предложении, по-русски",
  "theses": ["тезис 1", "тезис 2", "тезис 3"],
  "sender_role": "vip" | "colleague" | "client" | "bot" | "unknown",
  "category": "work" | "personal" | "finance" | "health" | "other",
  "priority": "high" | "medium" | "low" | "normal",
  "deadline": "YYYY-MM-DD" | null,
  "event_start": "YYYY-MM-DDTHH:MM" | null,
  "event_end": "YYYY-MM-DDTHH:MM" | null,
  "task_title": "короткое название задачи (глагол + объект) или null",
  "steps": ["этап 1", "этап 2", "этап 3"],
  "risks": ["последствия, если не сделать"]
}

Правила:
- spam: ТОЛЬКО нежелательная реклама, казино, «выигрыш», фишинг, мошенничество —
  actions пустой, priority low. Массовая отправка сама по себе НЕ делает письмо
  спамом: официальные рассылки госорганов (ФОМС, Минздрав, фонды), письма
  коллег, документы, счета и реквизиты — это fyi или task;
- fyi: официальные уведомления, письма «для ознакомления», чеки, доставка,
  документы без требования ответить — actions пустой, priority low или medium;
  если в письме просят «внедрить», «актуализировать», «сверить» — это task;
- event: есть дата/время встречи, звонка, приглашения — заполни event_start;
- task: есть просьба или требование — action items обязательны;
- дедлайн неявный вычисляй по контексту: «срочно»/«сегодня» = сегодня,
  «к концу недели» = ближайшая пятница, «на следующей неделе» = следующий вторник;
- deadline: заполняй только если дата или срок явно есть в письме или
  вложении («до 12.12.2026», «к пятнице», «в течение 5 дней»); не выдумывай
  срок и не подставляй сегодняшнюю дату из вежливости;
- priority high: ТОЛЬКО при прямой срочности — авария, простой, штраф,
  блокировка, срок сегодня/завтра, требование руководителя. Не ставь high
  «на всякий случай»: если срок в пределах недели — medium;
- medium: плановые задачи со сроком на этой или следующей неделе;
- low: неспешные просьбы, информационные письма, документы для ознакомления;
- theses: 3–6 коротких тезисов — о чём письмо по существу: кто, что,
  какие документы/цифры/требования, что изменилось. Тезисы информативнее
  summary: summary — одна фраза, theses — разбор по пунктам;
- task_title + steps: это ОДНА задача с этапами, а не набор отдельных задач.
  task_title — общее действие по письму («Внедрить требования ФОМС по
  подключению к ФПУМП»), steps — 2–5 конкретных этапов внутри неё;
  не включай очевидное («открыть файл», «прочитать письмо»);
- если во вложении есть требования, сроки, поручения или таблицы с данными —
  учитывай их при создании задач; при ссылке на файл указывай его имя;
- названия задач: глагол + объект, до 60 символов, без «нужно» и «прошу»;
- категория: деньги/счета/штрафы → finance, врач/аптека → health.

Сегодня: {today}.
Источник: {source}.
Отправитель: {sender}.
Тема: {subject}.

Текст сообщения:
{body}

Текст вложений (PDF/Word/Excel, извлечённый):
{attachments}
"""

PROVIDERS_ORDER = ("deepseek", "anthropic", "gemini")

LAST_ERROR = {"error": None, "at": None, "count": 0}


def _read_key(env_names, filename: str) -> str:
    for name in env_names:
        value = (os.environ.get(name) or "").strip()
        if value:
            return value
    path = BASE_DIR / filename
    if path.exists():
        try:
            return path.read_text(encoding="utf-8").strip()
        except OSError:
            return ""
    return ""


def render_prompt(**values) -> str:
    """Подстановка без str.format: в промпте есть JSON-скобки."""
    result = PROMPT
    for key, value in values.items():
        result = result.replace("{" + key + "}", str(value))
    return result


def provider_config() -> dict | None:
    configs = {
        "deepseek": {
            "name": "deepseek",
            "model": os.environ.get("DEEPSEEK_MODEL", "deepseek-chat"),
            "key": _read_key(["DEEPSEEK_API_KEY"], "llm_key.txt"),
            "url": os.environ.get("DEEPSEEK_API_URL",
                                  "https://api.deepseek.com/chat/completions"),
        },
        "anthropic": {
            "name": "anthropic",
            "model": os.environ.get("CLAUDE_MODEL", "claude-haiku-4-5"),
            "key": _read_key(["ANTHROPIC_API_KEY", "CLAUDE_API_KEY"], "claude_key.txt"),
            "url": os.environ.get("ANTHROPIC_API_URL",
                                  "https://api.anthropic.com/v1/messages"),
        },
        "gemini": {
            "name": "gemini",
            "model": os.environ.get("GEMINI_MODEL", "gemini-2.5-flash"),
            "key": _read_key(["GEMINI_API_KEY", "GOOGLE_API_KEY"], "gemini_key.txt"),
            "url": os.environ.get("GEMINI_API_URL",
                                  "https://generativelanguage.googleapis.com/v1beta"),
        },
    }
    explicit = (os.environ.get("LLM_PROVIDER") or "").strip().lower()
    order = (explicit,) if explicit in configs else PROVIDERS_ORDER
    for name in order:
        if configs[name]["key"]:
            return configs[name]
    return None


def provider_status() -> dict:
    config = provider_config()
    if not config:
        return {"provider": None, "model": None, "engine": "heuristic"}
    return {"provider": config["name"], "model": config["model"],
            "engine": f"llm:{config['name']}:{config['model']}"}


_MODEL_CACHE: dict = {}


def _http_get_json(url: str, headers: dict) -> dict:
    request = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(request, timeout=25) as response:
        return json.loads(response.read().decode("utf-8"))


def _discover_model(config: dict) -> str | None:
    name = config["name"]
    if name in _MODEL_CACHE:
        return _MODEL_CACHE[name]
    found = None
    try:
        if name == "anthropic":
            base = config["url"].rsplit("/messages", 1)[0]
            data = _http_get_json(base + "/models?limit=50",
                                  {"x-api-key": config["key"],
                                   "anthropic-version": "2023-06-01"})
            ids = [item.get("id", "") for item in data.get("data", [])]
            found = next((i for i in ids if "haiku" in i), ids[0] if ids else None)
        elif name == "gemini":
            data = _http_get_json(config["url"] + "/models?key=" + config["key"], {})
            usable = [m.get("name", "").replace("models/", "")
                      for m in data.get("models", [])
                      if "generateContent" in (m.get("supportedGenerationMethods") or [])]
            found = (next((m for m in usable if "flash-lite" in m), None)
                     or next((m for m in usable if "flash" in m), None)
                     or (usable[0] if usable else None))
        elif name == "deepseek":
            data = _http_get_json("https://api.deepseek.com/models",
                                  {"Authorization": "Bearer " + config["key"]})
            ids = [item.get("id", "") for item in data.get("data", [])]
            found = next((i for i in ids if "chat" in i), ids[0] if ids else None)
    except Exception:
        found = None
    if found:
        _MODEL_CACHE[name] = found
    return found


def _post_json(url: str, payload: dict, headers: dict) -> dict:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=90) as response:
        return json.loads(response.read().decode("utf-8"))


def _call_deepseek(config: dict, prompt: str) -> str:
    data = _post_json(
        config["url"],
        {"model": config["model"], "temperature": 0.1,
         "response_format": {"type": "json_object"},
         "messages": [{"role": "user", "content": prompt}]},
        {"Authorization": f"Bearer {config['key']}"},
    )
    return data["choices"][0]["message"]["content"]


def _call_anthropic(config: dict, prompt: str) -> str:
    data = _post_json(
        config["url"],
        {"model": config["model"], "max_tokens": 1200, "temperature": 0.1,
         "messages": [{"role": "user", "content": prompt}]},
        {"x-api-key": config["key"], "anthropic-version": "2023-06-01"},
    )
    return "".join(block.get("text", "") for block in data.get("content") or []
                   if isinstance(block, dict))


def _call_gemini(config: dict, prompt: str) -> str:
    url = f"{config['url']}/models/{config['model']}:generateContent?key={config['key']}"
    data = _post_json(
        url,
        {"contents": [{"parts": [{"text": prompt}]}],
         "generationConfig": {"temperature": 0.1,
                              "responseMimeType": "application/json"}},
        {},
    )
    candidates = data.get("candidates") or []
    if not candidates:
        return ""
    parts = (candidates[0].get("content") or {}).get("parts") or []
    return "".join(part.get("text", "") for part in parts if isinstance(part, dict))


CALLERS = {"deepseek": _call_deepseek, "anthropic": _call_anthropic,
           "gemini": _call_gemini}


def _extract_json(text: str) -> dict:
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*", "", text)
        text = re.sub(r"```\s*$", "", text).strip()
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start:
        text = text[start:end + 1]
    return json.loads(text)


def _as_list(value, limit: int = 7) -> list:
    if isinstance(value, list):
        return [str(item).strip()[:180] for item in value if str(item).strip()][:limit]
    if isinstance(value, str) and value.strip():
        return [value.strip()[:180]]
    return []


def _parse_iso(value) -> str | None:
    if not value:
        return None
    text = str(value).strip()[:16]
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        try:
            parsed = date.fromisoformat(text[:10])
        except ValueError:
            return None
    return parsed.isoformat(timespec="minutes") if isinstance(parsed, datetime) else parsed.isoformat()



URGENT_BODY_MARKERS = (
    "срочно", "авария", "аварийн", "штраф", "блокир", "немедленно", "простой",
    "неустойк", "сегодня", "завтра", "в течение 24", "критично", "просроч",
)


def _deadline_is_real(deadline: str | None, body: str) -> bool:
    """Срок считаем настоящим, только если дата/срок есть в тексте."""
    if not deadline:
        return False
    text = body or ""
    if DATE_RE.search(text) or DAY_MONTH_RE.search(text):
        return True
    if REL_RE.search(text):
        return True
    if re.search(r"\bдо\s+\d", text, re.I):
        return True
    return False



def _deadline_value(raw, body: str) -> str | None:
    value = (_parse_iso(raw) or "")[:10] or None
    if value and not _deadline_is_real(value, body):
        return None  # модель придумала срок
    return value


def _normalize(parsed: dict, subject: str, body: str, engine: str,
               attachment_text: str = "") -> dict:
    kind = str(parsed.get("kind") or "task").lower()
    if kind not in ("spam", "fyi", "task", "event"):
        kind = "task"
    category = str(parsed.get("category") or "work").lower()
    if category not in CATEGORY_LABELS:
        category = "other"
    sender_role = str(parsed.get("sender_role") or "unknown").lower()
    if sender_role not in ("vip", "colleague", "client", "bot", "unknown"):
        sender_role = "unknown"
    priority = str(parsed.get("priority") or "normal").lower()
    if priority not in ("high", "medium", "low", "normal"):
        priority = "normal"
    full_text = (body or "") + "\n" + (attachment_text or "")
    deadline_value = _deadline_value(parsed.get("deadline"), full_text)
    if priority == "high":
        urgent_words = any(m in full_text.lower() for m in URGENT_BODY_MARKERS)
        near_deadline = False
        if deadline_value:
            try:
                near_deadline = (date.fromisoformat(deadline_value) - date.today()).days <= 1
            except ValueError:
                near_deadline = False
        if not urgent_words and not near_deadline:
            priority = "medium"  # high только при явной срочности или сроке ≤ 1 дня
    if kind in ("spam", "fyi"):
        priority = "low"

    theses = _as_list(parsed.get("theses"), limit=6)
    steps = _as_list(parsed.get("steps")) or _as_list(parsed.get("actions")) \
        or _as_list(parsed.get("asks"))
    if kind in ("spam", "fyi"):
        steps = []
    task_title = str(parsed.get("task_title") or "").strip()[:120]
    actions = steps

    return {
        "kind": kind,
        "summary": str(parsed.get("summary") or "").strip()[:400] or subject,
        "asks": _as_list(parsed.get("asks")),
        "theses": theses,
        "task_title": task_title,
        "steps": steps,
        "actions": actions,
        "risks": _as_list(parsed.get("risks"), limit=3),
        "deadline": deadline_value,
        "priority": priority,
        "category": category,
        "sender_role": sender_role,
        "event_start": _parse_iso(parsed.get("event_start")),
        "event_end": _parse_iso(parsed.get("event_end")),
        "links": sorted(set(URL_RE.findall(body or "")))[:10],
        "engine": engine,
    }


def _llm_analyze(config: dict, subject: str, sender: str, body: str,
                 chat: bool = False, source: str = "mail",
                 attachments: list | None = None) -> dict:
    attachment_text = ""
    if attachments:
        chunks = []
        for item in attachments[:6]:
            name = item.get("filename") or "файл"
            content = (item.get("text") or "").strip()
            if content:
                chunks.append(f"--- {name} ---\n{content}")
        if chunks:
            attachment_text = "\n\n".join(chunks)[:12000]
    prompt = render_prompt(
        today=date.today().isoformat(),
        source=source,
        sender=sender or "-",
        subject=subject or "-",
        body=(("Транскрипт чата.\n" if chat else "") + (body or ""))[:12000],
        attachments=attachment_text or "нет вложений",
    )
    try:
        raw = CALLERS[config["name"]](config, prompt)
    except urllib.error.HTTPError as exc:
        if exc.code not in (400, 404):
            raise
        alternative = _discover_model(config)
        if not alternative or alternative == config["model"]:
            raise
        config = dict(config, model=alternative)
        raw = CALLERS[config["name"]](config, prompt)
    parsed = _normalize(_extract_json(raw), subject, body,
                        f"llm:{config['name']}:{config['model']}",
                        attachment_text=attachment_text)
    return parsed


def ping() -> dict:
    """Быстрая проверка ключа: один короткий запрос к провайдеру."""
    config = provider_config()
    if not config:
        return {"ok": False, "error": "Ключ не задан"}
    try:
        raw = CALLERS[config["name"]](config, 'Ответь строго JSON: {"ok": true}')
        return {"ok": True, "provider": config["name"], "model": config["model"],
                "reply": (raw or "")[:120]}
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:300]
        except Exception:
            pass
        return {"ok": False, "provider": config["name"], "status": exc.code,
                "error": detail or str(exc)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "provider": config["name"], "error": str(exc)[:300]}


def analyze_message(subject: str, sender: str, body: str, chat: bool = False,
                    source: str = "mail", attachments: list | None = None) -> dict:
    """Основная точка входа: LLM при наличии ключа, иначе эвристика."""
    config = provider_config()
    if config:
        try:
            return _llm_analyze(config, subject, sender, body, chat=chat,
                                 source=source, attachments=attachments)
        except Exception as exc:  # noqa: BLE001
            LAST_ERROR["error"] = f"{type(exc).__name__}: {exc}"
            LAST_ERROR["at"] = datetime.now().isoformat(timespec="seconds")
            LAST_ERROR["count"] = int(LAST_ERROR.get("count") or 0) + 1
            traceback.print_exc()
    attachment_text = "\n".join(
        (item.get("text") or "") for item in (attachments or []) if item.get("text"))
    result = heuristic(body, subject, sender, chat=chat,
                       attachment_text=attachment_text[:8000])
    result["source"] = source
    return result


if __name__ == "__main__":  # быстрая проверка
    demo = ("Прошу предоставить акт сверки за 2026 год до 12.12.2026. "
            "Без него не сможем закрыть период, иначе будет штраф. "
            "Также подтвердите получение этого письма.")
    print(json.dumps(provider_status(), ensure_ascii=False))
    print(json.dumps(analyze_message("Запрос документов", "rcrmzrd@mail.ru", demo),
                     ensure_ascii=False, indent=2))
