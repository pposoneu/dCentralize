# corp-engine — рушій корпоративної збірки Firefly III для ППОС ОНЕУ
FROM python:3.12.16-slim-trixie

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=Europe/Kyiv LANG=C.UTF-8

# LibreOffice — формування PDF/XLS зі шаблонів; Liberation — метрично сумісні з Times New Roman;
# poppler-utils — прев'ю PDF; unar/p7zip — розпакування архівів виписок.
RUN apt-get update \
 && apt-get install -y --no-install-recommends libreoffice-calc libreoffice-writer fonts-liberation fonts-dejavu-core \
        poppler-utils unar p7zip-full tzdata ca-certificates \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY corp ./corp
COPY templates ./templates

RUN useradd -m -u 1000 corp && mkdir -p /data /app/import && chown -R corp:corp /data /app
USER corp

EXPOSE 8000
HEALTHCHECK --interval=60s --timeout=10s --start-period=60s \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz').status==200 else 1)"
CMD ["uvicorn", "corp.api:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--proxy-headers"]
