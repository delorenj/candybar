"""CAND-51 semantic validator carried from Bloodbank e03ab5c95b6f.

The constants and assert_cron_invariants body below are canonical verbatim.
No schema fetch or producer past/DST policy is performed by this wire check.
"""
import re
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class ContractViolation(ValueError):
    pass


def _is_rfc3339_datetime(value):
    try:
        return datetime.fromisoformat(value).utcoffset() is not None
    except (ValueError, TypeError):
        return False


CRON_CREATED_TYPE = "bloodbank.cron.candybar.created"
CRON_DELETED_TYPE = "bloodbank.cron.candybar.deleted"
_CRON_SLUG = re.compile(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?")
_CRON_UUID = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)
_CRON_LOCAL_MINUTE = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(:00)?"
)
_CRON_UTC_TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(\.[0-9]+)?(Z|\+00:00)"
)


def assert_cron_invariants(envelope: dict) -> None:
    """CAND-51 only: closed representations, local semantics, handles and identity.

    Do not resolve local dates to UTC here: gap/fold, past/missed and control
    policies belong to the Candybar owner gate, not this wire validator.
    """
    ce_type = envelope.get("type")
    if ce_type not in {CRON_CREATED_TYPE, CRON_DELETED_TYPE}:
        return

    def refuse(message: str) -> None:
        raise ContractViolation(f"{ce_type}: {message}")

    data = envelope.get("data")
    if not isinstance(data, dict):
        refuse("data must be an object")
    version = data.get("schema_version")
    supported = (1, 2) if ce_type == CRON_CREATED_TYPE else (1,)
    if isinstance(version, bool) or version not in supported:
        refuse(f"unsupported data.schema_version; expected {supported}")
    revision = int(version)
    for field, expected in (
        ("dataschema", f"apicurio://holyfields/{ce_type}/versions/{revision}"),
        ("schemaref", f"{ce_type}.v{revision}"),
    ):
        if envelope.get(field) != expected:
            refuse(f"{field} must agree with data.schema_version ({revision})")

    required = {"schema_version", "candybar_id", "name"}
    optional: set[str] = set()
    if ce_type == CRON_CREATED_TYPE:
        required |= {"description", "tags", "noise"}
        optional.add("enabled")
        if revision == 1:
            required.add("schedule")
            optional.add("timezone")
        else:
            required |= {"dates", "timezone"}
    else:
        required |= {"deleted_at", "reason", "last_invocation_id"}
    missing = required - data.keys()
    unknown = data.keys() - required - optional
    if missing or unknown:
        refuse(f"data missing fields {sorted(missing)}; unknown fields {sorted(unknown)}")
    candybar_id = data["candybar_id"]
    if not isinstance(candybar_id, str) or not _CRON_UUID.fullmatch(candybar_id):
        refuse("data.candybar_id must be a UUID")
    if envelope.get("ordering_key") != f"candybar:{candybar_id}":
        refuse("ordering_key must equal candybar:<data.candybar_id> exactly")
    name = data["name"]
    # v1 retains even the original JSON Schema regex's terminal-newline
    # allowance ($ versus fullmatch); new representations use strict slugs.
    legacy_name = ce_type == CRON_CREATED_TYPE and revision == 1
    valid_name = isinstance(name, str) and (
        re.match(_CRON_SLUG.pattern + "$", name) if legacy_name else _CRON_SLUG.fullmatch(name)
    )
    if not valid_name:
        refuse("data.name must be a lowercase slug")
    if ce_type == CRON_DELETED_TYPE:
        last = data["last_invocation_id"]
        if last is not None and (not isinstance(last, str) or not _CRON_UUID.fullmatch(last)):
            refuse("data.last_invocation_id must be a UUID or explicit null")
        if data["reason"] not in ("manual", "schedule_exhausted"):
            refuse("data.reason must be manual or schedule_exhausted")
        deleted_at = data["deleted_at"]
        if (
            not isinstance(deleted_at, str)
            or not _CRON_UTC_TIMESTAMP.fullmatch(deleted_at)
            or not _is_rfc3339_datetime(deleted_at)
        ):
            refuse("data.deleted_at must be a real UTC RFC3339 timestamp")
        try:
            datetime(
                int(deleted_at[0:4]), int(deleted_at[5:7]), int(deleted_at[8:10]),
                int(deleted_at[11:13]), int(deleted_at[14:16]), int(deleted_at[17:19]),
            )
        except ValueError:
            refuse("data.deleted_at must be a real UTC RFC3339 timestamp")
        return

    if not isinstance(data["description"], str):
        refuse("data.description must be a string")
    tags = data["tags"]
    if not isinstance(tags, list) or any(not isinstance(t, str) or not t for t in tags):
        refuse("data.tags must be an array of nonempty strings")
    for field in ("noise", "enabled"):
        if field in data and not isinstance(data[field], bool):
            refuse(f"data.{field} must be boolean")
    if "timezone" in data and (not isinstance(data["timezone"], str) or not data["timezone"]):
        refuse("data.timezone must be a nonempty string")
    if revision == 1:
        if not isinstance(data["schedule"], str) or not data["schedule"]:
            refuse("data.schedule must be a nonempty string")
        return  # Preserve v1's optional free-string timezone, not new IANA rules.

    zone = data["timezone"]
    try:
        if zone in {"localtime", "posixrules"} or zone.startswith(("posix/", "right/")):
            raise ValueError("not an IANA zone key")
        ZoneInfo(zone)
    except (ZoneInfoNotFoundError, ValueError):
        refuse("data.timezone must name an actual locally available IANA timezone")
    dates = data["dates"]
    if not isinstance(dates, list) or not dates:
        refuse("data.dates must be a nonempty array")
    seen: set[datetime] = set()
    for value in dates:
        if not isinstance(value, str) or not _CRON_LOCAL_MINUTE.fullmatch(value):
            refuse("data.dates entries must be local YYYY-MM-DDTHH:MM or YYYY-MM-DDTHH:MM:00")
        try:
            minute = datetime(
                int(value[0:4]), int(value[5:7]), int(value[8:10]),
                int(value[11:13]), int(value[14:16]),
            )
        except ValueError:
            refuse("data.dates entries must be real calendar minutes")
        if minute in seen:
            refuse("data.dates contains duplicate/equivalent local minutes")
        seen.add(minute)

