import logging
import traceback
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session

from app.routers import auth, users, pets, adoption, donors, urgent, messages, admin
from app.database import engine, Base
from app.config import Settings, get_settings
from app.models import User
from app.models.user import UserRole
from app.services.auth import get_password_hash

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(
    title="Šapko API",
    description="Backend API for Šapko — pet adoption and urgent aid platform",
    version="0.1.0",
)


@app.middleware("http")
async def log_exceptions(request: Request, call_next):
    try:
        return await call_next(request)
    except Exception as exc:
        logger.error(f"{request.method} {request.url.path} failed: {exc}")
        logger.error(traceback.format_exc())
        return JSONResponse(status_code=500, content={"detail": str(exc)})


settings = get_settings()
origins = [o.strip() for o in settings.allowed_origins.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Serve uploads locally only when Supabase Storage is not configured.
if not (settings.supabase_url and settings.supabase_key):
    Path(settings.upload_dir).mkdir(parents=True, exist_ok=True)
    app.mount("/uploads", StaticFiles(directory=settings.upload_dir), name="uploads")

app.include_router(auth.router)
app.include_router(users.router)
app.include_router(pets.router)
app.include_router(adoption.router)
app.include_router(donors.router)
app.include_router(urgent.router)
app.include_router(messages.router)
app.include_router(admin.router)


DEFAULT_SECRET_KEY = "change-me-in-production"
MIN_ADMIN_PASSWORD_LENGTH = 12


def check_secret_key(settings: Settings) -> None:
    """Refuse to start on a real database with the published default key: anyone could sign tokens."""
    if settings.database_url.startswith("sqlite"):
        return
    if not settings.secret_key or settings.secret_key == DEFAULT_SECRET_KEY:
        raise RuntimeError("SECRET_KEY is empty or the default: set it in .env (openssl rand -hex 32)")


def seed_admin(db: Session, settings: Settings) -> None:
    """Create the admin from ADMIN_EMAIL / ADMIN_PASSWORD if that user doesn't exist yet."""
    email = settings.admin_email.strip()
    if not email or not settings.admin_password:
        return
    if len(settings.admin_password) < MIN_ADMIN_PASSWORD_LENGTH:
        logger.warning("ADMIN_PASSWORD is shorter than %d characters: admin not created", MIN_ADMIN_PASSWORD_LENGTH)
        return
    if db.query(User).filter(User.email == email).first():
        return
    db.add(User(
        email=email,
        password_hash=get_password_hash(settings.admin_password),
        role=UserRole.ADMIN,
        full_name="Admin",
        is_verified=True,
    ))
    db.commit()
    logger.info("Created admin user %s", email)


@app.on_event("startup")
def on_startup():
    check_secret_key(settings)
    Base.metadata.create_all(bind=engine)
    with Session(engine) as db:
        seed_admin(db, settings)


@app.get("/")
def root():
    return {"message": "Šapko API", "docs": "/docs"}


@app.get("/health")
def health_check():
    return {"status": "healthy"}
