FROM python:3.12-slim

RUN pip install --no-cache-dir telethon qrcode pillow

WORKDIR /app
COPY bridge.py ./

ENV DATA_DIR=/data \
    PYTHONUNBUFFERED=1
EXPOSE 3002

CMD ["python", "bridge.py"]
