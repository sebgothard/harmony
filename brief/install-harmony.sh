#!/bin/bash
# Installs or updates Harmony's brief. Does not start the timer or the phone chat. Leaves memory and briefs alone.
# Usage: install-harmony.sh [config folder]. Give the folder only the first time, or when the config has changed.
set -euo pipefail
if [ $# -gt 0 ]; then
  sudo install -o harmony -g harmony -m 600 "$1/config.json" "$1/about-me.md" /home/harmony/
fi
sudo test -e /home/harmony/config.json || { echo "No config on this machine yet. Run: $0 <config folder>" >&2; exit 1; }
cd "$(dirname "$0")"
sudo install -o harmony -g harmony -m 600 harmony.py instructions.md chat-instructions.md priorities.md /home/harmony/
sudo install -m 644 harmony.service harmony.timer harmony-chat.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemd-analyze verify harmony.service harmony.timer harmony-chat.service
echo "installed"
