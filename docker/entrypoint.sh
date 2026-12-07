#!/bin/sh
set -e

mkdir -p /app/storage /app/storage/backups /app/logs

if [ "$(id -u)" = "0" ]; then
    chown -R quant:quant /app/storage /app/logs
    exec gosu quant "$@"
fi

exec "$@"
