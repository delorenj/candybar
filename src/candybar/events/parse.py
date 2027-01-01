"""Parse inbound `bloodbank.cron.*` envelopes into typed models (AD-3)."""

from __future__ import annotations

from typing import Any

from . import vocabulary as voc
from .envelope import (
    CandybarCompletedEvent,
    CandybarCreatedEvent,
    CandybarDeletedEvent,
    CandybarFailedEvent,
    CandybarInvokeCommand,
    CandybarInvokedEvent,
    CandybarSkippedEvent,
    CandybarStewardCommand,
    CandybarUpdatedEvent,
    Envelope,
    StewardTaskCompletedEvent,
    StewardTaskFailedEvent,
    StewardTaskQueuedEvent,
    StewardTaskStartedEvent,
    TickFiredEvent,
)
from .finite_contract import assert_cron_invariants

_MODEL_BY_TYPE: dict[str, type[Envelope]] = {
    voc.TYPE_TICK_FIRED: TickFiredEvent,
    voc.TYPE_CANDYBAR_CREATED: CandybarCreatedEvent,
    voc.TYPE_CANDYBAR_DELETED: CandybarDeletedEvent,
    voc.TYPE_CANDYBAR_UPDATED: CandybarUpdatedEvent,
    voc.TYPE_CANDYBAR_INVOKED: CandybarInvokedEvent,
    voc.TYPE_CANDYBAR_COMPLETED: CandybarCompletedEvent,
    voc.TYPE_CANDYBAR_FAILED: CandybarFailedEvent,
    voc.TYPE_CANDYBAR_SKIPPED: CandybarSkippedEvent,
    voc.TYPE_CANDYBAR_INVOKE: CandybarInvokeCommand,
    voc.TYPE_CANDYBAR_STEWARD: CandybarStewardCommand,
    voc.TYPE_STEWARD_TASK_QUEUED: StewardTaskQueuedEvent,
    voc.TYPE_STEWARD_TASK_STARTED: StewardTaskStartedEvent,
    voc.TYPE_STEWARD_TASK_COMPLETED: StewardTaskCompletedEvent,
    voc.TYPE_STEWARD_TASK_FAILED: StewardTaskFailedEvent,
}


def parse_envelope(raw: dict[str, Any]) -> Envelope:
    """Validate a wire dict into its typed envelope model.

    Raises TypeError for a missing/non-string `type`, ValueError for an
    unknown `type`; pydantic ValidationError for a known type whose envelope
    fails the contract (subject/kind marker mismatch, tense violation, bad
    payload, ...).
    """
    assert_cron_invariants(raw)
    type_ = raw.get("type")
    if not isinstance(type_, str):
        raise TypeError("envelope has no string 'type'")
    model = _MODEL_BY_TYPE.get(type_)
    if model is None:
        raise ValueError(f"type {type_!r} is not in the locked cron vocabulary")
    return model.model_validate(raw)
