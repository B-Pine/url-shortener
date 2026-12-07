# Single stage: nothing to compile, so a builder stage would add nothing.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN useradd --create-home appuser

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .

USER appuser

# No entrypoint script: there are no migrations (no database).
# Threads, because the work is waiting on other websites (I/O), not CPU.
CMD ["gunicorn", "preview_project.wsgi:application", "--bind", "0.0.0.0:8001", "--threads", "4", "--timeout", "30"]
