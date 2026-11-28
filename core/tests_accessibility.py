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

    def test_otp_fields_have_labels_and_autocomplete_hints(self):
        request_page = self.client.get(reverse('otp_request'))
        self.assertContains(request_page, 'for="id_phone"')
        self.assertContains(request_page, 'id="id_phone"')
        self.assertContains(request_page, 'autocomplete="tel"')

        verify_page = self.client.get(reverse('otp_verify'))
        self.assertContains(verify_page, 'for="id_code"')
        self.assertContains(verify_page, 'id="id_code"')
        self.assertContains(verify_page, 'autocomplete="one-time-code"')
        self.assertContains(verify_page, 'aria-describedby="code-help"')

    def test_otp_error_is_announced(self):
        response = self.client.post(
            reverse('otp_verify'), {'phone': '09123456789', 'code': ''}
        )
        self.assertContains(response, 'role="alert"')

    def test_rules_table_headers_use_column_scope(self):
        response = self.client.get(reverse('rules'))
        self.assertContains(response, 'scope="col"')
