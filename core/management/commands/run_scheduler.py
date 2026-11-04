import logging

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.interval import IntervalTrigger
from django.core.management.base import BaseCommand

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Run the single scheduler process for background jobs (NFR-05).'

    def handle(self, *args, **options):
        scheduler = BlockingScheduler()
        # Dummy heartbeat job to prove the scheduler process runs.
        scheduler.add_job(
            self._heartbeat,
            trigger=IntervalTrigger(seconds=30),
            id='heartbeat',
            replace_existing=True,
        )
        self.stdout.write('Scheduler started.')
        try:
            scheduler.start()
        except (KeyboardInterrupt, SystemExit):
            scheduler.shutdown()
            self.stdout.write('Scheduler stopped.')

    @staticmethod
    def _heartbeat():
        logger.info('scheduler heartbeat')
