#!/bin/bash
# Installs or updates the Discord reader. Does not log in to Discord or start the reader.
set -euo pipefail
cd "$(dirname "$0")"
export NEEDRESTART_MODE=l DEBIAN_FRONTEND=noninteractive  # don't restart other services on this server
if ! command -v discord >/dev/null; then
  deb=$(mktemp --suffix=.deb)
  trap 'rm -f "$deb"' EXIT
  curl -fsSL https://stable.dl2.discordapp.net/distro/app/stable/linux/x64/1.0.177/Discord.deb -o "$deb"
  echo "fa63dab2d34a6c45060930816adb97d32d224f6d02c0e3900231fa6352b60e71  $deb" | sha256sum -c
  chmod 644 "$deb"
  sudo apt-get update -q
  sudo --preserve-env=NEEDRESTART_MODE,DEBIAN_FRONTEND apt-get install -y --no-install-recommends \
    xvfb xauth openbox x11vnc novnc websockify procps python3-dbus python3-gi fonts-liberation "$deb"
fi
# Has to be under /home, where Discord's own AppArmor profile expects it.
id discord-reader &>/dev/null || sudo useradd --create-home --shell /usr/sbin/nologin discord-reader
sudo chmod 700 /home/discord-reader
sudo install -d -m 755 /opt/discord-reader
sudo install -m 644 notifications.py /opt/discord-reader/
sudo install -m 755 session.sh /opt/discord-reader/
sudo install -m 644 discord-reader.service discord-login.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemd-analyze verify discord-reader.service discord-login.service
echo "installed"
