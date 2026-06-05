FROM python:3.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /app

# CDP PDF export: converts generated .docx via LibreOffice headless (`soffice` on PATH).
# fonts-liberation: metric-compatible serif/sans when MS fonts are absent (PDF closer to Times/Calibri).
# Mirror fallback helps when one Debian CDN endpoint is temporarily unavailable.
RUN set -eux; \
    export DEBIAN_FRONTEND=noninteractive; \
    rm -f /etc/apt/sources.list.d/debian.sources; \
    for mirror in deb.debian.org ftp.us.debian.org ftp.debian.org; do \
        printf "deb https://%s/debian bookworm main\n" "$mirror" > /etc/apt/sources.list; \
        printf "deb https://%s/debian bookworm-updates main\n" "$mirror" >> /etc/apt/sources.list; \
        printf "deb https://%s/debian-security bookworm-security main\n" "$mirror" >> /etc/apt/sources.list; \
        if apt-get update -o Acquire::Retries=3 -o Acquire::https::Timeout=30; then \
            if apt-get install -y --no-install-recommends \
                -o Acquire::Retries=3 \
                -o Acquire::https::Timeout=30 \
                libreoffice-writer \
                fonts-liberation; then \
                break; \
            fi; \
        fi; \
        echo "Mirror failed: $mirror"; \
    done; \
    dpkg -s libreoffice-writer fonts-liberation > /dev/null; \
    rm -rf /var/lib/apt/lists/*

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY . /app

# Same idea as the old native-Python Render build: DEBUG=1 skips production DB/SECRET_KEY guards.
ENV DJANGO_SETTINGS_MODULE=utascompanion.settings
RUN DEBUG=1 SECRET_KEY=collectstatic-build \
    python manage.py collectstatic --noinput

# Render sets PORT at runtime; allow local `docker run -p 8000:8000` with default 8000.
CMD ["sh", "-c", "exec gunicorn utascompanion.wsgi:application --bind 0.0.0.0:${PORT:-8000} --workers 2 --timeout 120"]
