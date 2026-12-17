# Корпоративна збірка Firefly III для ППОС ОНЕУ.
# Базується на офіційному образі; додає сторінки «Дашборди», «ШІ-аналітика», «Інвентар»,
# «Звітність», «Налаштування ППОС» і проксі до corp-engine.
ARG FIREFLY_TAG=version-6.7.9
FROM fireflyiii/core:${FIREFLY_TAG}

COPY --chown=www-data:www-data overlay/ /var/www/html/
COPY --chown=www-data:www-data install-overlay.php /var/www/html/storage/install-overlay.php

RUN php /var/www/html/storage/install-overlay.php /var/www/html \
 && rm -f /var/www/html/storage/install-overlay.php \
          /var/www/html/bootstrap/cache/config.php \
          /var/www/html/bootstrap/cache/routes-*.php

LABEL org.opencontainers.image.title="Firefly III · ППОС ОНЕУ" \
      org.opencontainers.image.description="Firefly III з модулями monobank/Ощадбанк, дашбордами, ШІ-аналітикою та звітністю (Звіт/Кошторис)"
