FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8 \
    TZ=Europe/Moscow

WORKDIR /app

# mail_fetch.py импортируется как модуль из корня
COPY mail_fetch.py ./mail_fetch.py
COPY assistant ./assistant
COPY android ./android

RUN pip install --no-cache-dir pypdf python-docx openpyxl

# OCR: tesseract для фото и сканов PDF, poppler для рендера страниц
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-rus poppler-utils \
    && rm -rf /var/lib/apt/lists/*

RUN mkdir -p /app/assistant/data /app/assistant/inbox

EXPOSE 8765

HEALTHCHECK --interval=60s --timeout=6s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8765/api/health',timeout=5)"

WORKDIR /app/assistant
CMD ["python", "app.py", "--host", "0.0.0.0", "--port", "8765"]
