# wiki-sync · Вікі ППОС ОНЕУ: живі дані з SPILKA, VNESOK, сайту ОНЕУ і Telegram → Obsidian-сховище + HTML
FROM python:3.12.16-slim-trixie
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=Europe/Kyiv WIKI_ROOT=/wiki
RUN apt-get update && apt-get install -y --no-install-recommends ghostscript tzdata && rm -rf /var/lib/apt/lists/*
COPY sync/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt
# код збирача і синхронізації (у docker-compose тека проєкту монтується в /wiki — береться актуальний код)
COPY builder /wiki/builder
COPY sync /wiki/sync
WORKDIR /wiki
CMD ["python", "sync/sync.py"]
