import argparse
import getpass
import os

from argon2 import PasswordHasher
from sqlalchemy import delete, select

from .core import Session
from .models import Account, LoginSession


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["init", "reset"])
    parser.add_argument("--username", default=os.getenv("LIFECUT_USERNAME"))
    args = parser.parse_args()
    if not args.username:
        parser.error("provide --username or LIFECUT_USERNAME")
    with Session.begin() as db:
        account = db.scalar(select(Account).with_for_update())
        if args.action == "init" and account:
            if account.username != args.username:
                parser.error("the existing account uses another username")
            return
        if args.action == "reset" and (not account or account.username != args.username):
            parser.error("account not found")
        password = os.getenv("LIFECUT_PASSWORD") or getpass.getpass("LifeCut password: ")
        if len(password) < 12:
            parser.error("password must have at least 12 characters")
        hashed = PasswordHasher().hash(password)
        if account:
            account.password_hash = hashed
            db.execute(delete(LoginSession).where(LoginSession.owner_id == account.id))
        else:
            db.add(Account(username=args.username, password_hash=hashed))


if __name__ == "__main__":
    main()
