#!/bin/sh
# Migrate, then serve on $PORT. With WORKERS_IN_API=true this one container is the whole backend.
set -e
alembic upgrade head
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" \
  --timeout-graceful-shutdown 20 --timeout-keep-alive 75
