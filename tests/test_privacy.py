import pytest


def _register(client, email: str, phone: str = "+381601234567") -> dict:
    client.post("/api/auth/register", json={
        "email": email,
        "password": "Test12345!",
        "full_name": email.split("@")[0],
        "phone": phone,
        "city": "Beograd",
    })
    resp = client.post(
        "/api/auth/login",
        data={"username": email, "password": "Test12345!"},
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _listing(client, headers, name: str = "Reks") -> dict:
    pet = client.post("/api/pets", headers=headers, json={
        "species": "dog", "name": name, "description": "Dobar pas.",
    }).json()
    r = client.post("/api/adoption", headers=headers, json={"pet_id": pet["id"], "city": "Beograd"})
    assert r.status_code == 201, r.text
    return r.json()


def _report(client, headers, type_: str = "lost_pet", lat: float = 44.812345, lng: float = 20.461278) -> dict:
    r = client.post("/api/urgent", headers=headers, json={
        "type": type_,
        "species": "dog",
        "title": "Test",
        "description": "Opis",
        "city": "Beograd",
        "lat": lat,
        "lng": lng,
        "contact_phone": "+381609999999",
    })
    assert r.status_code == 201, r.text
    return r.json()


@pytest.fixture
def poster(client):
    return _register(client, "poster@test.rs")


@pytest.fixture
def visitor(client):
    return _register(client, "visitor@test.rs", phone="+381611111111")


def _assert_hidden(person: dict) -> None:
    assert person["full_name"] == "poster"
    assert person["city"] == "Beograd"
    assert person["phone"] is None
    assert person["email"] is None


def _assert_visible(person: dict) -> None:
    assert person["phone"] == "+381601234567"
    assert person["email"] == "poster@test.rs"


# ---------- contact privacy ----------

def test_adoption_contacts_hidden_for_anonymous(client, poster):
    listing = _listing(client, poster)
    # The author sees their own contact data on create.
    _assert_visible(listing["owner"])

    _assert_hidden(client.get("/api/adoption").json()[0]["owner"])
    _assert_hidden(client.get(f"/api/adoption/{listing['id']}").json()["owner"])


def test_adoption_contacts_visible_when_logged_in(client, poster, visitor):
    listing = _listing(client, poster)
    _assert_visible(client.get("/api/adoption", headers=visitor).json()[0]["owner"])
    _assert_visible(client.get(f"/api/adoption/{listing['id']}", headers=visitor).json()["owner"])


def test_invalid_token_is_treated_as_anonymous(client, poster):
    _listing(client, poster)
    r = client.get("/api/adoption", headers={"Authorization": "Bearer not-a-token"})
    assert r.status_code == 200
    _assert_hidden(r.json()[0]["owner"])


def test_urgent_contacts_hidden_for_anonymous(client, poster):
    req = _report(client, poster)
    assert req["contact_phone"] == "+381609999999"
    _assert_visible(req["author"])

    for body in (client.get("/api/urgent").json()[0], client.get(f"/api/urgent/{req['id']}").json()):
        assert body["contact_phone"] is None
        _assert_hidden(body["author"])


def test_urgent_contacts_visible_when_logged_in(client, poster, visitor):
    req = _report(client, poster)
    for body in (
        client.get("/api/urgent", headers=visitor).json()[0],
        client.get(f"/api/urgent/{req['id']}", headers=visitor).json(),
    ):
        assert body["contact_phone"] == "+381609999999"
        _assert_visible(body["author"])


def test_potential_match_other_contacts(client, poster, visitor):
    found = _report(client, poster, "injured_stray", 44.8150, 20.4650)
    lost = _report(client, visitor, "lost_pet", 44.8125, 20.4612)

    anon = client.get(f"/api/urgent/{lost['id']}/potential-matches").json()
    assert anon[0]["other"]["id"] == found["id"]
    assert anon[0]["other"]["contact_phone"] is None
    _assert_hidden(anon[0]["other"]["author"])

    logged = client.get(f"/api/urgent/{lost['id']}/potential-matches", headers=visitor).json()
    assert logged[0]["other"]["contact_phone"] == "+381609999999"
    _assert_visible(logged[0]["other"]["author"])


# ---------- approximate location ----------

def test_urgent_coordinates_are_rounded_publicly(client, poster, visitor):
    req = _report(client, poster, lat=44.812345, lng=20.461278)
    for headers in ({}, visitor, poster):
        for body in (
            client.get("/api/urgent", headers=headers).json()[0],
            client.get(f"/api/urgent/{req['id']}", headers=headers).json(),
        ):
            assert body["lat"] == 44.812
            assert body["lng"] == 20.461


def test_near_filter_uses_exact_coordinates(client, poster):
    # Public coords are rounded (~123 m off here), but the radius is measured from the exact point.
    req = _report(client, poster, lat=44.81249, lng=20.46149)
    params = {"near_lat": 44.81249, "near_lng": 20.46149 + 0.0009, "radius_m": 75}  # ~71 m east
    assert [x["id"] for x in client.get("/api/urgent", params=params).json()] == [req["id"]]


# ---------- mine ----------

def test_my_adoptions_only_own_any_status(client, poster, visitor):
    first = _listing(client, poster, "Prvi")
    second = _listing(client, poster, "Drugi")
    _listing(client, visitor, "Tuđi")
    client.put(f"/api/adoption/{first['id']}", headers=poster, json={"status": "closed"})

    r = client.get("/api/adoption/mine", headers=poster)
    assert r.status_code == 200, r.text
    body = r.json()
    assert [l["id"] for l in body] == [second["id"], first["id"]]
    assert body[1]["status"] == "closed"
    assert body[0]["pet"]["name"] == "Drugi"
    assert body[0]["pet"]["photos"] == []
    _assert_visible(body[0]["owner"])

    assert client.get("/api/adoption/mine").status_code == 401


def test_my_urgent_only_own_any_status(client, poster, visitor):
    first = _report(client, poster)
    second = _report(client, poster, "food_donation")
    _report(client, visitor)
    client.put(f"/api/urgent/{first['id']}", headers=poster, json={"status": "resolved"})

    r = client.get("/api/urgent/mine", headers=poster)
    assert r.status_code == 200, r.text
    body = r.json()
    assert [x["id"] for x in body] == [second["id"], first["id"]]
    assert body[1]["status"] == "resolved"
    assert body[0]["photos"] == []
    assert body[0]["contact_phone"] == "+381609999999"
    _assert_visible(body[0]["author"])

    assert client.get("/api/urgent/mine").status_code == 401


# ---------- limits ----------

@pytest.mark.parametrize("path", ["/api/adoption", "/api/urgent"])
@pytest.mark.parametrize("limit,expected", [(0, 422), (1, 200), (200, 200), (201, 422)])
def test_list_limit_bounds(client, path, limit, expected):
    assert client.get(path, params={"limit": limit}).status_code == expected
