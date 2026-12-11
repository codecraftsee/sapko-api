def test_create_adoption_flow(client, auth_headers):
    r = client.post("/api/pets", headers=auth_headers, json={
        "species": "dog",
        "name": "Reks",
        "age_years": 3,
        "sex": "male",
        "size": "medium",
        "description": "Dobar i nežan pas, traži dom.",
    })
    assert r.status_code == 201, r.text
    pet_id = r.json()["id"]

    r2 = client.post("/api/adoption", headers=auth_headers, json={
        "pet_id": pet_id, "city": "Beograd",
    })
    assert r2.status_code == 201
    listing_id = r2.json()["id"]

    r3 = client.get("/api/adoption")
    assert r3.status_code == 200
    ids = [l["id"] for l in r3.json()]
    assert listing_id in ids

    r4 = client.get(f"/api/adoption?species=cat")
    assert r4.status_code == 200
    assert listing_id not in [l["id"] for l in r4.json()]


def test_city_filter_ignores_case_and_spaces(client, auth_headers):
    pet = client.post("/api/pets", headers=auth_headers, json={
        "species": "cat", "name": "Mia", "description": "Mirna mačka.",
    }).json()
    listing = client.post("/api/adoption", headers=auth_headers, json={
        "pet_id": pet["id"], "city": "Novi Sad",
    }).json()

    for query in ("novi sad", "NOVI SAD", "  Novi Sad "):
        ids = [l["id"] for l in client.get("/api/adoption", params={"city": query}).json()]
        assert listing["id"] in ids, query
    assert client.get("/api/adoption", params={"city": "Beograd"}).json() == []


def test_city_filter_keeps_exact_match_for_serbian_letters(client, auth_headers):
    # SQLite lowers only ASCII; exact input must still match (PostgreSQL also ignores case here).
    pet = client.post("/api/pets", headers=auth_headers, json={
        "species": "dog", "name": "Žuća", "description": "Vesela kuca.",
    }).json()
    listing = client.post("/api/adoption", headers=auth_headers, json={
        "pet_id": pet["id"], "city": "Čačak",
    }).json()
    ids = [l["id"] for l in client.get("/api/adoption", params={"city": "Čačak"}).json()]
    assert listing["id"] in ids


def test_blank_city_filter_is_ignored(client, auth_headers):
    pet = client.post("/api/pets", headers=auth_headers, json={
        "species": "dog", "name": "Reks", "description": "Dobar pas.",
    }).json()
    listing = client.post("/api/adoption", headers=auth_headers, json={
        "pet_id": pet["id"], "city": "Beograd",
    }).json()
    ids = [l["id"] for l in client.get("/api/adoption", params={"city": "   "}).json()]
    assert listing["id"] in ids
