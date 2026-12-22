"""Set a user's password from the server, without the old one.

    python -m app.scripts.set_password admin@sapko.rs

Asks for the new password twice without showing it. In production, run it inside the API container:

    docker compose -f docker-compose.prod.yml exec api python -m app.scripts.set_password admin@sapko.rs
"""
import getpass
import sys

from sqlalchemy.orm import Session

from app.database import engine
from app.models import User
from app.services.auth import get_password_hash

MIN_LENGTH = 12


def set_password(db: Session, email: str, password: str) -> None:
    if len(password) < MIN_LENGTH:
        raise ValueError(f"Password must be at least {MIN_LENGTH} characters")
    user = db.query(User).filter(User.email == email).first()
    if user is None:
        raise LookupError(f"No user with email {email}")
    user.password_hash = get_password_hash(password)
    db.commit()


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    email = argv[1]
    password = getpass.getpass("New password: ")
    if getpass.getpass("Repeat it: ") != password:
        print("The passwords don't match; nothing changed.", file=sys.stderr)
        return 1
    try:
        with Session(engine) as db:
            set_password(db, email, password)
    except (ValueError, LookupError) as e:
        print(f"{e}; nothing changed.", file=sys.stderr)
        return 1
    print(f"Password changed for {email}.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
