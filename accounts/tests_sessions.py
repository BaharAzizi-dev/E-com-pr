from django.contrib.sessions.models import Session
from django.db import connection
from django.test import Client, TestCase
from django.utils import timezone

from core.models import User


def make_user(phone, roles=('buyer',)):
    now = timezone.now()
    with connection.cursor() as cur:
        cur.execute(
            "INSERT INTO app_user(phone,display_name,status,created_at) "
            "VALUES(%s,%s,'active',%s) RETURNING id",
            [phone, phone, now],
        )
        uid = cur.fetchone()[0]
        for role in roles:
            cur.execute(
                "INSERT INTO user_role(user_id,role,status,created_at) "
                "VALUES(%s,%s,'active',%s) ON CONFLICT DO NOTHING",
                [uid, role, now],
            )
    return User.objects.get(id=uid)


def session_keys_for(user_id):
    keys = []
    for session in Session.objects.all():
        try:
            data = session.get_decoded()
        except Exception:  # noqa: BLE001, S112
            continue
        if str(data.get('_auth_user_id')) == str(user_id):
            keys.append(session.session_key)
    return keys


def latest_audit(action, target_id):
    with connection.cursor() as cur:
        cur.execute(
            'SELECT actor_user_id, reason FROM audit_log '
            'WHERE action = %s AND target_id = %s ORDER BY id DESC LIMIT 1',
            [action, target_id],
        )
        return cur.fetchone()


class SessionRevocationTests(TestCase):
    def test_user_can_revoke_all_own_sessions(self):
        user = make_user('09121000001')
        first = Client()
        first.force_login(user)
        second = Client()
        second.force_login(user)
        self.assertEqual(len(session_keys_for(user.id)), 2)

        response = first.post('/accounts/sessions/revoke/', {'reason': 'lost phone'})

        self.assertEqual(response.status_code, 302)
        self.assertEqual(session_keys_for(user.id), [])
        self.assertEqual(second.get('/sell/status/').status_code, 302)
        self.assertEqual(latest_audit('session_revocation', user.id), (user.id, 'lost phone'))

    def test_user_revocation_uses_a_default_reason_when_none_is_posted(self):
        user = make_user('09121000002')
        client = Client()
        client.force_login(user)

        response = client.post('/accounts/sessions/revoke/', {})

        self.assertEqual(response.status_code, 302)
        actor, reason = latest_audit('session_revocation', user.id)
        self.assertEqual(actor, user.id)
        self.assertTrue(reason)

    def test_admin_can_force_logout_a_user_with_reason(self):
        admin = make_user('09121000010', roles=('buyer', 'admin'))
        target = make_user('09121000011')
        target_client = Client()
        target_client.force_login(target)
        admin_client = Client()
        admin_client.force_login(admin)

        response = admin_client.post(
            f'/manage/users/{target.id}/revoke-sessions/',
            {'reason': 'stolen laptop'},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(session_keys_for(target.id), [])
        self.assertTrue(session_keys_for(admin.id))
        self.assertEqual(latest_audit('session_revocation', target.id), (admin.id, 'stolen laptop'))

    def test_admin_revocation_without_reason_changes_nothing(self):
        admin = make_user('09121000020', roles=('buyer', 'admin'))
        target = make_user('09121000021')
        target_client = Client()
        target_client.force_login(target)
        admin_client = Client()
        admin_client.force_login(admin)

        response = admin_client.post(f'/manage/users/{target.id}/revoke-sessions/', {})

        self.assertEqual(response.status_code, 302)
        self.assertEqual(len(session_keys_for(target.id)), 1)
        self.assertIsNone(latest_audit('session_revocation', target.id))

    def test_only_admin_can_reach_the_admin_session_pages(self):
        buyer = make_user('09121000030')
        admin = make_user('09121000031', roles=('buyer', 'admin'))
        buyer_client = Client()
        buyer_client.force_login(buyer)
        admin_client = Client()
        admin_client.force_login(admin)

        self.assertEqual(buyer_client.get('/manage/users/').status_code, 404)
        self.assertEqual(buyer_client.post(f'/manage/users/{buyer.id}/revoke-sessions/', {'reason': 'x'}).status_code, 404)
        self.assertEqual(Client().get('/manage/users/').status_code, 302)
        page = admin_client.get('/manage/users/')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, buyer.phone)

    def test_revoke_user_sessions_requires_a_reason(self):
        from accounts.mixins import revoke_user_sessions
        user = make_user('09121000040')
        with self.assertRaises(ValueError):
            revoke_user_sessions(user.id, reason='   ')
