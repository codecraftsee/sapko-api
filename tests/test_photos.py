import io
from pathlib import Path

import pytest
from PIL import ExifTags, Image


def _register(client, email: str) -> dict:
    client.post("/api/auth/register", json={
        "email": email, "password": "Test12345!", "full_name": "Test", "city": "Beograd",
    })
    resp = client.post(
        "/api/auth/login",
        data={"username": email, "password": "Test12345!"},
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _jpeg(size=(400, 300), color=(200, 100, 50), with_gps: bool = False, orientation: int = 1) -> bytes:
    img = Image.new("RGB", size, color)
    exif = Image.Exif()
    exif[ExifTags.Base.Orientation] = orientation
    if with_gps:
        exif[ExifTags.IFD.GPSInfo] = {1: "N", 2: (44.0, 48.0, 45.0), 3: "E", 4: (20.0, 27.0, 40.0)}
    buf = io.BytesIO()
    img.save(buf, "JPEG", exif=exif)
    return buf.getvalue()


def _upload(client, headers, url: str, data: bytes, content_type: str = "image/jpeg"):
    return client.post(url, headers=headers, files={"file": ("photo.jpg", data, content_type)})


def _stored(upload_dir: Path, url: str) -> Path:
    assert url.startswith("/uploads/")
    return upload_dir / url.removeprefix("/uploads/")


@pytest.fixture
def owner(client):
    return _register(client, "owner@test.rs")


@pytest.fixture
def pet_id(client, owner):
    return client.post("/api/pets", headers=owner, json={"species": "dog", "name": "Reks"}).json()["id"]


@pytest.fixture
def request_id(client, owner):
    return client.post("/api/urgent", headers=owner, json={
        "type": "lost_pet", "species": "dog", "title": "Izgubljen", "description": "Opis", "city": "Beograd",
    }).json()["id"]


# ---------- processing ----------

def test_upload_is_reencoded_as_clean_bounded_webp(client, owner, pet_id, upload_dir):
    original = _jpeg(size=(3000, 2000), with_gps=True, orientation=6)  # rotated 90° on display
    assert Image.open(io.BytesIO(original)).getexif().get_ifd(ExifTags.IFD.GPSInfo)

    r = _upload(client, owner, f"/api/pets/{pet_id}/photos", original)
    assert r.status_code == 201, r.text
    url = r.json()["url"]
    assert url.endswith(".webp")

    path = _stored(upload_dir, url)
    assert path.is_file()
    img = Image.open(path)
    assert img.format == "WEBP"
    assert img.size == (1067, 1600)  # EXIF orientation applied, longest side capped
    assert "exif" not in img.info and "xmp" not in img.info and "icc_profile" not in img.info
    assert len(img.getexif()) == 0
    assert b"Exif" not in path.read_bytes()


def test_small_upload_is_not_upscaled(client, owner, request_id, upload_dir):
    r = _upload(client, owner, f"/api/urgent/{request_id}/photos", _jpeg(size=(400, 300)))
    assert r.status_code == 201, r.text
    img = Image.open(_stored(upload_dir, r.json()["url"]))
    assert img.format == "WEBP"
    assert img.size == (400, 300)


def test_transparent_png_becomes_rgb_webp(client, owner, pet_id, upload_dir):
    buf = io.BytesIO()
    Image.new("RGBA", (50, 40), (0, 0, 0, 0)).save(buf, "PNG")
    r = _upload(client, owner, f"/api/pets/{pet_id}/photos", buf.getvalue(), "image/png")
    assert r.status_code == 201, r.text
    img = Image.open(_stored(upload_dir, r.json()["url"]))
    assert img.mode == "RGB"
    assert img.getpixel((0, 0)) == (255, 255, 255)


@pytest.mark.parametrize("data", [b"definitely not an image", b"GIF89a" + b"\x00" * 64])
def test_non_image_with_image_content_type_is_rejected(client, owner, pet_id, upload_dir, data):
    r = _upload(client, owner, f"/api/pets/{pet_id}/photos", data, "image/jpeg")
    assert r.status_code == 400
    assert r.json()["detail"] == "Samo JPEG, PNG ili WebP slike su dozvoljene"
    assert client.get(f"/api/pets/{pet_id}").json()["photos"] == []
    assert not any(upload_dir.rglob("*.*"))


def test_wrong_content_type_is_rejected(client, owner, pet_id, upload_dir):
    r = _upload(client, owner, f"/api/pets/{pet_id}/photos", _jpeg(), "image/gif")
    assert r.status_code == 400


# ---------- 6-photo cap ----------

@pytest.mark.parametrize("kind", ["pets", "urgent"])
def test_at_most_six_photos(client, owner, pet_id, request_id, upload_dir, kind):
    url = f"/api/pets/{pet_id}/photos" if kind == "pets" else f"/api/urgent/{request_id}/photos"
    for _ in range(6):
        assert _upload(client, owner, url, _jpeg()).status_code == 201
    r = _upload(client, owner, url, _jpeg())
    assert r.status_code == 400
    assert r.json()["detail"] == "Najviše 6 fotografija"
    assert len(list(upload_dir.rglob("*.webp"))) == 6


# ---------- delete + renumber, cover ----------

def _upload_three(client, headers, url: str) -> list[str]:
    return [_upload(client, headers, url, _jpeg()).json()["id"] for _ in range(3)]


def test_urgent_photo_delete_renumbers(client, owner, request_id, upload_dir):
    a, b, c = _upload_three(client, owner, f"/api/urgent/{request_id}/photos")

    stranger = _register(client, "stranger@test.rs")
    assert client.delete(f"/api/urgent/{request_id}/photos/{a}", headers=stranger).status_code == 403
    assert client.delete(f"/api/urgent/{request_id}/photos/{a}").status_code == 401
    assert client.delete(f"/api/urgent/{request_id}/photos/missing", headers=owner).status_code == 404

    assert client.delete(f"/api/urgent/{request_id}/photos/{a}", headers=owner).status_code == 204
    photos = client.get(f"/api/urgent/{request_id}").json()["photos"]
    assert [(p["id"], p["sort_order"]) for p in photos] == [(b, 0), (c, 1)]


def test_pet_photo_delete_renumbers(client, owner, pet_id, upload_dir):
    a, b, c = _upload_three(client, owner, f"/api/pets/{pet_id}/photos")
    assert client.delete(f"/api/pets/{pet_id}/photos/{b}", headers=owner).status_code == 204
    photos = client.get(f"/api/pets/{pet_id}").json()["photos"]
    assert [(p["id"], p["sort_order"]) for p in photos] == [(a, 0), (c, 1)]


@pytest.mark.parametrize("kind", ["pets", "urgent"])
def test_cover_moves_photo_first(client, owner, pet_id, request_id, upload_dir, kind):
    base = f"/api/pets/{pet_id}" if kind == "pets" else f"/api/urgent/{request_id}"
    a, b, c = _upload_three(client, owner, f"{base}/photos")

    r = client.post(f"{base}/photos/{c}/cover", headers=owner)
    assert r.status_code == 200, r.text
    assert [(p["id"], p["sort_order"]) for p in r.json()] == [(c, 0), (a, 1), (b, 2)]
    assert set(r.json()[0]) == {"id", "url", "sort_order"}

    photos = client.get(base).json()["photos"]
    assert [p["id"] for p in photos] == [c, a, b]

    stranger = _register(client, "stranger@test.rs")
    assert client.post(f"{base}/photos/{a}/cover", headers=stranger).status_code == 403
    assert client.post(f"{base}/photos/missing/cover", headers=owner).status_code == 404
