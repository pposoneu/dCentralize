# docs-engine — рушій SPILKA (корпоративна збірка Paperless-ngx для ППОС ОНЕУ):
# бланки й автозаповнення, додатки, реєстрація, підписання, ШІ-перевірка за Інструкцією.
FROM python:3.12.16-slim-trixie

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=Europe/Kyiv LANG=C.UTF-8

# LibreOffice — DOCX/XLS → PDF; Liberation — метрично сумісні з Times New Roman (бланки);
# poppler-utils — прев'ю сторінок PDF.
RUN apt-get update \
 && apt-get install -y --no-install-recommends libreoffice-writer libreoffice-calc fonts-liberation fonts-dejavu-core \
        poppler-utils tzdata ca-certificates \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY corp ./corp
COPY templates ./templates

# UID 1000 — той самий, що й користувач paperless: спільний том /corp-shared (токен API) читається без root.
RUN useradd -m -u 1000 corp && mkdir -p /data /corp-shared && chown -R corp:corp /data /corp-shared /app
USER corp

EXPOSE 8000
HEALTHCHECK --interval=60s --timeout=10s --start-period=90s \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz').status==200 else 1)"
CMD ["uvicorn", "corp.api:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--proxy-headers"]
