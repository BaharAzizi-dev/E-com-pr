from django.core.exceptions import PermissionDenied
from django.test import TestCase


class SellerIsolationTests(TestCase):
    def test_seller_isolation_requires_user(self):
        from accounts.mixins import enforce_seller_ownership
        with self.assertRaises(PermissionDenied):
            enforce_seller_ownership('table')

    def test_check_ownership_rejects_other_user(self):
        from accounts.mixins import check_ownership
        class Obj:
            user_id = 2
        with self.assertRaises(PermissionDenied):
            check_ownership(Obj(), 1)

    def test_br10_rejects_own_store(self):
        from accounts.mixins import check_not_own_store
        class Store:
            seller_id = 5
        with self.assertRaises(PermissionDenied):
            check_not_own_store(5, Store())
