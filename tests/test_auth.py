import pytest


def test_register_and_login(client):
    r = client.post("/api/auth/register", json={
        "accept_privacy": True,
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


def _capture_email(monkeypatch, fail: bool = False) -> list[str]:
    from app.services import email
    bodies: list[str] = []

    def fake_send(to: str, subject: str, body: str) -> None:
        if fail:
            raise RuntimeError("daily quota exceeded")
        bodies.append(body)

    monkeypatch.setattr(email, "send_email", fake_send)
    return bodies


def _register_capturing_email(client, monkeypatch, fail: bool = False) -> tuple[dict, list[str]]:
    bodies = _capture_email(monkeypatch, fail)
    r = client.post("/api/auth/register", json={"accept_privacy": True, "email": "dana@test.rs", "password": "Test12345!"})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}, bodies


def _token_from(body: str) -> str:
    import re
    from app.services import email

    prefix = f"{email.settings.frontend_url}/potvrda-emaila?token="
    match = re.search(re.escape(prefix) + r"(\S+)", body)
    assert match, body
    return match.group(1)


def _age_verification_token(minutes: int) -> None:
    """Pretend the current verification link was sent `minutes` ago."""
    from datetime import timedelta
    from app.database import SessionLocal
    from app.models.user import User

    with SessionLocal() as db:
        user = db.query(User).filter(User.email == "dana@test.rs").one()
        user.email_verification_expires_at -= timedelta(minutes=minutes)
        db.commit()


def test_registration_survives_a_failed_email(client, monkeypatch):
    headers, _ = _register_capturing_email(client, monkeypatch, fail=True)
    me = client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["is_verified"] is False
    r = client.post("/api/auth/login", data={"username": "dana@test.rs", "password": "Test12345!"})
    assert r.status_code == 200


def test_verification_link_verifies_the_email(client, monkeypatch):
    headers, bodies = _register_capturing_email(client, monkeypatch)
    token = _token_from(bodies[0])

    assert client.get("/api/auth/verify-email", params={"token": "wrong"}).status_code == 400
    r = client.get("/api/auth/verify-email", params={"token": token})
    assert r.status_code == 200, r.text
    assert r.json()["message"] == "Email adresa uspešno potvrđena"
    assert client.get("/api/auth/me", headers=headers).json()["is_verified"] is True

    # Opening the link again (another device, a mail scanner) is not an error.
    again = client.get("/api/auth/verify-email", params={"token": token})
    assert again.status_code == 200
    assert again.json()["message"] == "Email adresa je već potvrđena"


def test_expired_link_is_rejected(client, monkeypatch):
    _, bodies = _register_capturing_email(client, monkeypatch)
    _age_verification_token(minutes=25 * 60)
    r = client.get("/api/auth/verify-email", params={"token": _token_from(bodies[0])})
    assert r.status_code == 400
    assert r.json()["detail"] == "Token je istekao"


def test_resend_verification(client, monkeypatch):
    headers, bodies = _register_capturing_email(client, monkeypatch, fail=True)  # first email lost
    assert client.post("/api/auth/resend-verification").status_code == 401

    # Right after registering: wait a minute first (each email costs from the daily quota).
    r = client.post("/api/auth/resend-verification", headers=headers)
    assert r.status_code == 429

    bodies = _capture_email(monkeypatch)
    _age_verification_token(minutes=2)
    r = client.post("/api/auth/resend-verification", headers=headers)
    assert r.status_code == 200, r.text
    assert len(bodies) == 1
    assert client.post("/api/auth/resend-verification", headers=headers).status_code == 429

    assert client.get("/api/auth/verify-email", params={"token": _token_from(bodies[0])}).status_code == 200
    assert client.get("/api/auth/me", headers=headers).json()["is_verified"] is True
    _age_verification_token(minutes=2)
    r = client.post("/api/auth/resend-verification", headers=headers)
    assert r.status_code == 400
    assert r.json()["detail"] == "Email adresa je već potvrđena"


def test_resend_replaces_the_old_link(client, monkeypatch):
    headers, first = _register_capturing_email(client, monkeypatch)
    _age_verification_token(minutes=2)
    second = _capture_email(monkeypatch)
    assert client.post("/api/auth/resend-verification", headers=headers).status_code == 200
    assert client.get("/api/auth/verify-email", params={"token": _token_from(first[0])}).status_code == 400
    assert client.get("/api/auth/verify-email", params={"token": _token_from(second[0])}).status_code == 200


def test_failed_resend_reports_it_and_keeps_the_old_link(client, monkeypatch):
    headers, first = _register_capturing_email(client, monkeypatch)
    _age_verification_token(minutes=2)

    _capture_email(monkeypatch, fail=True)
    r = client.post("/api/auth/resend-verification", headers=headers)
    assert r.status_code == 503
    assert r.json()["detail"] == "Slanje emaila trenutno nije moguće. Pokušajte ponovo kasnije."

    # The cooldown is not used up by the failure, and the earlier link still works.
    retry = _capture_email(monkeypatch)
    assert client.post("/api/auth/resend-verification", headers=headers).status_code == 200
    assert len(retry) == 1
    assert client.get("/api/auth/verify-email", params={"token": _token_from(first[0])}).status_code == 400
    assert client.get("/api/auth/verify-email", params={"token": _token_from(retry[0])}).status_code == 200


def test_parallel_resends_send_one_email(client, monkeypatch):
    """A second request that changes the row between our check and our update wins alone."""
    from app.routers import auth

    headers, _ = _register_capturing_email(client, monkeypatch)
    _age_verification_token(minutes=2)
    bodies = _capture_email(monkeypatch)
    real_generate = auth.generate_verification_token

    def generate_while_another_request_lands():
        _age_verification_token(minutes=-1)  # the other request has just stored its own link
        return real_generate()

    monkeypatch.setattr(auth, "generate_verification_token", generate_while_another_request_lands)
    assert client.post("/api/auth/resend-verification", headers=headers).status_code == 429
    assert bodies == []


def test_parallel_registration_with_same_email_is_a_conflict(client, monkeypatch):
    from app.database import SessionLocal
    from app.models.user import User
    from app.routers import auth

    _capture_email(monkeypatch)
    real_generate = auth.generate_verification_token

    def generate_while_a_twin_registers():
        with SessionLocal() as db:  # the double-submitted twin request commits first
            db.add(User(email="dana@test.rs", password_hash="x"))
            db.commit()
        return real_generate()

    monkeypatch.setattr(auth, "generate_verification_token", generate_while_a_twin_registers)
    r = client.post("/api/auth/register", json={"accept_privacy": True, "email": "dana@test.rs", "password": "Test12345!"})
    assert r.status_code == 409
    assert r.json()["detail"] == "Email već postoji"


@pytest.mark.parametrize("frontend_url,link_logged", [
    ("http://localhost:4200", True), ("https://sapko.rs", False),
])
def test_email_stub_logs_the_link_only_locally(monkeypatch, caplog, frontend_url, link_logged):
    import logging
    from app.services import email

    monkeypatch.setattr(email.settings, "frontend_url", frontend_url)
    with caplog.at_level(logging.DEBUG, logger="app.services.email"):
        email.send_verification_email("x@test.rs", "secret-token")
    assert ("secret-token" in caplog.text) is link_logged
    assert "x@test.rs" in caplog.text


def test_send_email_uses_a_timeout_and_raises_on_errors(monkeypatch):
    import httpx

    from app.services import email

    calls = []

    def fake_post(url, **kwargs):
        calls.append((url, kwargs))
        return httpx.Response(429, request=httpx.Request("POST", url))

    monkeypatch.setattr(email.settings, "resend_api_key", "re_test")
    monkeypatch.setattr(email.httpx, "post", fake_post)
    with pytest.raises(httpx.HTTPStatusError):
        email.send_email("x@test.rs", "Subject", "Body")

    url, kwargs = calls[0]
    assert url == "https://api.resend.com/emails"
    assert kwargs["timeout"] is email.SEND_TIMEOUT
    assert kwargs["headers"]["Authorization"] == "Bearer re_test"
    assert kwargs["json"]["to"] == ["x@test.rs"]


def test_me(client, auth_headers):
    r = client.get("/api/auth/me", headers=auth_headers)
    assert r.status_code == 200
    assert r.json()["email"] == "alice@test.rs"


def test_login_wrong_password(client):
    client.post("/api/auth/register", json={
        "accept_privacy": True,
        "email": "c@test.rs", "password": "Test12345!",
    })
    r = client.post("/api/auth/login", data={"username": "c@test.rs", "password": "wrong"})
    assert r.status_code == 401
