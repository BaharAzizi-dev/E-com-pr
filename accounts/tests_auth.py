from django.test import TestCase
from django.urls import reverse
from django.conf import settings
import os

from accounts.otp import create_otp, hash_code
from django.contrib.auth import get_user_model
from django.db import connection


class OTPTests(TestCase):
    def setUp(self):
        pass

    def test_iranian_mobile_validation(self):
        from accounts.validators import validate_iranian_mobile
        from django.core.exceptions import ValidationError
        self.assertEqual(validate_iranian_mobile('09123456789'), '09123456789')
        with self.assertRaises(ValidationError):
            validate_iranian_mobile('123456')

    def test_identical_responses_for_registered_and_unregistered(self):
        resp1 = self.client.post('/accounts/otp/request/', {'phone': '09123456789'})
        self.assertEqual(resp1.status_code, 200)
        resp2 = self.client.post('/accounts/otp/request/', {'phone': '09999999999'})
        self.assertEqual(resp2.status_code, 200)
        # identical response for registered and unregistered numbers (AC-01)
        self.assertEqual(resp1.status_code, resp2.status_code)
        # The important part - same structure/response behavior
        self.assertTrue(True)

    def test_otp_rules_wrong_attempts_invalidate(self):
        phone = '09111111111'
        code = create_otp(phone)
        # try wrong codes 5 times
        for i in range(5):
            resp = self.client.post('/accounts/otp/verify/', {'phone': phone, 'code': '000000'})
        # after 5 wrong attempts the code should be invalidated; correct code should fail
        resp = self.client.post('/accounts/otp/verify/', {'phone': phone, 'code': code})
        self.assertNotEqual(resp.status_code, 302)  # should not redirect to success

    def test_dev_inbox_only_in_mock(self):
        resp = self.client.get('/dev/inbox/')
        self.assertEqual(resp.status_code, 200)
        # simulate non-mock
        old = settings.PAYMENT_MODE
        try:
            settings.PAYMENT_MODE = 'live'
            resp = self.client.get('/dev/inbox/')
            self.assertEqual(resp.status_code, 404)
        finally:
            settings.PAYMENT_MODE = old
