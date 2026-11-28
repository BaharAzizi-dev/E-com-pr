from apscheduler.schedulers.blocking import BlockingScheduler
from django.test import SimpleTestCase

from core.management.commands.run_scheduler import JOBS, JobSpec, register_jobs


class SchedulerRegistryTests(SimpleTestCase):
    def test_jobs_are_declared_in_one_list(self):
        self.assertIsInstance(JOBS, tuple)
        for spec in JOBS:
            self.assertIsInstance(spec, JobSpec)
            self.assertTrue(spec.id)
            self.assertTrue(callable(spec.func))
            self.assertGreater(spec.seconds, 0)

    def test_register_jobs_uses_the_list(self):
        scheduler = BlockingScheduler()
        count = register_jobs(scheduler)
        self.assertEqual(count, len(JOBS))
        self.assertEqual(
            {job.id for job in scheduler.get_jobs()},
            {spec.id for spec in JOBS},
        )

    def test_no_heartbeat_or_placeholder_job(self):
        self.assertNotIn('heartbeat', {spec.id for spec in JOBS})
