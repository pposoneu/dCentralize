FROM python:3.12.16-slim-trixie
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=Europe/Kyiv
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN useradd --uid 10010 --create-home profbot && mkdir -p /app/data && chown -R profbot /app/data
USER profbot
CMD ["python", "ONEU_Profsouz_Bot.py"]
