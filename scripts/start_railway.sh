#!/bin/sh
set -e

mkdir -p "${UPLOAD_DIR:-/data/uploads}"

i=0
until python -m app.seed; do
  i=$((i + 1))
  if [ "$i" -ge 15 ]; then
    echo "seed failed after $i attempts" >&2
    exit 1
  fi
  echo "Waiting for database before seeding (attempt $i)..."
  sleep 2
done

export RUN_EMBEDDED_WORKER=true
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}"
