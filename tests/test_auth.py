def test_register_and_login(client):
    r = client.post("/api/auth/register", json={
        "email": "bob@test.rs",
        "password": "Test12345!",
        "full_name": "Bob",
    })
    assert r.status_code == 201
    assert "access_token" in r.json()

    r2 = client.post(
        "/api/auth/login",
        data={"username": "bob@test.rs", "password": "Test12345!"},
    )
    assert r2.status_code == 200


def test_tests_never_send_real_email():
    from app.services import email
    assert email.settings.resend_api_key == ""


def _register_capturing_email(client, monkeypatch, fail: bool = False) -> tuple[dict, list[str]]:
    from app.services import email
    bodies: list[str] = []

    def fake_send(to: str, subject: str, body: str) -> None:
        if fail:
            raise RuntimeError("daily quota exceeded")
        bodies.append(body)

    monkeypatch.setattr(email, "send_email", fake_send)
    r = client.post("/api/auth/register", json={"email": "dana@test.rs", "password": "Test12345!"})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}, bodies


def test_registration_survives_a_failed_email(client, monkeypatch):
    headers, _ = _register_capturing_email(client, monkeypatch, fail=True)
    me = client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["is_verified"] is False
    r = client.post("/api/auth/login", data={"username": "dana@test.rs", "password": "Test12345!"})
    assert r.status_code == 200


def test_verification_link_verifies_the_email(client, monkeypatch):
    import re
    from app.services import email

    headers, bodies = _register_capturing_email(client, monkeypatch)
    prefix = f"{email.settings.frontend_url}/potvrda-emaila?token="
    match = re.search(re.escape(prefix) + r"(\S+)", bodies[0])
    assert match, bodies[0]
    token = match.group(1)

    assert client.get("/api/auth/verify-email", params={"token": "wrong"}).status_code == 400
    r = client.get("/api/auth/verify-email", params={"token": token})
    assert r.status_code == 200, r.text
    assert client.get("/api/auth/me", headers=headers).json()["is_verified"] is True
    # The token is cleared once used, so the link stops working.
    assert client.get("/api/auth/verify-email", params={"token": token}).status_code == 400


def test_me(client, auth_headers):
    r = client.get("/api/auth/me", headers=auth_headers)
    assert r.status_code == 200
    assert r.json()["email"] == "alice@test.rs"


def test_login_wrong_password(client):
    client.post("/api/auth/register", json={
        "email": "c@test.rs", "password": "Test12345!",
    })
    r = client.post("/api/auth/login", data={"username": "c@test.rs", "password": "wrong"})
    assert r.status_code == 401
