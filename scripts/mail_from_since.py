#!/usr/bin/env python3
"""Exit 0 when ACCOUNT holds mail from any SENDER newer than EPOCH, 75 when it does not, 1 on error.

    mail_from_since.py ACCOUNT EPOCH SENDER [SENDER...]

A check command for single_use.py. Reads Gmail through gog; prints nothing about the message.
"""

import json
import subprocess
import sys
from pathlib import Path

account, epoch, senders = sys.argv[1], int(sys.argv[2]), sys.argv[3:]
if not senders:
    sys.exit("no sender given")
query = f"in:anywhere from:({' OR '.join(senders)}) after:{epoch}"
gog = str(Path.home() / ".local/bin/gog")
found = subprocess.run(
    [gog, "-a", account, "--no-input", "gmail", "messages", "search", query, "--max", "5", "-j"],
    capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL, check=False,
)
if found.returncode != 0:
    sys.exit(f"gog failed: {found.stderr.strip()[-200:]}")
data = json.loads(found.stdout)
if "messages" not in data:
    sys.exit("unexpected gog output")
sys.exit(0 if data["messages"] else 75)
