FROM python:3.14-slim

LABEL org.opencontainers.image.title="Teamkluft" \
      org.opencontainers.image.description="Vereinskleidung gemeinsam bestellen: Shop für Sammelbestellungen im Verein" \
      org.opencontainers.image.licenses="AGPL-3.0-only" \
      org.opencontainers.image.source="https://github.com/andrewagner86/teamkluft" \
      org.opencontainers.image.url="https://github.com/andrewagner86/teamkluft"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Ghostscript wandelt EPS-Logos für den Textildesigner um.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ghostscript \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

# Statische Dateien zur Build-Zeit sammeln; der Schlüssel wird nur dafür gebraucht.
RUN DJANGO_SECRET_KEY=build-only python manage.py collectstatic --noinput

RUN useradd --system --uid 1000 --home /app shop \
    && mkdir -p /data/media \
    && chown -R shop:shop /data \
    && chmod +x docker/entrypoint.sh

USER shop

# Erst hier, damit eine neue Versionsnummer den Cache der Schritte davor nicht ungültig macht.
ARG TEAMKLUFT_VERSION=dev
ENV SHOP_MEDIA_ROOT=/data/media \
    TEAMKLUFT_VERSION=${TEAMKLUFT_VERSION}
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz')" || exit 1

ENTRYPOINT ["docker/entrypoint.sh"]
# Ohne Steuer-Socket: er läge im nicht beschreibbaren /app und wird nicht gebraucht
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "3", "--access-logfile", "-", "--no-control-socket"]
