"""PaymentGateway interface tests (PRD 12.2, BR-24, F-09 step 3)."""
import dataclasses
import inspect
from pathlib import Path

from django.test import SimpleTestCase, override_settings

from payments.gateway import (
    CreatePaymentResult,
    GatewayUnavailable,
    InquireResult,
    PaymentGateway,
    RefundResult,
    UnavailableGateway,
    VerifyResult,
    get_gateway,
)

CONTRACT_METHODS = ('create_payment', 'verify', 'inquire', 'refund')


class InterfaceContractTests(SimpleTestCase):
    def test_interface_declares_all_four_contract_methods(self):
        for name in CONTRACT_METHODS:
            with self.subTest(method=name):
                self.assertIn(name, PaymentGateway.__abstractmethods__)

    def test_a_partial_adapter_cannot_be_instantiated(self):
        class HalfImplemented(PaymentGateway):
            def create_payment(self, *, amount, callback_url, order_id, description):
                return CreatePaymentResult(authority='a', pay_url='u')

        with self.assertRaises(TypeError):
            HalfImplemented()

    def test_method_signatures_match_the_prd_inputs(self):
        expected = {
            'create_payment': ['amount', 'callback_url', 'order_id', 'description'],
            'verify': ['authority', 'expected_amount'],
            'inquire': ['authority'],
            'refund': ['ref_id', 'amount', 'reason'],
        }
        for name, params in expected.items():
            with self.subTest(method=name):
                sig = inspect.signature(getattr(PaymentGateway, name))
                names = list(sig.parameters)
                # `self` is implicit on the class; every PRD input after it
                # must be keyword-only so call sites cannot swap arguments.
                self.assertEqual(names[0], 'self')
                self.assertEqual(names[1:], params)
                for param in list(sig.parameters.values())[1:]:
                    self.assertIs(param.kind, inspect.Parameter.KEYWORD_ONLY)

    def test_results_carry_only_the_fields_prd_12_2_allows(self):
        self.assertEqual(
            [f.name for f in dataclasses.fields(CreatePaymentResult)],
            ['authority', 'pay_url'],
        )
        self.assertEqual(
            [f.name for f in dataclasses.fields(VerifyResult)],
            ['status', 'ref_id', 'fee'],
        )
        self.assertEqual(
            [f.name for f in dataclasses.fields(InquireResult)],
            ['status', 'ref_id', 'fee'],
        )
        self.assertEqual(
            [f.name for f in dataclasses.fields(RefundResult)],
            ['status', 'refund_ref'],
        )

    def test_results_are_immutable_snapshots(self):
        result = VerifyResult(status='paid', ref_id='ref-1', fee=12_000)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            result.status = 'failed'


class AdapterSelectionTests(SimpleTestCase):
    """The adapter is chosen by PAYMENT_MODE and nothing else (PRD 12.1)."""

    @override_settings(PAYMENT_MODE='live')
    def test_live_mode_returns_an_adapter_that_refuses_every_call(self):
        gateway = get_gateway()
        self.assertIsInstance(gateway, PaymentGateway)
        self.assertIsInstance(gateway, UnavailableGateway)
        calls = [
            lambda: gateway.create_payment(
                amount=100_000, callback_url='cb', order_id=1, description='d'
            ),
            lambda: gateway.verify(authority='x', expected_amount=100_000),
            lambda: gateway.inquire(authority='x'),
            lambda: gateway.refund(ref_id='x', amount=100_000, reason='r'),
        ]
        for call in calls:
            with self.subTest(call=call), self.assertRaises(GatewayUnavailable):
                call()

    @override_settings(PAYMENT_MODE='mock')
    def test_mock_mode_returns_an_adapter_from_the_interface(self):
        # Step 3: the mock adapter itself is step 4; the factory must already
        # hand back something that satisfies the interface.
        self.assertIsInstance(get_gateway(), PaymentGateway)

    @override_settings(PAYMENT_MODE='sandbox')
    def test_an_unknown_mode_is_refused_not_silently_mocked(self):
        with self.assertRaises(GatewayUnavailable):
            get_gateway()


class AppTalksOnlyToTheInterfaceTests(SimpleTestCase):
    """BR-24: application code imports the interface, never an adapter."""

    # Registering mock URLs (payments.mock_urls) is legitimate; reaching for
    # the adapter class or the gateway's own store from app code is not.
    FORBIDDEN = ('payments.mock_gateway', 'payments.mock_service', 'MockGateway')

    def test_no_app_module_imports_a_concrete_adapter(self):
        project_root = Path(__file__).resolve().parent.parent
        offenders = []
        for app_dir in ('orders', 'cart', 'inventory', 'catalog', 'accounts', 'core', 'config'):
            for path in (project_root / app_dir).rglob('*.py'):
                text = path.read_text(encoding='utf-8')
                for needle in self.FORBIDDEN:
                    if needle in text:
                        offenders.append(f'{path.relative_to(project_root)}: {needle}')
        # Calling payments.gateway.get_gateway() is talking to the interface;
        # naming a concrete adapter (MockGateway) from app code is not.
        self.assertEqual(offenders, [])
