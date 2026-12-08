#!/usr/bin/env bash
# Menjalankan server aplikasi; dipanggil supervisord (web_extra_daemons).
set -euo pipefail

# Supervisord menjalankan proses sebagai root; turunkan ke pemilik project
# agar berkas hasil aplikasi (data/tte.db, PDF) tidak menjadi milik root.
if [ "$(id -u)" = "0" ]; then
    exec setpriv \
        --reuid="$(stat -c %u /var/www/html)" \
        --regid="$(stat -c %g /var/www/html)" \
        --init-groups \
        "$0" "$@"
fi

cd /var/www/html

# Tunggu sampai hook post-start selesai menyiapkan venv.
for _ in $(seq 1 600); do
    if [ -x .venv/bin/uvicorn ]; then
        break
    fi
    sleep 1
done

if [ ! -x .venv/bin/uvicorn ]; then
    echo "venv belum siap: .venv/bin/uvicorn tidak ditemukan" >&2
    exit 1
fi

exec .venv/bin/uvicorn tte_core.app:app \
    --host 0.0.0.0 \
    --port 8000 \
    --reload \
    --reload-dir tte_core
