"""Timestamps in API responses are UTC and say so with a `Z`, so clients don't read them as local time."""
import re
from datetime import datetime, timedelta, timezone

from app.schemas.types import _utc_iso

UTC_Z = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z$")


def test_naive_value_is_labelled_utc():
    assert _utc_iso(datetime(2026, 12, 22, 10, 0)) == "2026-12-22T10:00:00Z"


def test_aware_value_is_converted_to_utc():
    belgrade = timezone(timedelta(hours=1))
    assert _utc_iso(datetime(2026, 12, 22, 11, 0, tzinfo=belgrade)) == "2026-12-22T10:00:00Z"


def test_responses_send_utc_with_z(client, auth_headers):
    me = client.get("/api/auth/me", headers=auth_headers).json()
    assert UTC_Z.match(me["created_at"]), me["created_at"]

    pet = client.post("/api/pets", headers=auth_headers, json={
        "species": "dog", "name": "Reks", "age_years": 3, "sex": "male", "size": "medium",
    }).json()
    assert UTC_Z.match(pet["created_at"]), pet["created_at"]

    # The form sends the deadline without a zone; it comes back as the same moment, labelled UTC.
    r = client.post("/api/urgent", headers=auth_headers, json={
        "type": "blood", "species": "dog", "title": "Hitno krv", "description": "Opis",
        "city": "Beograd", "deadline": "2026-12-25T12:00:00",
    })
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["deadline"] == "2026-12-25T12:00:00Z"
    assert UTC_Z.match(body["created_at"]), body["created_at"]
