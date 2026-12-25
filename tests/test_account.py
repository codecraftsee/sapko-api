"""Registration needs the privacy policy accepted; deleting an account removes all its data."""
import io

from PIL import Image
from sqlalchemy.orm import Session

from app.database import engine
from app.models import (
    AdoptionListing, DonorRegistration, MatchSuggestion, Message, Pet, PetPhoto, UrgentRequest, UrgentRequestPhoto,
    User,
)
from app.models.user import UserRole

PASSWORD = "Test12345!"


def _register(client, email: str) -> dict:
    r = client.post("/api/auth/register", json={
        "accept_privacy": True, "email": email, "password": PASSWORD, "city": "Beograd",
    })
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _photo(client, headers, url: str) -> str:
    buf = io.BytesIO()
    Image.new("RGB", (200, 150), (90, 120, 200)).save(buf, "JPEG")
    r = client.post(url, headers=headers, files={"file": ("p.jpg", buf.getvalue(), "image/jpeg")})
    assert r.status_code == 201, r.text
    return r.json()["url"]


def _report(client, headers, type_: str, lat: float, lng: float) -> str:
    r = client.post("/api/urgent", headers=headers, json={
        "type": type_, "species": "dog", "title": type_, "description": "Opis", "city": "Beograd",
        "lat": lat, "lng": lng,
    })
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _count(model) -> int:
    with Session(engine) as db:
        return db.query(model).count()


def test_registration_requires_the_privacy_policy(client):
    base = {"email": "dana@test.rs", "password": PASSWORD}
    assert client.post("/api/auth/register", json=base).status_code == 422
    r = client.post("/api/auth/register", json={**base, "accept_privacy": False})
    assert r.status_code == 422
    assert "politiku privatnosti" in r.text
    assert client.post("/api/auth/register", json={**base, "accept_privacy": True}).status_code == 201


def test_wrong_password_deletes_nothing(client):
    alice = _register(client, "alice@test.rs")
    r = client.request("DELETE", "/api/users/me", headers=alice, json={"password": "wrong-password"})
    assert r.status_code == 400
    assert client.get("/api/users/me", headers=alice).status_code == 200


def test_delete_account_removes_everything_of_the_user_only(client, upload_dir):
    alice = _register(client, "alice@test.rs")
    bob = _register(client, "bob@test.rs")

    pet = client.post("/api/pets", headers=alice, json={"species": "dog", "name": "Reks"}).json()["id"]
    pet_photo = _photo(client, alice, f"/api/pets/{pet}/photos")
    assert client.post("/api/adoption", headers=alice, json={"pet_id": pet, "city": "Beograd"}).status_code == 201
    assert client.post("/api/donors", headers=alice, json={
        "pet_id": pet, "blood_group": "unknown", "consent": True,
    }).status_code == 201
    lost = _report(client, alice, "lost_pet", 44.8125, 20.4612)
    request_photo = _photo(client, alice, f"/api/urgent/{lost}/photos")

    # Bob's report nearby gets matched with Alice's: the suggestion must go, Bob's report must stay.
    found = _report(client, bob, "injured_stray", 44.8150, 20.4650)
    assert len(client.get(f"/api/urgent/{lost}/potential-matches").json()) == 1
    bob_pet = client.post("/api/pets", headers=bob, json={"species": "cat", "name": "Tisa"}).json()["id"]

    for url in (pet_photo, request_photo):
        assert (upload_dir / url.removeprefix("/uploads/")).exists()

    r = client.request("DELETE", "/api/users/me", headers=alice, json={"password": PASSWORD})
    assert r.status_code == 204, r.text

    login = client.post("/api/auth/login", data={"username": "alice@test.rs", "password": PASSWORD})
    assert login.status_code == 401
    assert client.get("/api/users/me", headers=alice).status_code == 401

    for model in (AdoptionListing, DonorRegistration, MatchSuggestion, PetPhoto, UrgentRequestPhoto):
        assert _count(model) == 0, model.__name__
    with Session(engine) as db:
        assert [u.email for u in db.query(User)] == ["bob@test.rs"]
        assert [p.id for p in db.query(Pet)] == [bob_pet]
        assert [r.id for r in db.query(UrgentRequest)] == [found]
    for url in (pet_photo, request_photo):
        assert not (upload_dir / url.removeprefix("/uploads/")).exists()


def test_delete_account_removes_messages_and_unlinks_others(client):
    alice = _register(client, "alice@test.rs")
    bob = _register(client, "bob@test.rs")
    carol = _register(client, "carol@test.rs")
    ids = {name: client.get("/api/users/me", headers=h).json()["id"] for name, h in
           (("alice", alice), ("bob", bob), ("carol", carol))}
    pet = client.post("/api/pets", headers=alice, json={"species": "dog", "name": "Reks"}).json()["id"]
    listing = client.post("/api/adoption", headers=alice, json={"pet_id": pet, "city": "Beograd"}).json()["id"]

    def send(headers, to: str, **extra) -> None:
        r = client.post("/api/messages", headers=headers, json={"to_user_id": ids[to], "body": "Zdravo", **extra})
        assert r.status_code == 201, r.text

    send(alice, "bob")
    send(bob, "alice")
    send(bob, "carol", related_listing_id=listing)  # about Alice's listing, between two other people

    assert client.request("DELETE", "/api/users/me", headers=alice, json={"password": PASSWORD}).status_code == 204

    with Session(engine) as db:
        left = db.query(Message).all()
        assert [(m.from_user_id, m.to_user_id, m.related_listing_id) for m in left] == [(ids["bob"], ids["carol"], None)]


def test_admin_account_cannot_be_deleted(client):
    headers = _register(client, "admin@test.rs")
    with Session(engine) as db:
        db.query(User).filter(User.email == "admin@test.rs").update({User.role: UserRole.ADMIN})
        db.commit()
    r = client.request("DELETE", "/api/users/me", headers=headers, json={"password": PASSWORD})
    assert r.status_code == 403
    assert client.get("/api/users/me", headers=headers).status_code == 200
