# Production backend image: API + Chromium/Xvfb for the scraper.
# Build context is ./backend, so secrets (.env) and local media/sessions are
# never copied into the image.
FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app \
    LC_ALL=C.UTF-8 \
    LANG=C.UTF-8 \
    HOME=/home/appuser \
    DISPLAY=:99 \
    PLAYWRIGHT_BROWSERS_PATH=/opt/pw-browsers \
    SCRAPER_HEADLESS=0

RUN apt-get update && apt-get install -y --no-install-recommends \
        xvfb \
        fonts-liberation \
        fonts-noto-color-emoji \
        ca-certificates \
        curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Requirements first for layer caching.
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt \
    && python -m playwright install --with-deps chromium \
    && chmod -R a+rX /opt/pw-browsers

COPY app /app/app
# Alembic is needed by the one-shot migrate service (and by
# `python -m app.migrate` when AUTO_SCHEMA is enabled).
COPY alembic.ini /app/alembic.ini
COPY alembic /app/alembic
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

RUN useradd -u 1000 -m appuser \
    && mkdir -p /app/media /app/.sessions /app/.login-profiles \
    && chown -R appuser:appuser /app \
    && chmod +x /usr/local/bin/docker-entrypoint.sh

USER appuser
EXPOSE 8000

ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
