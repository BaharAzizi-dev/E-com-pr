from django.test import TestCase
from django.urls import reverse


class AccessibilityMarkersTests(TestCase):
    def test_shared_shell_has_skip_link_focus_styles_and_live_messages(self):
        response = self.client.get(reverse('home'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'class="skip-link"')
        self.assertContains(response, 'href="#main-content"')
        self.assertContains(response, 'id="main-content"')
        self.assertContains(response, ':focus-visible')
        self.assertContains(response, 'aria-live="polite"')
        self.assertContains(response, 'aria-label="ناوبری اصلی"')

    def test_search_fields_have_programmatic_labels(self):
        home = self.client.get(reverse('home'))
        self.assertContains(home, 'for="home-search"')
        self.assertContains(home, 'id="home-search"')

        search = self.client.get(reverse('search'))
        self.assertContains(search, 'for="search-q"')
        self.assertContains(search, 'id="search-q"')

    def test_auth_fields_have_labels_and_autocomplete_hints(self):
        login_page = self.client.get(reverse('login'))
        self.assertContains(login_page, 'for="id_phone"')
        self.assertContains(login_page, 'id="id_phone"')
        self.assertContains(login_page, 'autocomplete="tel"')
        self.assertContains(login_page, 'autocomplete="current-password"')

        signup_page = self.client.get(reverse('signup'))
        self.assertContains(signup_page, 'for="id_phone"')
        self.assertContains(signup_page, 'id="id_phone"')
        self.assertContains(signup_page, 'autocomplete="tel"')
        self.assertContains(signup_page, 'autocomplete="new-password"')

    def test_auth_error_is_announced(self):
        response = self.client.post(
            reverse('login'), {'phone': '09123456789', 'password': ''}
        )
        self.assertContains(response, 'role="alert"')

    def test_optional_otp_pages_are_labelled_for_signed_in_users(self):
        from django.db import connection
        from django.utils import timezone

        from core.models import User

        now = timezone.now()
        with connection.cursor() as cur:
            cur.execute(
                "INSERT INTO app_user(phone,display_name,status,created_at) "
                "VALUES('09123456789','', 'active', %s) RETURNING id",
                [now],
            )
            uid = cur.fetchone()[0]
        user = User.objects.get(id=uid)
        self.client.force_login(user)
        request_page = self.client.get(reverse('otp_request'))
        self.assertContains(request_page, 'for="id_phone"')
        self.assertContains(request_page, 'id="id_phone"')
        self.assertContains(request_page, 'autocomplete="tel"')

        verify_page = self.client.get(reverse('otp_verify'))
        self.assertContains(verify_page, 'for="id_code"')
        self.assertContains(verify_page, 'id="id_code"')
        self.assertContains(verify_page, 'autocomplete="one-time-code"')
        self.assertContains(verify_page, 'aria-describedby="code-help"')

    def test_rules_table_headers_use_column_scope(self):
        response = self.client.get(reverse('rules'))
        self.assertContains(response, 'scope="col"')
