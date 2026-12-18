"""Phase 9 step 4 tests: Audit Log search/filter (US-A08) and PRV/secret safety."""
import uuid
from datetime import UTC, datetime, timedelta
from unittest import mock

from django.test import Client, TestCase
from django.utils import timezone

from core.audit import write_audit
from core.persian import parse_jalali_date, to_jalali
from orders.tests import make_user


class AuditLogSearchTests(TestCase):
    def setUp(self):
        token = uuid.uuid4().int
        self.admin = make_user('0901' + str(token)[:7], roles=('admin',))
        self.other_admin = make_user(
            '0902' + str(uuid.uuid4().int)[:7], roles=('admin',)
        )
        self.buyer = make_user('0903' + str(token)[-7:], roles=('buyer',))
        self.seller = make_user(
            '0904' + str(uuid.uuid4().int)[:7], roles=('buyer', 'seller')
        )
        self.client = Client()
        self.client.force_login(self.admin)

    def write(self, actor_id, action, *, when=None, **kwargs):
        if when is not None:
            with mock.patch('core.audit.timezone.now', return_value=when):
                write_audit(actor_id, action, **kwargs)
        else:
            write_audit(actor_id, action, **kwargs)

    def test_filters_actor_action_entity_date_text_and_jalali_dates(self):
        older = datetime(2026, 12, 10, 10, 0, tzinfo=UTC)
        middle = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
        newer = datetime(2026, 12, 18, 10, 0, tzinfo=UTC)
        self.write(
            self.admin.id, 'test.alpha', when=older, target_type='payment',
            target_id=7, reason='alpha reason one', after_state={'status': 'paid'},
        )
        self.write(
            self.other_admin.id, 'test.beta', when=middle, target_type='order',
            target_id=42, reason='beta reason two', after_state={'status': 'held'},
        )
        self.write(
            self.admin.id, 'test.alpha', when=newer, target_type='payment',
            target_id=8, reason='gamma reason three',
            after_state={'marker': 'searchable-after-state'},
        )
        url = '/manage/audit/'

        # all rows
        body = self.client.get(url).content.decode()
        for text in ('test.alpha', 'test.beta', 'alpha reason one', 'beta reason two'):
            self.assertIn(text, body)

        # actor by display name / phone / id
        for value in (
            self.other_admin.display_name, self.other_admin.phone,
            str(self.other_admin.id),
        ):
            if not value:
                continue
            body = self.client.get(url, {'actor': value}).content.decode()
            self.assertIn('beta reason two', body)
            self.assertNotIn('alpha reason one', body)

        # action
        body = self.client.get(url, {'action': 'test.beta'}).content.decode()
        self.assertIn('beta reason two', body)
        self.assertNotIn('alpha reason one', body)
        self.assertNotIn('gamma reason three', body)

        # entity variants
        for value in ('payment:7', '7'):
            body = self.client.get(url, {'entity': value}).content.decode()
            self.assertIn('alpha reason one', body)
            self.assertNotIn('beta reason two', body)
            self.assertNotIn('gamma reason three', body)
        body = self.client.get(url, {'entity': 'payment'}).content.decode()
        self.assertIn('alpha reason one', body)
        self.assertIn('gamma reason three', body)
        self.assertNotIn('beta reason two', body)
        body = self.client.get(url, {'entity': 'order:42'}).content.decode()
        self.assertIn('beta reason two', body)
        self.assertNotIn('alpha reason one', body)

        # date range in Jalali covers only the middle row
        day_from = to_jalali(middle)
        day_to = to_jalali(middle)
        body = self.client.get(
            url, {'date_from': day_from, 'date_to': day_to}
        ).content.decode()
        self.assertIn('beta reason two', body)
        self.assertNotIn('alpha reason one', body)
        self.assertNotIn('gamma reason three', body)
        # Persian digits are accepted too
        persian_day = day_from.translate(str.maketrans('0123456789', '۰۱۲۳۴۵۶۷۸۹'))
        body = self.client.get(url, {'date_from': persian_day, 'date_to': persian_day}).content.decode()
        self.assertIn('beta reason two', body)
        self.assertNotIn('alpha reason one', body)

        # text search across reason and after_state
        body = self.client.get(url, {'q': 'gamma reason'}).content.decode()
        self.assertIn('gamma reason three', body)
        self.assertNotIn('beta reason two', body)
        body = self.client.get(url, {'q': 'searchable-after-state'}).content.decode()
        self.assertIn('gamma reason three', body)
        self.assertNotIn('beta reason two', body)

        # invalid dates return an error message, not a 500
        response = self.client.get(url, {'date_from': 'not-a-date'})
        self.assertEqual(response.status_code, 200)
        self.assertIn('معتبر نیست', response.content.decode())
        response = self.client.get(
            url, {'date_from': to_jalali(newer), 'date_to': to_jalali(older)}
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn('نباید بعد از', response.content.decode())

    def test_parse_jalali_date_helper(self):
        self.assertIsNone(parse_jalali_date(''))
        converted = parse_jalali_date('۱۴۰۵/۰۹/۲۷')
        self.assertEqual(converted.isoformat(), '2026-12-18')
        with self.assertRaises(ValueError):
            parse_jalali_date('1405/13/40')

    def test_pagination_preserves_filters(self):
        now = timezone.now()
        for index in range(32):
            self.write(
                self.admin.id, 'test.bulk', when=now - timedelta(minutes=index),
                target_type='payment', target_id=index + 1,
                reason=f'bulk reason {index}',
            )
        url = '/manage/audit/'
        page1 = self.client.get(url, {'action': 'test.bulk'}).content.decode()
        self.assertIn('نمایش 1 تا 30 از 32', page1)
        self.assertIn('صفحهٔ 1 از 2', page1)
        self.assertIn('?action=test.bulk&amp;page=2', page1)
        self.assertIn('bulk reason 0', page1)
        page2 = self.client.get(
            url, {'action': 'test.bulk', 'page': 2}
        ).content.decode()
        self.assertIn('نمایش 31 تا 32 از 32', page2)
        self.assertIn('bulk reason 31', page2)
        self.assertNotIn('bulk reason 0<', page2)

    def test_no_plaintext_national_id_iban_or_key_is_shown(self):
        fake_national_id = '0012345678'
        fake_iban = 'IR000000000000000000000001'
        fake_key = 'FAKE-SECRET-KEY-FOR-TEST-ONLY'
        self.write(
            self.admin.id, 'test.sensitive', target_type='seller_profile',
            target_id=99, reason=f'changed details IBAN {fake_iban}',
            before_state={
                'national_id': fake_national_id,
                'iban': fake_iban,
                'iban_enc': 'ciphertext-placeholder',
                'api_key': fake_key,
                'note': f'id {fake_national_id} and key {fake_key}',
            },
            after_state={
                'iban_masked': 'IR00****0001',
                'nested': {'national_id': fake_national_id, 'ok': 'shown-ok'},
            },
        )
        response = self.client.get('/manage/audit/', {'q': 'test.sensitive'})
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn('test.sensitive', body)
        self.assertIn('shown-ok', body)
        self.assertIn('***', body)
        self.assertNotIn(fake_national_id, body)
        self.assertNotIn(fake_iban, body)
        self.assertNotIn(fake_key, body)
        self.assertNotIn('IR00****0001', body)

    def test_audit_page_is_admin_only_read_only_and_get_only(self):
        url = '/manage/audit/'
        for user in (self.buyer, self.seller):
            self.assertEqual(
                Client(enforce_csrf_checks=True, HTTP_HOST='testserver').get(url).status_code,
                302,
            )
            client = Client()
            client.force_login(user)
            self.assertEqual(client.get(url).status_code, 404)
            self.assertEqual(client.post(url).status_code, 404)
        self.assertEqual(self.client.post(url).status_code, 405)
        self.assertEqual(self.client.head(url).status_code, 405)
