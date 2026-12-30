"""Host-local invocation admission, independent of a registry connection.

Lock files are never unlinked: removing a locked inode would allow another
process to lock a different inode for the same key. Database claim and spawn
fences remain authoritative across hosts.
"""

from __future__ import annotations

import fcntl
import hashlib
import os
from contextlib import asynccontextmanager
from pathlib import Path


@asynccontextmanager
async def host_admission(key: str):
    root = Path(os.environ.get("CANDYBAR_ADMISSION_ROOT") or Path.home() / ".local/state/candybar/admission")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = root / (hashlib.sha256(key.encode("utf-8")).hexdigest() + ".lock")
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
    acquired = False
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            acquired = True
        except BlockingIOError:
            pass
        yield acquired
    finally:
        if acquired:
            fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)
