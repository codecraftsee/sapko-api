import pytest


def _register(client, email: str) -> dict:
    client.post("/api/auth/register", json={
        "accept_privacy": True,
        "email": email,
        "password": "Test12345!",
        "full_name": email.split("@")[0],
        "city": "Beograd",
    })
    resp = client.post(
        "/api/auth/login",
        data={"username": email, "password": "Test12345!"},
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _report(client, headers, type_: str, lat: float, lng: float, species: str = "dog") -> str:
    r = client.post("/api/urgent", headers=headers, json={
        "type": type_,
        "species": species,
        "title": f"{type_} test",
        "description": "Opis",
        "city": "Beograd",
        "lat": lat,
        "lng": lng,
    })
    assert r.status_code == 201, r.text
    assert r.json()["lat"] == lat
    return r.json()["id"]


@pytest.fixture
def owner(client):
    return _register(client, "owner@test.rs")


@pytest.fixture
def finder(client):
    return _register(client, "finder@test.rs")


def test_nearby_found_report_is_suggested(client, owner, finder):
    lost_id = _report(client, owner, "lost_pet", 44.8125, 20.4612)
    found_id = _report(client, finder, "injured_stray", 44.8150, 20.4650)  # ~400 m away

    r = client.get(f"/api/urgent/{lost_id}/potential-matches")
    assert r.status_code == 200, r.text
    matches = r.json()
    assert len(matches) == 1
    assert matches[0]["other"]["id"] == found_id
    assert matches[0]["status"] == "suggested"

    # Asking again returns the same stored suggestion, not a duplicate.
    again = client.get(f"/api/urgent/{lost_id}/potential-matches").json()
    assert [m["id"] for m in again] == [matches[0]["id"]]


def test_far_or_other_species_reports_are_not_suggested(client, owner, finder):
    lost_id = _report(client, owner, "lost_pet", 44.8125, 20.4612)
    _report(client, finder, "injured_stray", 45.2671, 19.8335)  # Novi Sad, ~70 km
    _report(client, finder, "injured_stray", 44.8130, 20.4620, species="cat")

    assert client.get(f"/api/urgent/{lost_id}/potential-matches").json() == []


def test_confirm_resolves_both_reports(client, owner, finder):
    lost_id = _report(client, owner, "lost_pet", 44.8125, 20.4612)
    found_id = _report(client, finder, "injured_stray", 44.8150, 20.4650)
    match_id = client.get(f"/api/urgent/{lost_id}/potential-matches").json()[0]["id"]

    r = client.post(f"/api/urgent/matches/{match_id}/confirm", headers=finder)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "confirmed"
    assert r.json()["other"]["id"] == lost_id  # relative to the finder's own report

    for rid in (lost_id, found_id):
        assert client.get(f"/api/urgent/{rid}").json()["status"] == "resolved"


def test_only_report_authors_can_confirm_or_reject(client, owner, finder):
    lost_id = _report(client, owner, "lost_pet", 44.8125, 20.4612)
    _report(client, finder, "injured_stray", 44.8150, 20.4650)
    match_id = client.get(f"/api/urgent/{lost_id}/potential-matches").json()[0]["id"]
    stranger = _register(client, "stranger@test.rs")

    assert client.post(f"/api/urgent/matches/{match_id}/confirm", headers=stranger).status_code == 403
    assert client.post(f"/api/urgent/matches/{match_id}/reject", headers=stranger).status_code == 403

    r = client.post(f"/api/urgent/matches/{match_id}/reject", headers=owner)
    assert r.status_code == 200
    assert r.json()["status"] == "rejected"
    assert client.get(f"/api/urgent/{lost_id}/potential-matches").json() == []


def test_near_filter_on_list(client, owner):
    near_id = _report(client, owner, "lost_pet", 44.8125, 20.4612)
    _report(client, owner, "lost_pet", 45.2671, 19.8335)

    r = client.get("/api/urgent", params={"near_lat": 44.8130, "near_lng": 20.4620, "radius_m": 2000})
    assert r.status_code == 200
    assert [x["id"] for x in r.json()] == [near_id]
