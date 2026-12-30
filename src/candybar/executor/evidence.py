"""Host-local durable terminal evidence; absence is never proof of cessation."""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID

from ..registry.store import TerminalInvocation


def _root() -> Path:
    root = Path(os.environ.get("CANDYBAR_ADMISSION_ROOT") or Path.home() / ".local/state/candybar/admission")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    return root


def _path(invocation_id: UUID) -> Path:
    return _root() / f"outcome-{invocation_id}.json"


def save(rec: TerminalInvocation) -> None:
    """Atomically persist only an observed complete outcome before its DB write."""
    path = _path(rec.invocation_id)
    doc = asdict(rec)
    for key in ("invocation_id", "candybar_id", "started_at", "finished_at", "cost_usd"):
        if doc[key] is not None:
            doc[key] = str(doc[key])
    fd, tmp = tempfile.mkstemp(prefix=".outcome-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(doc, stream, separators=(",", ":"), allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        # Never replace an earlier observed result for the same invocation.
        try:
            os.link(tmp, path)
        except FileExistsError:
            existing = load(rec.invocation_id)
            if existing != rec:
                raise ValueError("conflicting terminal evidence")
        dfd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    finally:
        os.unlink(tmp)


def load(invocation_id: UUID) -> TerminalInvocation | None:
    try:
        fd = os.open(_path(invocation_id), os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, encoding="utf-8") as stream:
        data = json.load(stream)
    for key in ("invocation_id", "candybar_id"):
        data[key] = UUID(data[key])
    for key in ("started_at", "finished_at"):
        data[key] = datetime.fromisoformat(data[key])
    if data["cost_usd"] is not None:
        data["cost_usd"] = Decimal(data["cost_usd"])
    return TerminalInvocation(**data)
