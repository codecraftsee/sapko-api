import logging
from datetime import datetime, timedelta
from typing import Annotated
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.database import get_db
from app.models.user import User, UserRole
from app.schemas.auth import RegisterRequest, TokenResponse, RefreshRequest, ChangePasswordRequest
from app.schemas.user import UserResponse
from app.services.auth import (
    verify_password, get_password_hash,
    create_access_token, create_refresh_token, decode_token,
)
from app.services.email import (
    generate_verification_token, send_verification_email, send_verification_email_safely,
    verification_sent_at,
)
from app.dependencies import get_current_user

router = APIRouter(prefix="/api/auth", tags=["auth"])
logger = logging.getLogger(__name__)
RESEND_COOLDOWN = timedelta(minutes=1)  # each resend costs from the shared daily email quota
def _email_taken() -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email već postoji")


def _too_soon() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail="Link je upravo poslat. Sačekajte minut pa pokušajte ponovo.",
    )


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
def register(
    request: RegisterRequest,
    background_tasks: BackgroundTasks,
    db: Annotated[Session, Depends(get_db)],
):
    if db.query(User).filter(User.email == request.email).first():
        raise _email_taken()

    token, expires_at = generate_verification_token()
    user = User(
        email=request.email,
        password_hash=get_password_hash(request.password),
        full_name=request.full_name,
        phone=request.phone,
        city=request.city,
        role=UserRole.USER,
        email_verification_token=token,
        email_verification_expires_at=expires_at,
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError:  # the same email registered in parallel (a double submit)
        db.rollback()
        raise _email_taken()
    db.refresh(user)

    # Sent after the response: a slow or failing email provider (quota, outage) must not
    # turn the registration into an error, or a retry would only get "Email već postoji".
    # A user whose email never arrived can ask for a new one (/resend-verification).
    background_tasks.add_task(send_verification_email_safely, user.email, token, user.id)

    access_token = create_access_token(data={"sub": str(user.id), "role": user.role.value})
    refresh_token = create_refresh_token(data={"sub": str(user.id)})
    return TokenResponse(access_token=access_token, refresh_token=refresh_token)


@router.get("/verify-email")
def verify_email(token: str = Query(...), db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email_verification_token == token).first()
    if not user:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Nevažeći verifikacioni token")
    if user.is_verified:
        return {"message": "Email adresa je već potvrđena"}
    if user.email_verification_expires_at is None or datetime.utcnow() > user.email_verification_expires_at:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Token je istekao")
    # The token is kept, so opening the link again says "already confirmed" instead of
    # "invalid token". It is replaced if a new link is requested.
    user.is_verified = True
    db.commit()
    return {"message": "Email adresa uspešno potvrđena"}


@router.post("/resend-verification")
def resend_verification(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    if current_user.is_verified:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Email adresa je već potvrđena")
    old_token = current_user.email_verification_token
    old_expiry = current_user.email_verification_expires_at
    if old_expiry is not None and datetime.utcnow() - verification_sent_at(old_expiry) < RESEND_COOLDOWN:
        raise _too_soon()

    # Claim the send with a conditional update: of several parallel requests (a double
    # click) only one changes the row, so only one email goes out and its link stays valid.
    token, expires_at = generate_verification_token()
    unchanged = (
        User.email_verification_expires_at.is_(None) if old_expiry is None
        else User.email_verification_expires_at == old_expiry
    )
    claimed = (
        db.query(User)
        .filter(User.id == current_user.id, unchanged)
        .update(
            {User.email_verification_token: token, User.email_verification_expires_at: expires_at},
            synchronize_session=False,
        )
    )
    db.commit()
    if claimed != 1:
        raise _too_soon()

    # Sent in the request (bounded by the email timeout) so the user learns if it failed.
    try:
        send_verification_email(to=current_user.email, token=token)
    except Exception:
        logger.exception("Could not resend the verification email to user %s", current_user.id)
        # Put the previous link back (it still works if it had not expired) and free the cooldown.
        db.query(User).filter(User.id == current_user.id, User.email_verification_token == token).update(
            {User.email_verification_token: old_token, User.email_verification_expires_at: old_expiry},
            synchronize_session=False,
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Slanje emaila trenutno nije moguće. Pokušajte ponovo kasnije.",
        )
    return {"message": "Poslali smo novi link za potvrdu na vašu email adresu"}


@router.post("/login", response_model=TokenResponse)
def login(
    form_data: Annotated[OAuth2PasswordRequestForm, Depends()],
    db: Annotated[Session, Depends(get_db)],
):
    user = db.query(User).filter(User.email == form_data.username).first()
    if not user or not verify_password(form_data.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Pogrešan email ili lozinka",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Nalog je deaktiviran")

    access_token = create_access_token(data={"sub": str(user.id), "role": user.role.value})
    refresh_token = create_refresh_token(data={"sub": str(user.id)})
    return TokenResponse(access_token=access_token, refresh_token=refresh_token)


@router.post("/refresh", response_model=TokenResponse)
def refresh_token(request: RefreshRequest, db: Annotated[Session, Depends(get_db)]):
    payload = decode_token(request.refresh_token)
    if payload is None or payload.get("type") != "refresh":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Sesija je istekla, prijavite se ponovo")

    user_id = payload.get("sub")
    user = db.query(User).filter(User.id == user_id).first()
    if not user or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Korisnik nije pronađen ili je nalog deaktiviran")

    access_token = create_access_token(data={"sub": str(user.id), "role": user.role.value})
    new_refresh = create_refresh_token(data={"sub": str(user.id)})
    return TokenResponse(access_token=access_token, refresh_token=new_refresh)


@router.put("/change-password")
def change_password(
    request: ChangePasswordRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    if request.new_password != request.confirm_password:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Lozinke se ne poklapaju")
    if not verify_password(request.current_password, current_user.password_hash):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Trenutna lozinka nije tačna")
    current_user.password_hash = get_password_hash(request.new_password)
    db.commit()
    return {"message": "Lozinka uspešno promenjena"}


@router.get("/me", response_model=UserResponse)
def get_me(current_user: Annotated[User, Depends(get_current_user)]):
    return current_user
