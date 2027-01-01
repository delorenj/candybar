"""Offline canonical paths, references, revision coupling, and semantics."""

import copy
import hashlib
import json
from pathlib import Path
from uuid import uuid4

import pytest
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

from candybar.events.builders import build_candybar_created, build_candybar_deleted
from candybar.events.parse import parse_envelope

ROOT = Path(__file__).resolve().parents[1] / "schemas"


def validator(name):
    documents = [json.loads((ROOT / path).read_text()) for path in (
        "_common/cloudevent_base.v1.json", "_common/types.v1.json",
        "bloodbank/cron/candybar.created.json", "bloodbank/cron/candybar.deleted.json",
    )]
    registry = Registry().with_resources((doc["$id"], Resource.from_contents(doc)) for doc in documents)
    schema = next(doc for doc in documents if doc["$id"].endswith(f"/{name}.json"))
    return Draft202012Validator(schema, registry=registry, format_checker=FormatChecker())


def test_exact_revision_branches_and_local_shared_references():
    from datetime import UTC, datetime

    common = {"candybar_id": uuid4(), "name": "fixture", "description": "", "tags": []}
    cron = build_candybar_created(**common, schedule="* * * * *").model_dump(mode="json")
    finite = build_candybar_created(**common, dates=["2099-01-01T12:00"]).model_dump(mode="json")
    deleted = build_candybar_deleted(
        candybar_id=common["candybar_id"], name="fixture", deleted_at=datetime.now(UTC),
        reason="manual", last_invocation_id=None,
    ).model_dump(mode="json")
    for event in (cron, finite, deleted):
        validator(event["type"].removeprefix("bloodbank.cron.")).validate(event)
        assert parse_envelope(event).model_dump(mode="json") == event
    for mutation in (
        {"data": {**finite["data"], "schedule": "* * * * *"}},
        {"dataschema": cron["dataschema"]},
        {"schemaref": cron["schemaref"]},
    ):
        event = {**finite, **mutation}
        assert list(validator("candybar.created").iter_errors(event))
    # JSON Schema alone cannot establish a real calendar day; the semantic
    # validator must reject it even when shape validation accepts the string.
    impossible = copy.deepcopy(finite)
    impossible["data"]["dates"] = ["2099-02-30T12:00"]
    with pytest.raises(ValueError):
        parse_envelope(impossible)


def test_legacy_closed_cron_payload_schema_stays_byte_identical():
    # CAND-51 must not relax the separately carried legacy v1 schema.
    original = json.loads((ROOT / "cron/candybar.created.json").read_text())
    canonical = json.loads((ROOT / "bloodbank/cron/candybar.created.json").read_text())
    branch = canonical["oneOf"][0]
    assert original["properties"]["data"] == branch["properties"]["data"]
    assert hashlib.sha256((ROOT / "cron/candybar.updated.json").read_bytes()).hexdigest() == (
        "2fb2432a1fcd8d07ea2774e3cb77b36786d0b6e0d8a5d94f2d2943302aa7c6cd"
    )
