"""M5 backfill: create Reporter records for messages ingested before M5.

Additive and idempotent - it never deletes or rewrites existing rows. For
every stored inbound message with an identifiable sender it upserts the
reporter (counting each message once) and links ``issue_reports.reporter_db_id``
so the dashboard can show reporter info on pre-M5 issues.

Usage: python -m scripts.backfill_reporters [--dry-run]
"""

import argparse
import asyncio
import logging

from sqlalchemy import select

from app.core.config import get_settings
from app.core.database import session_factory
from app.models import Message, IssueReport
from app.services.reporters import link_reporter_to_reports, upsert_reporter

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


async def run(dry_run: bool = False) -> int:
    created = 0
    async with session_factory() as session:
        messages = (await session.execute(select(Message).order_by(Message.id))).scalars().all()
        for message in messages:
            if not message.sender_id:
                continue
            reporter = await upsert_reporter(
                session,
                sender_id=message.sender_id,
                sender_name=message.sender_name,
                channel_id=message.channel_id,
                channel_type=message.channel_type,
            )
            if reporter is not None:
                await link_reporter_to_reports(session, message_id=message.id, reporter=reporter)
                created += 1
        if not dry_run:
            await session.commit()
    return created


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    settings = get_settings()
    logger.info("Backfilling reporters (dry_run=%s, database=%s)", args.dry_run, settings.database_url.split("@")[-1])
    count = asyncio.run(run(dry_run=args.dry_run))
    logger.info("Backfill complete: %s message(s) matched", count)


if __name__ == "__main__":
    main()
