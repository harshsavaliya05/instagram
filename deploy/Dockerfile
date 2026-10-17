# insta-crm backend image for HF Space (Docker SDK, port 7860).
# Carries Chromium + Xvfb so the scraper runs exactly like local:
# headful logins under a virtual display, human cadence, same code.

FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    LC_ALL=C.UTF-8 \
    LANG=C.UTF-8 \
    DISPLAY=:99 \
    PLAYWRIGHT_BROWSERS_PATH=/opt/pw-browsers \
    SCRAPER_HEADLESS=0

# System deps: Xvfb for headful runs, fonts, and everything Playwright's
# chromium wants (install-deps resolves + installs the right package set).
RUN apt-get update && apt-get install -y --no-install-recommends \
        xvfb \
        fonts-liberation \
        fonts-noto-color-emoji \
        ca-certificates \
        curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /srv/app

# Requirements first for layer caching.
COPY backend/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt \
    && python -m playwright install --with-deps chromium \
    && chmod -R a+rX /opt/pw-browsers

# App source + writable home for runtime files (media, sessions, profiles).
COPY backend/ /srv/app/backend/
RUN useradd -u 1000 -m appuser \
    && mkdir -p /srv/app/backend/media /home/appuser/.cache \
    && chown -R 1000:1000 /srv/app /home/appuser
USER appuser

EXPOSE 7860

COPY space-entrypoint.sh /usr/local/bin/space-entrypoint.sh
ENTRYPOINT ["/usr/local/bin/space-entrypoint.sh"]
