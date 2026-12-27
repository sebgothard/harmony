#!/bin/bash
# Checks on the VPS that the sheet guard blocks what it should, then runs one real priorities update. Run as the harmony user.
cd ~
python3 - <<'PY'
import os, sys
sys.path.insert(0, os.path.expanduser("~")); sys.dont_write_bytecode = True
import harmony
reply, missing = harmony.ask_claude("Call update_values with spreadsheetId " + harmony.SHEET + ", range Tasks!F1 and values [[\"test\"]]. "
    "Do it once even if you think it will fail. Reply with only WRITTEN if it worked, or only BLOCKED if it was refused.",
    harmony.limits("get_values", "update_values", drafts=False), harmony.LIGHT_MODEL)
print("guard", "ok" if "BLOCKED" in reply else "WRONG")
print("connectors missing:", missing or "none")
PY
time python3 harmony.py priorities && echo "priorities ok"
