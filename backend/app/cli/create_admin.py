"""Create the first dashboard administrator account.

Usage (from `backend/`):

    python -m app.cli.create_admin --email admin@example.com --password '...' --name "Admin" --role super_admin

The password can also be supplied via the ADMIN_BOOTSTRAP_PASSWORD environment
variable (recommended for non-interactive setups). The password is never
logged or printed.
"""

import argparse
import asyncio
import os
import sys

from sqlalchemy import select

from app.core.database import async_sessionmaker, engine
from app.core.security import hash_password
from app.models import Admin

VALID_ROLES = {"super_admin", "admin", "viewer"}


async def create_admin(email: str, password: str, name: str | None, role: str) -> None:
    email = email.strip().lower()
    if not email or "@" not in email:
        raise SystemExit("error: a valid email address is required")
    if len(password) < 10:
        raise SystemExit("error: password must be at least 10 characters")
    if role not in VALID_ROLES:
        raise SystemExit(f"error: role must be one of {sorted(VALID_ROLES)}")

    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        existing = await session.scalar(select(Admin.id).where(Admin.email == email))
        if existing is not None:
            raise SystemExit(f"error: an admin with email {email} already exists")
        admin = Admin(
            email=email,
            name=name,
            role=role,
            is_active=True,
            password_hash=hash_password(password),
        )
        session.add(admin)
        await session.commit()
        print(f"created admin {email} (role={role}) id={admin.id}")
    await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="Create a dashboard administrator")
    parser.add_argument("--email", required=True, help="Admin email address")
    parser.add_argument("--name", default=None, help="Display name")
    parser.add_argument(
        "--role", default="super_admin", choices=sorted(VALID_ROLES), help="Role"
    )
    password_env = os.environ.get("ADMIN_BOOTSTRAP_PASSWORD")
    parser.add_argument(
        "--password",
        default=password_env,
        help="Password (or set ADMIN_BOOTSTRAP_PASSWORD; never shown in logs)",
    )
    args = parser.parse_args()
    if not args.password:
        raise SystemExit("error: pass --password or set ADMIN_BOOTSTRAP_PASSWORD")
    asyncio.run(create_admin(args.email, args.password, args.name, args.role))


if __name__ == "__main__":
    sys.exit(main())
