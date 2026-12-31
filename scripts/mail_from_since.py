#!/usr/bin/env python3
"""Exit 0 when ACCOUNT holds mail from any SENDER newer than EPOCH, 75 when it does not, 1 on error.

    mail_from_since.py [--match GMAIL_QUERY] ACCOUNT EPOCH SENDER [SENDER...]

--match narrows it, for a sender that mails about many things: --match '"Issue 123" "added comment"'. A check command for single_use.py. Reads Gmail through gog; prints nothing about the message.
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("--match", default="")
parser.add_argument("account")
parser.add_argument("epoch", type=int)
parser.add_argument("senders", nargs="+")
args = parser.parse_args()
query = f"in:anywhere from:({' OR '.join(args.senders)}) after:{args.epoch} {args.match}".strip()
gog = str(Path.home() / ".local/bin/gog")
found = subprocess.run(
    [gog, "-a", args.account, "--no-input", "gmail", "messages", "search", query, "--max", "5", "-j"],
    capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL, check=False,
)
if found.returncode != 0:
    sys.exit(f"gog failed: {found.stderr.strip()[-200:]}")
data = json.loads(found.stdout)
if "messages" not in data:
    sys.exit("unexpected gog output")
sys.exit(0 if data["messages"] else 75)
