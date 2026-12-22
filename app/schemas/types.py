"""Field types shared by the API schemas."""
from datetime import datetime, timezone
from typing import Annotated

from pydantic import PlainSerializer


def _utc_iso(value: datetime) -> str:
    """The database stores UTC without a zone; say so in the JSON, or clients read it as local time."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


# A timestamp sent to clients as ISO 8601 UTC with a `Z`, e.g. "2026-12-22T10:00:00Z".
# Only JSON output changes: request parsing and the stored value stay as they are.
UtcDateTime = Annotated[datetime, PlainSerializer(_utc_iso, return_type=str, when_used="json")]
