#!/bin/sh
set -e

mkdir -p /app/data /app/log
cd /app

uvicorn app.main:app --host 127.0.0.1 --port 8000 &
exec nginx -g 'daemon off;'
