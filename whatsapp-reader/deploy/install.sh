#!/bin/bash
# Installs or updates the reader. Does not link WhatsApp or (re)start the service.
set -euo pipefail
cd "$(dirname "$0")"
sha256sum -c whatsapp-reader.sha256  # checks the upload, made by the build step in the README
id whatsapp-reader &>/dev/null || sudo useradd --system --home-dir /var/lib/whatsapp-reader --shell /usr/sbin/nologin whatsapp-reader
sudo install -d -o whatsapp-reader -g whatsapp-reader -m 700 /var/lib/whatsapp-reader
sudo install -m 755 whatsapp-reader /usr/local/bin/whatsapp-reader
sudo install -m 644 whatsapp-reader.service /etc/systemd/system/whatsapp-reader.service
sudo systemctl daemon-reload
sudo systemd-analyze verify whatsapp-reader.service
