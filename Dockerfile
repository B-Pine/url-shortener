# Stage 1: install dependencies
FROM python:3.12-slim AS builder

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt

# Stage 2: final runtime image
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN useradd --create-home appuser

WORKDIR /app

COPY --from=builder /install /usr/local
COPY . .

RUN SECRET_KEY=build-only DATABASE_URL=sqlite:///tmp.db REDIS_URL=redis://build-only:6379/0 CELERY_BROKER_URL=redis://build-only:6379/1 python manage.py collectstatic --noinput

USER appuser

# Migrations need a live database, which only exists at runtime, so they run
# at container start (see docker-entrypoint.sh), never in a RUN step.
ENTRYPOINT ["sh", "/app/docker-entrypoint.sh"]
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--threads", "4"]
