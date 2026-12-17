# syntax=docker/dockerfile:1
# SPILKA — корпоративна збірка Paperless-ngx для ППОС ОНЕУ (ЄДРПОУ 35991611).
# Офіційний образ + перезібраний фронтенд (вкладки «Бланки», «Інструкція», «Налаштування ППОС»,
# оформлення SPILKA) + застосунок Django «corp» (проксі до рушія SPILKA).
ARG PAPERLESS_TAG=3.4.2

# ---------- 1. Фронтенд: вихідний код тієї ж версії + накладання + збірка ----------
FROM docker.io/node:24.22.3-trixie-slim AS frontend
ARG PAPERLESS_TAG
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates && rm -rf /var/lib/apt/lists/*
RUN git clone --depth 1 --branch "v${PAPERLESS_TAG}" https://github.com/paperless-ngx/paperless-ngx.git /src
WORKDIR /src/src-ui
RUN corepack enable && pnpm install --frozen-lockfile
COPY frontend /overlay
RUN node /overlay/apply-overlay.mjs /src/src-ui \
 && NG_CLI_ANALYTICS=false ./node_modules/.bin/ng build --configuration production

# ---------- 2. Образ Paperless-ngx ----------
FROM ghcr.io/paperless-ngx/paperless-ngx:${PAPERLESS_TAG}
WORKDIR /usr/src/paperless/src

RUN rm -rf ./documents/static/frontend
COPY --from=frontend --chown=1000:1000 /src/src/documents/static/frontend/ ./documents/static/frontend/
COPY --chown=1000:1000 corp ./corp
COPY install_overlay.py /usr/local/share/spilka/install_overlay.py
COPY i18n /usr/local/share/spilka/i18n

ENV PAPERLESS_APPS=corp.apps.CorpConfig \
    PAPERLESS_POST_CONSUME_SCRIPT=/usr/src/paperless/src/corp/hooks/post_consume.py \
    PAPERLESS_APP_TITLE=SPILKA \
    CORP_SHARED_DIR=/corp-shared

RUN set -eux \
  && python3 /usr/local/share/spilka/install_overlay.py /usr/src/paperless/src \
  && chmod 0755 corp/hooks/post_consume.py \
  && chown -R paperless:paperless corp documents/templates paperless/urls.py paperless/static locale/uk_UA \
  && PAPERLESS_SECRET_KEY=build-time-dummy s6-setuidgid paperless python3 manage.py compilemessages -l uk_UA \
  && PAPERLESS_SECRET_KEY=build-time-dummy s6-setuidgid paperless python3 manage.py collectstatic --clear --no-input --link \
  && (/usr/local/bin/deduplicate.py --verbose /usr/src/paperless/static/ || true) \
  && test -f /usr/src/paperless/static/corp/corp.js \
  && test -f /usr/src/paperless/static/frontend/uk-UA/main.js \
  && grep -q "corp/:page" /usr/src/paperless/static/frontend/uk-UA/main.js

COPY --chmod=0755 init/50-corp-bootstrap.sh /custom-cont-init.d/50-corp-bootstrap.sh
