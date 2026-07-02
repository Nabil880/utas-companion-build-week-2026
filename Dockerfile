FROM python:3.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY . /app

# Same idea as the old native-Python Render build: DEBUG=1 skips production DB/SECRET_KEY guards.
ENV DJANGO_SETTINGS_MODULE=utascompanion.settings
RUN DEBUG=1 SECRET_KEY=collectstatic-build \
    python manage.py collectstatic --noinput

# Render sets PORT at runtime; allow local `docker run -p 8000:8000` with default 8000.
CMD ["sh", "-c", "exec gunicorn utascompanion.wsgi:application --bind 0.0.0.0:${PORT:-8000} --workers 2 --timeout 120"]
