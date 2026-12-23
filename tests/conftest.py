import atexit
import os
import shutil
import tempfile
import pytest

os.environ.setdefault("DATABASE_URL", "sqlite:///./test_sapko.db")
os.environ.setdefault("SECRET_KEY", "test-secret")
# Never let tests upload to the real bucket or into the repo (.env may configure both).
os.environ["SUPABASE_URL"] = ""
os.environ["SUPABASE_KEY"] = ""
# Never send real email: every registration in the tests would go out through Resend
# (to made-up @test.rs addresses that bounce) and use up the daily sending quota.
os.environ["RESEND_API_KEY"] = ""
_upload_root = tempfile.mkdtemp(prefix="sapko-test-uploads-")
os.environ["UPLOAD_DIR"] = _upload_root
atexit.register(shutil.rmtree, _upload_root, ignore_errors=True)

from fastapi.testclient import TestClient
from app.main import app
from app.database import Base, engine


@pytest.fixture(autouse=True)
def reset_db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)


@pytest.fixture
def upload_dir(tmp_path, monkeypatch):
    """Per-test upload directory; returns it so tests can inspect stored files."""
    from app.services import storage
    monkeypatch.setattr(storage.settings, "upload_dir", str(tmp_path))
    return tmp_path


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def auth_headers(client):
    client.post("/api/auth/register", json={
        "accept_privacy": True,
        "email": "alice@test.rs",
        "password": "Test12345!",
        "full_name": "Alice",
        "city": "Beograd",
    })
    resp = client.post(
        "/api/auth/login",
        data={"username": "alice@test.rs", "password": "Test12345!"},
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}
