#!/bin/sh
# Runs every time the container starts, before the main command (CMD).
set -e

echo "Applying database migrations..."
python manage.py migrate --noinput

if [ -n "$PROMETHEUS_MULTIPROC_DIR" ]; then
    rm -rf "$PROMETHEUS_MULTIPROC_DIR"
    mkdir -p "$PROMETHEUS_MULTIPROC_DIR"
fi

exec "$@"
