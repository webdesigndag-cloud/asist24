#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""anonymize.py — обезличивание персональных данных в тексте документов.

Маскируются: СНИЛС, полис ОМС, ИНН, телефоны, email, паспорт, даты рождения,
ФИО (эвристика: 2–3 слова с заглавной буквы, не похожие на организацию).
Исходный файл не меняется — обезличивается извлечённый текст, который
попадает в базу, к LLM и в предпросмотр.
"""

from __future__ import annotations

import re

# порядок важен: сначала длинные/специфичные шаблоны
PATTERNS = [
    ("телефон", re.compile(r"(?:\+7|8)[\s\-\(]*\d{3}[\s\-\)]*\d{3}[\s\-]*\d{2}[\s\-]*\d{2}\b")),
    ("СНИЛС", re.compile(r"\b\d{3}-\d{3}-\d{3}[-\s]\d{2}\b")),
    ("полис ОМС", re.compile(r"\b\d{16}\b")),
    ("ИНН", re.compile(r"\bИНН\s*[:№]?\s*\d{10}(\d{2})?\b", re.I)),
    ("паспорт", re.compile(r"\b\d{2}\s?\d{2}\s?№?\s?\d{6}\b")),
    ("email", re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")),
    ("дата рождения", re.compile(r"\b(0[1-9]|[12]\d|3[01])[.\-/](0[1-9]|1[0-2])[.\-/](19|20)\d{2}\b")),
    ("дата", re.compile(r"\b(19|20)\d{2}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])\b")),
]

ORG_WORDS = (
    "центр", "фонд", "министер", "управлен", "отдел", "департамент", "больниц",
    "поликлин", "гбу", "гку", "мбу", "ооо", "оао", "зао", "пао", "ао ", "фомс",
    "минздрав", "росздрав", "администрац", "служб", "институт", "академи",
    "университет", "школ", "детск", "городск", "республик", "краев", "област",
    "территориальн", "страхов", "компани", "организац", "учрежден",
)

NAME_RE = re.compile(
    r"\b([А-ЯЁ][а-яё]{2,})\s+([А-ЯЁ][а-яё]{2,})(?:\s+([А-ЯЁ][а-яё]{2,}))?\b")

MASK_LABEL = {
    "СНИЛС": "[СНИЛС]",
    "полис ОМС": "[полис]",
    "ИНН": "[ИНН]",
    "паспорт": "[паспорт]",
    "телефон": "[телефон]",
    "email": "[email]",
    "дата рождения": "[дата рождения]",
    "дата": "[дата]",
}


def mask_text(text: str) -> tuple[str, dict]:
    """Возвращает (обезличенный текст, счётчики замен)."""
    if not text:
        return "", {}
    counters: dict[str, int] = {}
    result = text
    for label, pattern in PATTERNS:
        def _replace(match, label=label):
            counters[label] = counters.get(label, 0) + 1
            return MASK_LABEL[label]
        result = pattern.sub(_replace, result)

    def _mask_names(match):
        phrase = match.group(0)
        low = phrase.lower()
        if any(word in low for word in ORG_WORDS):
            return phrase
        counters["ФИО"] = counters.get("ФИО", 0) + 1
        return "[ФИО]"

    result = NAME_RE.sub(_mask_names, result)
    return result, counters


def is_pii(counters: dict) -> bool:
    return bool(counters)
