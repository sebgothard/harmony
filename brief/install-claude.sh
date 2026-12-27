#!/bin/bash
# Installs Claude Code from Anthropic's signed apt repository and creates a limited user for it. Does not log in.
set -euo pipefail
want=31DDDE24DDFAB679F42D7BD2BAA929FF1A7ECACE
tmp=$(mktemp)
trap 'rm -f "$tmp"' EXIT
curl -fsSL https://downloads.claude.ai/keys/claude-code.asc -o "$tmp"
got=$(gpg --show-keys --with-colons "$tmp" | awk -F: '$1=="pub"{p=1} $1=="fpr"&&p{print $10; p=0}')
if [ "$got" != "$want" ]; then
  echo "Signing key does not match, stopping. Got: $got" >&2
  exit 1
fi
sudo install -d -m 755 /etc/apt/keyrings
sudo install -m 644 "$tmp" /etc/apt/keyrings/claude-code.asc
echo "deb [signed-by=/etc/apt/keyrings/claude-code.asc] https://downloads.claude.ai/claude-code/apt/stable stable main" |
  sudo tee /etc/apt/sources.list.d/claude-code.list
sudo apt-get update
sudo apt-get install -y claude-code
id harmony &>/dev/null || sudo useradd --create-home --shell /bin/bash harmony
sudo chmod 700 /home/harmony
id harmony
sudo -iu harmony claude --version
