#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""analyze.py - разбор письма: суть, просьбы, сроки, приоритет, план действий.

Два режима:
  1) эвристика (по умолчанию, без сети и без ключей);
  2) LLM, если доступен ключ (переменная DEEPSEEK_API_KEY или файл llm_key.txt
     рядом с этим файлом). При любой ошибке LLM тихо откатывается к эвристике.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
KEY_FILE = BASE_DIR / "llm_key.txt"
LLM_URL = os.environ.get("DEEPSEEK_API_URL", "https://api.deepseek.com/chat/completions")
LLM_MODEL = os.environ.get("DEEPSEEK_MODEL", "deepseek-chat")

REQUEST_MARKERS = (
    "прошу", "просим", "просьба", "необходимо", "нужно", "требуется", "требуем",
    "подтвердите", "предоставьте", "пришлите", "направьте", "согласуйте",
    "оплатите", "заполните", "проверьте", "свяжитесь", "позвоните", "ответьте",
    "уточните", "исправьте", "подпишите", "загрузите", "перезвоните", "сообщите",
    "предоставьте", "верните", "сдайте", "приложите", "укажите", "сделайте",
    "пожалуйста", "скинь", "скиньте", "пришли", "напиши", "напишите",
    "посмотри", "посмотрите", "проверь", "подтверди", "согласуй", "отправь",
    "отправьте", "уточни", "позвони", "передай", "передайте", "напомни",
    "prepare", "please", "send", "confirm", "approve", "review", "sign",
)

URGENT_MARKERS = (
    "срочно", "критично", "немедленно", "просроч", "штраф", "блокир", "авари",
    "asap", "urgent", "critical", "penalty", "overdue",
)

INFO_MARKERS = (
    "уведомление", "информируем", "напоминаем", "рассылка", "новость",
    "не отвечайте", "unsubscribe", "отписаться", "реклама", "newsletter",
)

RISK_MARKERS = (
    "иначе", "в противном случае", "не сможем", "приведёт", "приведет",
    "риск", "претензи", "расторг", "приостанов", "не будет", "отказ",
)

MONTHS = {
    "января": 1, "февраля": 2, "марта": 3, "апреля": 4, "мая": 5, "июня": 6,
    "июля": 7, "августа": 8, "сентября": 9, "октября": 10, "ноября": 11,
    "декабря": 12,
}

DATE_RE = re.compile(r"\b(\d{1,2})[.\-/](\d{1,2})(?:[.\-/](\d{2,4}))?\b")
DAY_MONTH_RE = re.compile(r"\b(\d{1,2})\s+(" + "|".join(MONTHS) + r")\b", re.I)
REL_RE = re.compile(r"\b(сегодня|завтра|послезавтра|в течение\s+(\d+)\s*(?:дн|дней|дня|рабочих))", re.I)
URL_RE = re.compile(r"https?://[^\s<>\")]+", re.I)

# Фразы, которые выглядят как просьба, но ею не являются.
NEGATED_ASK_RE = re.compile(
    r"(не нужно|не требуется|не надо|нет необходимости|не стоит|"
    r"отвечать не нужно|информационное письмо|это информационное|"
    r"уведомляем|напоминаем|ознакомьтесь)", re.I)

GREETING_RE = re.compile(
    r"^(здравствуйте|добрый день|добрый вечер|доброе утро|привет|"
    r"уважаемые|уважаемый|коллеги|доброго времени|с уважением|"
    r"спасибо|благодарю)", re.I)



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
    for m in DATE_RE.finditer(text or ""):
        day, month = int(m.group(1)), int(m.group(2))
        year = int(m.group(3)) if m.group(3) else None
        if 1 <= day <= 31 and 1 <= month <= 12:
            d = _fix_year(day, month, year, today)
            if d:
                found.append(d)
    for m in DAY_MONTH_RE.finditer(text or ""):
        d = _fix_year(int(m.group(1)), MONTHS[m.group(2).lower()], None, today)
        if d:
            found.append(d)
    for m in REL_RE.finditer(text or ""):
        word = m.group(1).lower()
        if word == "сегодня":
            found.append(today)
        elif word == "завтра":
            found.append(today + timedelta(days=1))
        elif word == "послезавтра":
            found.append(today + timedelta(days=2))
        elif m.group(2):
            found.append(today + timedelta(days=int(m.group(2))))
    if not found:
        return None
    return min(found)


def _clean_action(sentence: str, chat: bool = False) -> str:
    text = sentence.strip(" .!?…")
    if chat:  # в транскрипте чата убираем префикс «Имя: »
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


def heuristic(text: str, subject: str = "", sender: str = "", chat: bool = False) -> dict:
    today = date.today()
    body = text or ""
    sentences = _sentences(body)
    lowered = body.lower()

    asks: list[str] = []
    for sentence in sentences:
        low = sentence.lower()
        if NEGATED_ASK_RE.search(sentence) and "?" not in sentence:
            continue
        if any(m in low for m in REQUEST_MARKERS) or (
                "?" in sentence and len(sentence) < 400):
            asks.append(_clean_action(sentence, chat))
    seen, uniq_asks = set(), []
    for ask in asks:
        key = ask.lower()[:80]
        if key not in seen:
            seen.add(key)
            uniq_asks.append(ask[:180])

    deadline = find_deadline(body, today)
    if not uniq_asks:  # нечего делать — срок не нужен
        deadline = None

    risks = [s for s in sentences if any(m in s.lower() for m in RISK_MARKERS)][:3]

    priority = "normal"
    if any(m in lowered for m in URGENT_MARKERS):
        priority = "high"
    if deadline:
        days_left = (deadline - today).days
        if days_left <= 3:
            priority = "high"
        elif days_left <= 10 and priority == "normal":
            priority = "medium"
    if not uniq_asks:
        priority = "low"

    meaningful = [s for s in sentences
                  if not GREETING_RE.match(s.strip()) and len(s) > 15
                  and not (chat and re.match(r"^(вы|me)\s*:", s.strip(), re.I))]
    if meaningful:
        summary = " ".join(meaningful[:2])[:320]
    elif sentences:
        summary = " ".join(sentences[:2])[:320]
    else:
        summary = subject or "(пустое письмо)"
    if len(summary) < len(body) and summary and not summary.endswith((".", "!", "?", "…")):
        summary += "…"

    return {
        "summary": summary,
        "asks": uniq_asks[:7],
        "actions": uniq_asks[:7],
        "risks": risks,
        "deadline": deadline.isoformat() if deadline else None,
        "priority": priority,
        "links": sorted(set(URL_RE.findall(body)))[:10],
        "engine": "heuristic",
    }


PROMPT = """Ты — деловой ассистент руководителя. Разбери письмо и верни СТРОГО JSON без пояснений.

Поля:
- "summary": суть письма, 1-2 предложения, по-русски;
- "asks": массив просьб/требований, что от получателя хотят (кратко, по-русски);
- "actions": массив конкретных шагов исполнителю, начиная с глагола;
- "risks": массив рисков/последствий, если есть;
- "deadline": дата ISO (YYYY-MM-DD) или null;
- "priority": "high" | "medium" | "normal" | "low".

Правила: не выдумывай факты, которых нет в письме. Всё по-русски. Если письмо информационное — "asks" и "actions" пустые, priority "low". Сегодняшняя дата: {today}.

Отправитель: {sender}
Тема: {subject}

Текст:
{body}
"""

PROVIDERS_ORDER = ("deepseek", "anthropic", "gemini")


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


def provider_config() -> dict | None:
    """Первый доступный провайдер: DeepSeek → Claude → Gemini (или LLM_PROVIDER)."""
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
            "model": os.environ.get("CLAUDE_MODEL", "claude-3-5-haiku-latest"),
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
        {
            "model": config["model"],
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "user", "content": prompt}],
        },
        {"Authorization": f"Bearer {config['key']}"},
    )
    return data["choices"][0]["message"]["content"]


def _call_anthropic(config: dict, prompt: str) -> str:
    data = _post_json(
        config["url"],
        {
            "model": config["model"],
            "max_tokens": 1024,
            "temperature": 0.1,
            "messages": [{"role": "user", "content": prompt}],
        },
        {
            "x-api-key": config["key"],
            "anthropic-version": "2023-06-01",
        },
    )
    blocks = data.get("content") or []
    return "".join(block.get("text", "") for block in blocks if isinstance(block, dict))


def _call_gemini(config: dict, prompt: str) -> str:
    url = f"{config['url']}/models/{config['model']}:generateContent?key={config['key']}"
    data = _post_json(
        url,
        {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.1,
                "responseMimeType": "application/json",
            },
        },
        {},
    )
    candidates = data.get("candidates") or []
    if not candidates:
        return ""
    parts = (candidates[0].get("content") or {}).get("parts") or []
    return "".join(part.get("text", "") for part in parts if isinstance(part, dict))


CALLERS = {
    "deepseek": _call_deepseek,
    "anthropic": _call_anthropic,
    "gemini": _call_gemini,
}


def _extract_json(text: str) -> dict:
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*", "", text)
        text = re.sub(r"```\s*$", "", text).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        text = text[start:end + 1]
    return json.loads(text)


def _as_list(value) -> list:
    if isinstance(value, list):
        return [str(item).strip()[:180] for item in value if str(item).strip()][:7]
    if isinstance(value, str) and value.strip():
        return [value.strip()[:180]]
    return []



_MODEL_CACHE: dict = {}


def _http_get_json(url: str, headers: dict) -> dict:
    request = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(request, timeout=25) as response:
        return json.loads(response.read().decode("utf-8"))


def _discover_model(config: dict) -> str | None:
    """Если модель из конфига устарела — берём актуальную из каталога провайдера."""
    name = config["name"]
    if name in _MODEL_CACHE:
        return _MODEL_CACHE[name]
    found = None
    try:
        if name == "anthropic":
            base = config["url"].rsplit("/messages", 1)[0]
            data = _http_get_json(
                base + "/models?limit=50",
                {"x-api-key": config["key"], "anthropic-version": "2023-06-01"})
            ids = [item.get("id", "") for item in data.get("data", [])]
            found = next((i for i in ids if "haiku" in i), ids[0] if ids else None)
        elif name == "gemini":
            data = _http_get_json(
                config["url"] + "/models?key=" + config["key"], {})
            models = data.get("models", [])
            usable = [
                m.get("name", "").replace("models/", "")
                for m in models
                if "generateContent" in (m.get("supportedGenerationMethods") or [])
            ]
            found = (
                next((m for m in usable if "flash-lite" in m), None)
                or next((m for m in usable if "flash" in m), None)
                or (usable[0] if usable else None)
            )
        elif name == "deepseek":
            data = _http_get_json(
                "https://api.deepseek.com/models",
                {"Authorization": "Bearer " + config["key"]})
            ids = [item.get("id", "") for item in data.get("data", [])]
            found = next((i for i in ids if "chat" in i), ids[0] if ids else None)
    except Exception:
        found = None
    if found:
        _MODEL_CACHE[name] = found
    return found


def _llm_analyze(config: dict, subject: str, sender: str, body: str,
                 chat: bool = False) -> dict:
    prompt = PROMPT.format(
        today=date.today().isoformat(),
        sender=sender or "-",
        subject=subject or "-",
        body=(("Транскрипт чата WhatsApp.\n" if chat else "") + (body or ""))[:12000],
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
    parsed = _extract_json(raw)

    deadline = parsed.get("deadline")
    if deadline:
        try:
            deadline = date.fromisoformat(str(deadline)[:10]).isoformat()
        except ValueError:
            deadline = None
    priority = str(parsed.get("priority") or "normal").lower()
    if priority not in ("high", "medium", "normal", "low"):
        priority = "normal"

    return {
        "summary": str(parsed.get("summary") or "").strip()[:400] or subject,
        "asks": _as_list(parsed.get("asks")),
        "actions": _as_list(parsed.get("actions")) or _as_list(parsed.get("asks")),
        "risks": _as_list(parsed.get("risks")),
        "deadline": deadline,
        "priority": priority,
        "links": sorted(set(URL_RE.findall(body or "")))[:10],
        "engine": f"llm:{config['name']}:{config['model']}",
    }


def analyze_message(subject: str, sender: str, body: str, chat: bool = False) -> dict:
    """Основная точка входа: LLM при наличии ключа, иначе эвристика."""
    config = provider_config()
    if config:
        try:
            return _llm_analyze(config, subject, sender, body, chat=chat)
        except Exception:
            pass  # упал провайдер — не теряем письмо, работает эвристика
    return heuristic(body, subject, sender, chat=chat)


if __name__ == "__main__":  # быстрая проверка без сервера
    demo = ("Прошу предоставить акт сверки за 2026 год до 12.12.2026. "
            "Без него не сможем закрыть период, иначе будет штраф. "
            "Также подтвердите получение этого письма.")
    print(json.dumps(provider_status(), ensure_ascii=False))
    print(json.dumps(analyze_message("Запрос документов", "rcrmzrd@mail.ru", demo),
                     ensure_ascii=False, indent=2))
