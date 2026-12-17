# strike-core: синхронізація з SPILKA, засідання, запис, віджет. Також генерує конфігурації (команда render).
FROM python:3.12.16-slim-trixie

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg curl \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
# WITH_WHISPER=1 — локальне розпізнавання мовлення (faster-whisper, без хмари). 0 — менший образ.
ARG WITH_WHISPER=1
RUN pip install --no-cache-dir -r requirements.txt \
 && if [ "$WITH_WHISPER" = "1" ]; then pip install --no-cache-dir "faster-whisper==1.*"; fi

COPY strike_core ./strike_core
ENV PYTHONUNBUFFERED=1 STRIKE_DATA_DIR=/data STRIKE_SECRETS_DIR=/secrets STRIKE_RECORDINGS_DIR=/recordings
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s CMD curl -fsS http://localhost:8000/strike/api/health || exit 1
CMD ["python", "-m", "strike_core", "serve"]
