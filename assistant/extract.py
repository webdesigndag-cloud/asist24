#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""extract.py — извлечение текста из вложений: PDF, DOCX, XLSX, TXT/CSV.

Используется при разборе письма: текст вложений добавляется к тексту письма,
чтобы LLM мог создавать задачи по содержимому документов.
"""

from __future__ import annotations

import csv
import io
import zipfile

import anonymize

MAX_CHARS = 6000          # на один файл
MAX_PAGES = 25            # для PDF
MAX_ROWS = 300            # для таблиц
MAX_COLS = 20


def _clean(text: str) -> str:
    lines = [line.strip() for line in (text or "").replace("\r", "").split("\n")]
    lines = [line for line in lines if line]
    return "\n".join(lines)


def _pdf(data: bytes) -> tuple[str, str]:
    try:
        from pypdf import PdfReader
    except ImportError:
        return "", "нет библиотеки pypdf"
    try:
        reader = PdfReader(io.BytesIO(data))
        if getattr(reader, "is_encrypted", False):
            try:
                reader.decrypt("")
            except Exception:
                return "", "PDF защищён паролем"
        chunks = []
        for page in reader.pages[:MAX_PAGES]:
            chunks.append(page.extract_text() or "")
        text = _clean("\n".join(chunks))
        if not text:
            ocr_text, ocr_note = _pdf_scan(data)
            if ocr_text:
                return ocr_text, f"pdf-скан, OCR; {ocr_note}"
            return "", ocr_note or "текст не извлечён (возможно, скан)"
        return text, f"pdf, страниц: {len(reader.pages)}"
    except Exception as exc:  # noqa: BLE001
        return "", f"ошибка чтения PDF: {exc}"


def _docx(data: bytes) -> tuple[str, str]:
    try:
        import docx
    except ImportError:
        return "", "нет библиотеки python-docx"
    try:
        document = docx.Document(io.BytesIO(data))
        parts = [p.text for p in document.paragraphs if p.text.strip()]
        for table in document.tables[:10]:
            for row in table.rows[:MAX_ROWS]:
                cells = [cell.text.strip() for cell in row.cells[:MAX_COLS]]
                if any(cells):
                    parts.append(" | ".join(cells))
        text = _clean("\n".join(parts))
        return text, f"docx, абзацев: {len(document.paragraphs)}"
    except Exception as exc:  # noqa: BLE001
        return "", f"ошибка чтения DOCX: {exc}"


def _xlsx(data: bytes) -> tuple[str, str]:
    try:
        import openpyxl
    except ImportError:
        return "", "нет библиотеки openpyxl"
    try:
        book = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
        parts = []
        for sheet in book.worksheets[:8]:
            parts.append(f"[лист: {sheet.title}]")
            for index, row in enumerate(sheet.iter_rows(values_only=True)):
                if index >= MAX_ROWS:
                    parts.append("...")
                    break
                cells = ["" if value is None else str(value) for value in row[:MAX_COLS]]
                if any(cell.strip() for cell in cells):
                    parts.append(" | ".join(cells).strip())
        text = _clean("\n".join(parts))
        return text, f"xlsx, листов: {len(book.worksheets)}"
    except Exception as exc:  # noqa: BLE001
        return "", f"ошибка чтения XLSX: {exc}"


def _text_file(data: bytes) -> tuple[str, str]:
    for encoding in ("utf-8", "cp1251"):
        try:
            return _clean(data.decode(encoding)), "текст"
        except UnicodeDecodeError:
            continue
    return "", "не удалось определить кодировку"


def _csv_file(data: bytes) -> tuple[str, str]:
    for encoding in ("utf-8", "cp1251"):
        try:
            raw = data.decode(encoding)
            rows = list(csv.reader(io.StringIO(raw)))[:MAX_ROWS]
            text = "\n".join(" | ".join(row[:MAX_COLS]) for row in rows if any(row))
            return _clean(text), f"csv, строк: {len(rows)}"
        except UnicodeDecodeError:
            continue
    return "", "не удалось прочитать CSV"



def _pdf_scan(data: bytes) -> tuple[str, str]:
    """OCR скана PDF: рендерим страницы в PNG и распознаём как изображения."""
    import os
    import shutil
    import subprocess
    import tempfile

    if not shutil.which("pdftoppm"):
        return "", "OCR скана недоступен (нет poppler-utils)"
    if not shutil.which("tesseract"):
        return "", "OCR скана недоступен (нет tesseract)"

    workdir = tempfile.mkdtemp(prefix="pdfscan-")
    pdf_path = os.path.join(workdir, "scan.pdf")
    try:
        with open(pdf_path, "wb") as sink:
            sink.write(data)
        subprocess.run(
            ["pdftoppm", "-r", "200", "-png", "-f", "1", "-l", str(min(MAX_PAGES, 5)),
             pdf_path, os.path.join(workdir, "page")],
            capture_output=True, timeout=180)
        pages = sorted(name for name in os.listdir(workdir) if name.startswith("page") and name.endswith(".png"))
        if not pages:
            return "", "не удалось отрендерить страницы PDF"
        chunks = []
        for page in pages[:5]:
            result = subprocess.run(
                ["tesseract", os.path.join(workdir, page), "stdout", "-l", "rus+eng", "--psm", "6"],
                capture_output=True, text=True, timeout=120)
            chunk = _clean(result.stdout or "")
            if chunk:
                chunks.append(chunk)
        text = _clean("\n".join(chunks))
        if not text:
            return "", "на сканах текст не распознан"
        return text, f"страниц: {len(pages)}"
    except Exception as exc:  # noqa: BLE001
        return "", f"ошибка OCR PDF: {exc}"
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def _image(data: bytes) -> tuple[str, str]:
    """OCR изображения: номера картриджей, модели техники, наклейки."""
    import os
    import shutil
    import subprocess
    import tempfile

    if not shutil.which("tesseract"):
        return "", "OCR недоступен (нет tesseract)"
    handle, path = tempfile.mkstemp(suffix=".png")
    try:
        with os.fdopen(handle, "wb") as sink:
            sink.write(data)
        result = subprocess.run(
            ["tesseract", path, "stdout", "-l", "rus+eng", "--psm", "6"],
            capture_output=True, text=True, timeout=90)
        cleaned = _clean(result.stdout or "")
        if not cleaned:
            return "", "на изображении текст не распознан"
        return cleaned, "изображение, OCR"
    except Exception as exc:  # noqa: BLE001
        return "", f"ошибка OCR: {exc}"
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def _doc(data: bytes) -> tuple[str, str]:
    # старый бинарный .doc: пробуем грубо вытащить печатный текст
    try:
        text = data.decode("cp1251", "ignore")
    except Exception:
        return "", "старый формат .doc не поддержан"
    letters = "".join(ch if (ch.isprintable() or ch in " \n") else " " for ch in text)
    words = [w for w in letters.split() if len(w) > 2 and any(c.isalpha() for c in w)]
    if len(words) < 10:
        return "", "старый формат .doc не поддержан"
    return _clean(" ".join(words[:3000])), "doc (грубое извлечение)"


def extract_text(filename: str, data: bytes) -> dict:
    """Возвращает {text, note, chars}."""
    name = (filename or "").lower()
    text, note = "", ""
    try:
        if name.endswith(".pdf"):
            text, note = _pdf(data)
        elif name.endswith((".docx", ".docm")):
            text, note = _docx(data)
        elif name.endswith((".xlsx", ".xlsm")):
            text, note = _xlsx(data)
        elif name.endswith((".csv",)):
            text, note = _csv_file(data)
        elif name.endswith((".txt", ".md", ".log")):
            text, note = _text_file(data)
        elif name.endswith(".doc"):
            text, note = _doc(data)
        elif name.endswith((".zip", ".rar", ".7z")):
            note = "архив — содержимое не разбирается"
        elif name.endswith((".jpg", ".jpeg", ".png", ".gif", ".bmp", ".tif", ".tiff", ".webp")):
            text, note = _image(data)
        else:
            note = "формат не поддерживается"
    except Exception as exc:  # noqa: BLE001
        return {"text": "", "note": f"ошибка: {exc}", "chars": 0, "pii": False}

    text = text[:MAX_CHARS]
    masked, counters = anonymize.mask_text(text)
    if counters:
        summary = ", ".join(f"{key}: {value}" for key, value in counters.items())
        note = (note + f"; обезличено ({summary})").strip("; ")
    return {"text": masked, "note": note, "chars": len(masked),
            "pii": bool(counters)}
