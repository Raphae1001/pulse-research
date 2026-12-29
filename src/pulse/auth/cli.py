"""Creates PULSE's single pre-provisioned login (password + TOTP) -- there
is deliberately no signup endpoint (see `pulse.db.models.User`'s docstring
for why).

    uv run python -m pulse.auth.cli create-user --username <name>
"""

import argparse
import getpass

from pulse.auth.security import generate_totp_secret, hash_password, totp_provisioning_uri
from pulse.db.models import User
from pulse.db.session import get_sessionmaker
from pulse.timeutil import utcnow


def create_user(username: str, password: str) -> str:
    """Returns the new user's TOTP secret (also printed as a
    provisioning URI by the CLI) -- the one time it's ever shown.
    """
    secret = generate_totp_secret()
    with get_sessionmaker()() as session:
        session.add(
            User(
                username=username,
                password_hash=hash_password(password),
                totp_secret=secret,
                created_at=utcnow(),
            )
        )
        session.commit()
    return secret


def main() -> None:
    parser = argparse.ArgumentParser(prog="pulse.auth")
    subparsers = parser.add_subparsers(dest="command", required=True)
    create_parser = subparsers.add_parser("create-user")
    create_parser.add_argument("--username", required=True)
    args = parser.parse_args()

    if args.command == "create-user":
        password = getpass.getpass("Password: ")
        confirm = getpass.getpass("Confirm password: ")
        if password != confirm:
            raise SystemExit("Passwords don't match")

        secret = create_user(args.username, password)
        uri = totp_provisioning_uri(secret, args.username)
        print(f"User {args.username!r} created.")
        print(f"TOTP secret: {secret}")
        print(f"Scan this into an authenticator app, or add it manually:\n{uri}")


if __name__ == "__main__":
    main()
