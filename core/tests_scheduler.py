from apscheduler.schedulers.blocking import BlockingScheduler
from django.conf import settings
from django.test import SimpleTestCase, override_settings

from core.management.commands.run_scheduler import (
    JOBS,
    JobSpec,
    _interval,
    register_jobs,
)
from inventory.services import expire_reservations
from payments.reconciliation import reconcile_payments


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

    def test_phase5_jobs_are_registered_with_real_functions(self):
        by_id = {spec.id: spec for spec in JOBS}
        self.assertEqual(
            set(by_id), {'expire_reservations', 'reconcile_payments'}
        )
        self.assertIs(by_id['expire_reservations'].func, expire_reservations)
        self.assertIs(by_id['reconcile_payments'].func, reconcile_payments)
        # PRD 5.3.4: 1 min / 15 s and 5 min / 30 s live / demo.
        if str(settings.PAYMENT_MODE).lower() == 'mock':
            self.assertEqual(by_id['expire_reservations'].seconds, 15)
            self.assertEqual(by_id['reconcile_payments'].seconds, 30)
        else:
            self.assertEqual(by_id['expire_reservations'].seconds, 60)
            self.assertEqual(by_id['reconcile_payments'].seconds, 300)

    def test_interval_helper_selects_live_and_demo_values(self):
        with override_settings(PAYMENT_MODE='mock'):
            self.assertEqual(_interval(60, 15), 15)
        with override_settings(PAYMENT_MODE='live'):
            self.assertEqual(_interval(60, 15), 60)

    def test_sla_and_autocomplete_are_not_faked_before_phase6(self):
        ids = {spec.id for spec in JOBS}
        self.assertNotIn('enforce_seller_sla', ids)
        self.assertNotIn('auto_complete_orders', ids)
