import secrets
import logging
import httpx
from datetime import datetime, timedelta
from app.config import get_settings

settings = get_settings()
logger = logging.getLogger(__name__)

VERIFICATION_TOKEN_EXPIRE_HOURS = 24
RESEND_API_URL = "https://api.resend.com/emails"
# Resend's SDK sets no timeout, so a stuck connection could hang a worker thread for good.
SEND_TIMEOUT = httpx.Timeout(10.0, connect=5.0)
LOCAL_FRONTENDS = ("http://localhost", "http://127.0.0.1")


def send_email(to: str, subject: str, body: str) -> None:
    """Send a plain-text email through Resend. Raises on any failure: callers decide."""
    if not settings.resend_api_key:
        # Local development needs the body (it holds the verification link) to test the
        # flow. Anywhere else a missing key is a misconfiguration: keep links out of the logs.
        if settings.frontend_url.startswith(LOCAL_FRONTENDS):
            logger.info("[email stub] To: %s | Subject: %s\n%s", to, subject, body)
        else:
            logger.warning("RESEND_API_KEY is not set, email not sent: To: %s | Subject: %s", to, subject)
        return

    response = httpx.post(
        RESEND_API_URL,
        headers={"Authorization": f"Bearer {settings.resend_api_key}"},
        json={"from": settings.email_from, "to": [to], "subject": subject, "text": body},
        timeout=SEND_TIMEOUT,
    )
    response.raise_for_status()


def generate_verification_token() -> tuple[str, datetime]:
    token = secrets.token_urlsafe(64)
    expires_at = datetime.utcnow() + timedelta(hours=VERIFICATION_TOKEN_EXPIRE_HOURS)
    return token, expires_at


def verification_sent_at(expires_at: datetime) -> datetime:
    """When the current token was issued (only its expiry is stored).

    Derived from the expiry so no new column (and no manual migration) is needed. If
    VERIFICATION_TOKEN_EXPIRE_HOURS changes, tokens issued before that are off by the
    difference for at most a day.
    """
    return expires_at - timedelta(hours=VERIFICATION_TOKEN_EXPIRE_HOURS)


def send_verification_email(to: str, token: str) -> None:
    link = f"{settings.frontend_url}/potvrda-emaila?token={token}"
    subject = "Potvrdite vašu email adresu — Šapko"
    body = (
        f"Zdravo,\n\n"
        f"Hvala što ste se registrovali na Šapko platformi.\n\n"
        f"Molimo vas da potvrdite vašu email adresu klikom na link ispod:\n\n"
        f"{link}\n\n"
        f"Link važi 24 sata.\n\n"
        f"Ako se niste registrovali na Šapko, ignorišite ovu poruku.\n\n"
        f"— Tim Šapko"
    )
    send_email(to=to, subject=subject, body=body)


def send_verification_email_safely(to: str, token: str, user_id: str) -> None:
    """For background tasks: the response is already sent, so log a failure instead of raising."""
    try:
        send_verification_email(to=to, token=token)
    except Exception:
        logger.exception("Could not send the verification email to user %s", user_id)
