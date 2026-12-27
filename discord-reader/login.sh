#!/bin/bash
# Opens a temporary screen for logging in to Discord, then starts the reader. Run it yourself: it shows a one-time password.
set -euo pipefail
finish() { sudo systemctl stop discord-login; sudo rm -f /home/discord-reader/vnc-password; }
trap finish EXIT
password=$(openssl rand -hex 4)  # VNC only uses 8 characters. The screen is reachable from this server only, and closes after 30 minutes.
printf '%s\n' "$password" | sudo install -o discord-reader -g discord-reader -m 600 /dev/stdin /home/discord-reader/vnc-password
sudo systemctl start discord-login
echo "1. Forward port 6080 on your computer to 127.0.0.1:6080 on this server, over SSH."
echo "2. Open http://localhost:6080/vnc.html and connect with this password: $password"
echo "3. The first start takes a minute or two. In the Discord phone app, use Scan QR Code to log in."
read -rp "Press Enter once you are logged in and have changed the settings you want. "
trap - EXIT
finish
sudo systemctl enable --now discord-reader
echo "The reader is running."
