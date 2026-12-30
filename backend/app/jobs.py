"""Scheduled jobs. Run inside the API process (CRM_RUN_SCHEDULER=true) or from cron:

  python -m app.jobs renewals      licence renewal opportunities and notices
  python -m app.jobs campaigns     send the next batch of queued campaign email (cron: every minute)
  python -m app.jobs technologies  check the websites of accounts waiting for it (new accounts, "check all")
"""
from __future__ import annotations

import asyncio
import logging
import sys

from sqlalchemy import text

from . import campaigns, install_base, monitoring, renewal_deals, reports, technologies, tracking
from .config import get_settings
from .db import SessionLocal, engine
from .entitlements import auto_close_lapsed, send_renewal_notices

log = logging.getLogger("crm.jobs")
LOCK_ID = 74210601  # pg advisory locks: only one API worker runs a job at a time
CAMPAIGN_LOCK_ID = 74210602
INTERVAL_SECONDS = 6 * 3600  # renewal check: idempotent, so a few times a day is harmless
CAMPAIGN_INTERVAL_SECONDS = 30
TECH_LOCK_ID = 74210603
TECH_INTERVAL_SECONDS = 60  # only accounts waiting for a check are looked at: nothing is re-checked on a schedule
TECH_BATCH = 20
REPORT_LOCK_ID = 74210604
REPORT_INTERVAL_SECONDS = 120  # scheduled reports go out within two minutes of their time


def run_renewals() -> int:
    with SessionLocal() as db:
        if not db.scalar(text("SELECT pg_try_advisory_xact_lock(:id)"), {"id": LOCK_ID}):
            return 0
        pruned = tracking.prune(db, get_settings().tracking_retention_days)
        if pruned:
            log.info("Forgot %s website events older than %s days", pruned, get_settings().tracking_retention_days)
        closed = auto_close_lapsed(db)
        if closed:
            log.info("Closed %s lapsed licence(s) renewed later", closed)
        opened = renewal_deals.open_renewal_opportunities(db)  # commits
        if opened.created or opened.added or opened.noted:
            log.info("Renewal opportunities: %s opened, %s added to, %s noted", opened.created, opened.added,
                     opened.noted)
        if not db.scalar(text("SELECT pg_try_advisory_xact_lock(:id)"), {"id": LOCK_ID}):
            return 0  # the commit released the lock and another worker took it
        ib = install_base.open_renewal_opportunities(db)  # BMC subscriptions the fee reports do not cover; commits
        if ib.created or ib.added or ib.noted:
            log.info("Install base renewals: %s opened, %s added to, %s noted", ib.created, ib.added, ib.noted)
        if not db.scalar(text("SELECT pg_try_advisory_xact_lock(:id)"), {"id": LOCK_ID}):
            return 0
        n = send_renewal_notices(db)  # commits, which also releases the lock
        if n:
            log.info("Renewal notices sent for %s account(s)", n)
        return n


def run_campaigns() -> int:
    # The batch commits several times, so a transaction lock won't do. The session lock lives on a dedicated
    # connection, released on that same connection: a pooled session could unlock on another connection and leave
    # the lock held for good.
    with engine.connect() as lock_conn:
        if not lock_conn.scalar(text("SELECT pg_try_advisory_lock(:id)"), {"id": CAMPAIGN_LOCK_ID}):
            return 0
        try:
            with SessionLocal() as db:
                return campaigns.process(db, interval_seconds=CAMPAIGN_INTERVAL_SECONDS)
        finally:
            lock_conn.execute(text("SELECT pg_advisory_unlock(:id)"), {"id": CAMPAIGN_LOCK_ID})
            lock_conn.commit()


def run_technology_checks(limit: int = TECH_BATCH) -> int:
    """Check the websites of accounts waiting for it: each new account, one whose website or domain changed,
    and all of them after the upgrade or an administrator's "check all". Commits after each account."""
    with engine.connect() as lock_conn:
        if not lock_conn.scalar(text("SELECT pg_try_advisory_lock(:id)"), {"id": TECH_LOCK_ID}):
            return 0
        try:
            with SessionLocal() as db:
                n = technologies.run_pending(db, limit)
                if n:
                    log.info("Checked the website of %s account(s)", n)
                return n
        finally:
            lock_conn.execute(text("SELECT pg_advisory_unlock(:id)"), {"id": TECH_LOCK_ID})
            lock_conn.commit()


def run_reports() -> int:
    """Email the scheduled reports that are due."""
    with engine.connect() as lock_conn:
        if not lock_conn.scalar(text("SELECT pg_try_advisory_lock(:id)"), {"id": REPORT_LOCK_ID}):
            return 0
        try:
            with SessionLocal() as db:
                n = reports.run_due(db)
                if n:
                    log.info("Sent %s scheduled report(s)", n)
                return n
        finally:
            lock_conn.execute(text("SELECT pg_advisory_unlock(:id)"), {"id": REPORT_LOCK_ID})
            lock_conn.commit()


async def _loop(job, interval: int, name: str, key: str) -> None:
    await asyncio.sleep(30)  # let the API finish starting
    while True:
        try:
            await asyncio.to_thread(job)
            monitoring.record_job(key)
        except Exception:  # noqa: BLE001 - keep the loop alive; the next run retries
            log.exception("%s failed", name)
        await asyncio.sleep(interval)


async def scheduler() -> None:
    await asyncio.gather(_loop(run_renewals, INTERVAL_SECONDS, "Renewal check", "renewals"),
                         _loop(run_campaigns, CAMPAIGN_INTERVAL_SECONDS, "Campaign sending", "campaigns"),
                         _loop(run_technology_checks, TECH_INTERVAL_SECONDS, "Website technology check",
                               "technologies"),
                         _loop(run_reports, REPORT_INTERVAL_SECONDS, "Scheduled reports", "reports"))


if __name__ == "__main__":
    jobs = {"renewals": run_renewals, "campaigns": run_campaigns,
            "technologies": lambda: run_technology_checks(limit=100_000), "reports": run_reports}
    if len(sys.argv) != 2 or sys.argv[1] not in jobs:
        print("usage: python -m app.jobs renewals|campaigns|technologies|reports", file=sys.stderr)
        raise SystemExit(2)
    print(f"Done: {jobs[sys.argv[1]]()}")
