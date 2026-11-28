"""Run the single scheduler process for background jobs (NFR-05).

Every job is described once in ``JOBS`` and registered by ``register_jobs``.
There are deliberately no placeholder/heartbeat jobs: a job is added here only
when its real service function exists.
"""
import logging
from collections.abc import Callable
from dataclasses import dataclass

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.interval import IntervalTrigger
from django.core.management.base import BaseCommand

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class JobSpec:
    id: str
    func: Callable[[], object]
    seconds: int


# One list is the only place jobs are declared. The five jobs in the PRD
# (expire_reservations, reconcile_payments, poll_refunds, enforce_seller_sla,
# auto_complete_orders) are BLOCKED BY Phase 3: their services do not exist yet,
# so registering them now would be a fake job. Add each JobSpec here when the
# real function lands.
JOBS: tuple[JobSpec, ...] = ()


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
                'Scheduler started with 0 jobs. Real jobs are BLOCKED BY Phase 3; '
                'no placeholder job is registered.'
            )
        try:
            scheduler.start()
        except (KeyboardInterrupt, SystemExit):
            scheduler.shutdown()
            self.stdout.write('Scheduler stopped.')
