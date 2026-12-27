#!/bin/bash
# Runs Discord on a virtual screen, with notifications.py saving what it shows. "login" also opens the screen for remote viewing.
set -euo pipefail
cd "$(dirname "$0")"
python3 notifications.py "$HOME" &
reader=$!
if [ "${1:-}" = login ]; then
  openbox &
  x11vnc -localhost -no6 -rfbport 5901 -passwdfile "$HOME/vnc-password" -forever -quiet &
  websockify --web /usr/share/novnc 127.0.0.1:6080 127.0.0.1:5901 &
fi
discord >/dev/null 2>&1 &  # its output can contain messages
running() { pgrep -u "$UID" -ix 'discord|updater_bootstr' >/dev/null; }
sleep 30
# Discord closes for a moment when it updates itself. If it or the reader is really gone, stop, and systemd starts everything again.
while kill -0 "$reader" && { running || { sleep 60; running; }; }; do sleep 30; done
echo "Discord or the reader stopped" >&2
exit 1
