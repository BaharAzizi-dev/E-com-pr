from django.test import TestCase
from django.urls import reverse


class RulesPageTests(TestCase):
    def test_rules_page_is_public_and_explains_privacy(self):
        response = self.client.get(reverse('rules'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'قوانین و حریم خصوصی')
        self.assertContains(response, 'چه اطلاعاتی جمع می‌کنیم و چرا')
        self.assertContains(response, 'قوانین لغو و بازپرداخت')
        self.assertContains(response, 'نگهداری و حذف داده')

    def test_footer_on_the_homepage_links_to_the_rules_page(self):
        response = self.client.get(reverse('home'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'href="/rules/"')
        self.assertContains(response, 'قوانین و حریم خصوصی')
