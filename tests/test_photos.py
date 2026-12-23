import io
from pathlib import Path

import pytest
from PIL import ExifTags, Image


def _register(client, email: str) -> dict:
    client.post("/api/auth/register", json={
        "accept_privacy": True,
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


def _png(img: Image.Image, **save_args) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG", **save_args)
    return buf.getvalue()


def _stored_image(client, owner, pet_id, upload_dir, data: bytes, content_type: str = "image/png") -> Image.Image:
    r = _upload(client, owner, f"/api/pets/{pet_id}/photos", data, content_type)
    assert r.status_code == 201, r.text
    return Image.open(_stored(upload_dir, r.json()["url"]))


def _close(actual, expected, tolerance: int = 4) -> bool:
    return all(abs(a - e) <= tolerance for a, e in zip(actual, expected))


def test_16_bit_png_keeps_its_tones(client, owner, pet_id, upload_dir):
    data = _png(Image.new("I;16", (40, 30), 32768))  # mid grey, 16 bits per sample
    assert Image.open(io.BytesIO(data)).mode.startswith("I")
    img = _stored_image(client, owner, pet_id, upload_dir, data)
    assert img.mode == "RGB"
    assert _close(img.getpixel((0, 0)), (128, 128, 128))


@pytest.mark.parametrize("mode,color", [("RGB", (10, 20, 30)), ("L", 7)])
def test_transparency_key_is_flattened_onto_white(client, owner, pet_id, upload_dir, mode, color):
    # No alpha channel, but a tRNS key makes this colour transparent.
    data = _png(Image.new(mode, (40, 30), color), transparency=color)
    img = _stored_image(client, owner, pet_id, upload_dir, data)
    assert _close(img.getpixel((0, 0)), (255, 255, 255))


def _icc_rgb_profile(primaries, gamma: float = 2.2) -> bytes:
    """A minimal ICC v2 RGB matrix/TRC display profile (D50-adapted primaries)."""
    import struct

    def s15(v: float) -> bytes:
        return struct.pack(">i", round(v * 65536))

    def xyz(x: float, y: float, z: float) -> bytes:
        return b"XYZ " + b"\0" * 4 + s15(x) + s15(y) + s15(z)

    curve = b"curv" + b"\0" * 4 + struct.pack(">IH", 1, round(gamma * 256)) + b"\0" * 2
    name = b"Test RGB\0"
    desc = b"desc" + b"\0" * 4 + struct.pack(">I", len(name)) + name + b"\0" * 11 + b"\0" * 67
    tags = [
        (b"desc", desc), (b"wtpt", xyz(0.9642, 1.0, 0.8249)),
        (b"rXYZ", xyz(*primaries[0])), (b"gXYZ", xyz(*primaries[1])), (b"bXYZ", xyz(*primaries[2])),
        (b"rTRC", curve), (b"gTRC", curve), (b"bTRC", curve),
    ]
    offset = 128 + 4 + 12 * len(tags)
    table, body = b"", b""
    for sig, data in tags:
        data += b"\0" * (-len(data) % 4)
        table += sig + struct.pack(">II", offset + len(body), len(data))
        body += data
    size = offset + len(body)
    header = (
        struct.pack(">I", size) + b"\0" * 4 + bytes([2, 0x10, 0, 0]) + b"mntrRGB XYZ "
        + b"\0" * 12 + b"acsp" + b"\0" * 24 + b"\0" * 4
        + s15(0.9642) + s15(1.0) + s15(0.8249) + b"\0" * 48
    )
    assert len(header) == 128
    return header + struct.pack(">I", len(tags)) + table + body


DISPLAY_P3 = _icc_rgb_profile([(0.5151, 0.2412, -0.0011), (0.2920, 0.6922, 0.0419), (0.1571, 0.0666, 0.7841)])


def test_wide_gamut_colours_are_converted_to_srgb(client, owner, pet_id, upload_dir):
    from PIL import ImageCms

    color = (60, 190, 70)
    src = Image.new("RGB", (40, 30), color)
    p3 = ImageCms.ImageCmsProfile(io.BytesIO(DISPLAY_P3))
    expected = ImageCms.profileToProfile(src, p3, ImageCms.createProfile("sRGB")).getpixel((0, 0))
    assert not _close(expected, color, tolerance=15)  # the conversion visibly changes this colour

    buf = io.BytesIO()
    src.save(buf, "JPEG", quality=95, icc_profile=DISPLAY_P3)
    img = _stored_image(client, owner, pet_id, upload_dir, buf.getvalue(), "image/jpeg")
    assert "icc_profile" not in img.info
    assert _close(img.getpixel((20, 15)), expected, tolerance=5)


def test_unusable_icc_profile_is_ignored(client, owner, pet_id, upload_dir):
    buf = io.BytesIO()
    Image.new("RGB", (40, 30), (60, 190, 70)).save(buf, "JPEG", quality=95, icc_profile=b"not a profile")
    img = _stored_image(client, owner, pet_id, upload_dir, buf.getvalue(), "image/jpeg")
    assert _close(img.getpixel((20, 15)), (60, 190, 70), tolerance=5)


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


def _race(monkeypatch, kind: str, parent_id: str, extra: int):
    """Make `extra` other uploads land while this upload's image is being processed."""
    from app.database import SessionLocal
    from app.models.photo import PetPhoto, UrgentRequestPhoto
    from app.routers import pets, urgent

    router = pets if kind == "pets" else urgent
    real_save = router.save_upload

    async def save_while_others_land(file, subdir):
        url = await real_save(file, subdir)
        with SessionLocal() as db:
            for _ in range(extra):
                n = db.query(PetPhoto if kind == "pets" else UrgentRequestPhoto).count()
                if kind == "pets":
                    db.add(PetPhoto(pet_id=parent_id, url=f"/uploads/other-{n}.webp", sort_order=n))
                else:
                    db.add(UrgentRequestPhoto(request_id=parent_id, url=f"/uploads/other-{n}.webp", sort_order=n))
            db.commit()
        return url

    monkeypatch.setattr(router, "save_upload", save_while_others_land)


@pytest.mark.parametrize("kind", ["pets", "urgent"])
def test_cap_is_rechecked_after_processing(client, owner, pet_id, request_id, upload_dir, monkeypatch, kind):
    parent = pet_id if kind == "pets" else request_id
    url = f"/api/{kind}/{parent}/photos"
    for _ in range(4):
        assert _upload(client, owner, url, _jpeg()).status_code == 201

    _race(monkeypatch, kind, parent, extra=2)  # 4 + 2 others = 6 by the time this one is saved
    r = _upload(client, owner, url, _jpeg())
    assert r.status_code == 400
    assert r.json()["detail"] == "Najviše 6 fotografija"
    assert len(client.get(f"/api/{kind}/{parent}").json()["photos"]) == 6
    assert len(list(upload_dir.rglob("*.webp"))) == 4  # the rejected upload's file is removed


@pytest.mark.parametrize("kind", ["pets", "urgent"])
def test_sort_order_follows_the_last_photo(client, owner, pet_id, request_id, upload_dir, monkeypatch, kind):
    parent = pet_id if kind == "pets" else request_id
    url = f"/api/{kind}/{parent}/photos"
    assert _upload(client, owner, url, _jpeg()).status_code == 201

    _race(monkeypatch, kind, parent, extra=1)  # takes sort_order 1 while this one is processed
    r = _upload(client, owner, url, _jpeg())
    assert r.status_code == 201, r.text
    assert r.json()["sort_order"] == 2
    orders = [p["sort_order"] for p in client.get(f"/api/{kind}/{parent}").json()["photos"]]
    assert orders == [0, 1, 2]


# ---------- stored files are removed ----------

@pytest.mark.parametrize("kind", ["pets", "urgent"])
def test_deleting_a_photo_removes_its_file(client, owner, pet_id, request_id, upload_dir, kind):
    base = f"/api/{kind}/{pet_id if kind == 'pets' else request_id}"
    kept, gone = (_upload(client, owner, f"{base}/photos", _jpeg()).json() for _ in range(2))
    assert client.delete(f"{base}/photos/{gone['id']}", headers=owner).status_code == 204
    assert not _stored(upload_dir, gone["url"]).exists()
    assert _stored(upload_dir, kept["url"]).is_file()


@pytest.mark.parametrize("kind", ["pets", "urgent"])
def test_deleting_a_post_removes_its_files(client, owner, pet_id, request_id, upload_dir, kind):
    base = f"/api/{kind}/{pet_id if kind == 'pets' else request_id}"
    urls = [_upload(client, owner, f"{base}/photos", _jpeg()).json()["url"] for _ in range(2)]
    assert all(_stored(upload_dir, u).is_file() for u in urls)
    assert client.delete(base, headers=owner).status_code == 204
    assert not any(upload_dir.rglob("*.webp"))


def test_delete_stored_ignores_missing_and_foreign_paths(upload_dir):
    from app.services.storage import delete_stored

    outside = upload_dir.parent / "outside.txt"
    outside.write_text("keep")
    delete_stored(["/uploads/pets/missing.webp", "/uploads/../outside.txt", "https://example.com/x.webp"])
    assert outside.read_text() == "keep"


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
