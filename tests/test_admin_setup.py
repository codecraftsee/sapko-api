"""The admin account comes from .env, never from a password in the code; the secret key must be set."""
import pytest
from sqlalchemy.orm import Session

from app.config import Settings
from app.database import engine
from app.main import check_secret_key, seed_admin
from app.models import User
from app.models.user import UserRole
from app.scripts.set_password import set_password
from app.services.auth import verify_password


def settings(**over) -> Settings:
    base = {"database_url": "sqlite:///./x.db", "secret_key": "s", "admin_email": "", "admin_password": ""}
    return Settings(_env_file=None, **{**base, **over})


def users(db: Session) -> list[User]:
    return db.query(User).all()


def test_no_admin_without_env():
    with Session(engine) as db:
        seed_admin(db, settings())
        assert users(db) == []


def test_admin_created_from_env(client):
    with Session(engine) as db:
        seed_admin(db, settings(admin_email="boss@sapko.rs", admin_password="a-long-password-1"))
        [admin] = users(db)
        assert admin.role == UserRole.ADMIN
        assert admin.is_verified
    r = client.post("/api/auth/login", data={"username": "boss@sapko.rs", "password": "a-long-password-1"})
    assert r.status_code == 200, r.text


def test_short_admin_password_is_refused():
    with Session(engine) as db:
        seed_admin(db, settings(admin_email="boss@sapko.rs", admin_password="short"))
        assert users(db) == []


def test_existing_user_is_never_changed():
    with Session(engine) as db:
        seed_admin(db, settings(admin_email="boss@sapko.rs", admin_password="first-password-1"))
        seed_admin(db, settings(admin_email="boss@sapko.rs", admin_password="second-password-2"))
        [admin] = users(db)
        assert verify_password("first-password-1", admin.password_hash)


def test_set_password_script():
    with Session(engine) as db:
        seed_admin(db, settings(admin_email="boss@sapko.rs", admin_password="first-password-1"))
        set_password(db, "boss@sapko.rs", "brand-new-password-2")
        [admin] = users(db)
        assert verify_password("brand-new-password-2", admin.password_hash)
        with pytest.raises(ValueError):
            set_password(db, "boss@sapko.rs", "short")
        with pytest.raises(LookupError):
            set_password(db, "nobody@sapko.rs", "brand-new-password-2")


@pytest.mark.parametrize("key", ["", "change-me-in-production"])
def test_default_secret_key_refused_on_postgres(key):
    with pytest.raises(RuntimeError):
        check_secret_key(settings(database_url="postgresql://u:p@db/sapko", secret_key=key))


def test_secret_key_checks_pass():
    check_secret_key(settings(database_url="postgresql://u:p@db/sapko", secret_key="a" * 64))
    # Local SQLite development may keep the default.
    check_secret_key(settings(secret_key="change-me-in-production"))
