"""Run the single scheduler process for background jobs (NFR-05).

Every job is described once in ``JOBS`` and registered by ``register_jobs``.
There are deliberately no placeholder/heartbeat jobs: a job is added here only
when its real service function exists: reservation expiry, payment
reconciliation, seller SLA, auto-complete and refund polling. The last three
were added with Phase 6's order state machine; refund polling is Phase 7.
"""
import logging
from collections.abc import Callable
from dataclasses import dataclass

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.interval import IntervalTrigger
from django.conf import settings
from django.core.management.base import BaseCommand

from inventory.services import expire_reservations
from orders.jobs import auto_complete_orders, enforce_seller_sla
from payments.reconciliation import reconcile_payments
from refunds.services import poll_refunds

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class JobSpec:
    id: str
    func: Callable[[], object]
    seconds: int


def _demo_mode():
    """Demo Mode is ``PAYMENT_MODE=mock`` (PRD 12.1); it shortens intervals."""
    return str(getattr(settings, 'PAYMENT_MODE', 'mock')).lower() == 'mock'


def _interval(live_seconds, demo_seconds):
    return demo_seconds if _demo_mode() else live_seconds


# One list is the only place jobs are declared. Intervals are the PRD 5.3.4
# live/demo values. Seller SLA, auto-complete and refund polling share the
# 1 min / 15 s slot.
JOBS: tuple[JobSpec, ...] = (
    JobSpec('expire_reservations', expire_reservations, _interval(60, 15)),
    JobSpec('reconcile_payments', reconcile_payments, _interval(300, 30)),
    JobSpec('enforce_seller_sla', enforce_seller_sla, _interval(60, 15)),
    JobSpec('auto_complete_orders', auto_complete_orders, _interval(60, 15)),
    JobSpec('poll_refunds', poll_refunds, _interval(60, 15)),
)


def register_jobs(scheduler):
    """Attach every spec in JOBS to ``scheduler`` and return the count."""
    for spec in JOBS:
        scheduler.add_job(
            spec.func,
            trigger=IntervalTrigger(seconds=spec.seconds),
            id=spec.id,
            replace_existing=True,
        )
    return len(JOBS)


class Command(BaseCommand):
    help = 'Run the single scheduler process for background jobs (NFR-05).'

    def handle(self, *args, **options):
        scheduler = BlockingScheduler()
        count = register_jobs(scheduler)
        if count:
            self.stdout.write(f'Scheduler started with {count} job(s): {", ".join(s.id for s in JOBS)}')
        else:
            self.stdout.write(
                'Scheduler started with 0 jobs. No service function exists; '
                'no placeholder job is registered.'
            )
        try:
            scheduler.start()
        except (KeyboardInterrupt, SystemExit):
            scheduler.shutdown()
            self.stdout.write('Scheduler stopped.')
