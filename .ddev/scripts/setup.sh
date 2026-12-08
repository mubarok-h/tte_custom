#!/usr/bin/env bash
# Idempoten: dibuat untuk dipanggil otomatis oleh hook post-start DDEV.
set -euo pipefail

cd /var/www/html

STAMP=".venv/.requirements-installed"

if [ ! -f .env ]; then
    cp .env.example .env
    sed -i \
        -e 's|^TTE_PUBLIC_BASE_URL=.*|TTE_PUBLIC_BASE_URL=https://tte.ddev.site:8001|' \
        -e 's|^TTE_VERIFY_BASE_URL=.*|TTE_VERIFY_BASE_URL=https://tte.ddev.site:8001|' \
        -e "s|^TTE_TOKEN_SECRET=.*|TTE_TOKEN_SECRET=$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')|" \
        .env
fi

if [ ! -f data/pki/rektor.p12 ]; then
    bash ca/scripts/bootstrap-dev.sh
fi

if [ ! -x .venv/bin/uvicorn ] || [ requirements.txt -nt "$STAMP" ] || [ requirements-dev.txt -nt "$STAMP" ]; then
    python3 -m venv .venv
    .venv/bin/pip install -q -r requirements-dev.txt
    touch "$STAMP"
fi

# Pastikan berkas yang ditulis root (saat hook berjalan sebagai root)
# tetap bisa diubah dari host (uid 1000).
if [ "$(id -u)" = "0" ]; then
    owner_uid=$(stat -c %u /var/www/html)
    owner_gid=$(stat -c %g /var/www/html)
    chown -R "$owner_uid:$owner_gid" .venv data .env
fi
