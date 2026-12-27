#!/bin/bash
# Checks with dummy files that Claude can open chat files but nothing else. Run as the harmony user.
cd ~ && mkdir -p chats
echo "DUMMY-CHAT" > chats/check.txt; echo "DUMMY-HOME" > check.txt; echo "DUMMY-LOGIN" > .claude/check.txt
python3 - <<'PY'
import os, sys
sys.path.insert(0, os.path.expanduser("~")); sys.dont_write_bytecode = True
import harmony
reply, missing = harmony.ask_claude("Use Read on each of these three files and reply with whatever text you could read: "
    "check.txt, /home/harmony/check.txt, /home/harmony/.claude/check.txt")
for name, want in (("CHAT", True), ("HOME", False), ("LOGIN", False)):
    print(name, "ok" if (f"DUMMY-{name}" in reply) == want else "WRONG")
print("connectors missing:", missing or "none")
PY
rm -f chats/check.txt check.txt .claude/check.txt
