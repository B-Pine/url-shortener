#!/bin/sh
# Runs every time the container starts, before the main command (CMD).
set -e

echo "Applying database migrations..."
python manage.py migrate --noinput

exec "$@"
