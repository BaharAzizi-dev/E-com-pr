"""Mock PaymentGateway adapter (PRD 12, Demo Mode, ``PAYMENT_MODE=mock``).

The app talks to this class only through the :mod:`payments.gateway`
interface; it delegates to :mod:`payments.mock_service`, which owns the
gateway's own table. Verification happens in-process against that separate
store — PRD 12.6 lists "gateway network behaviour" as the simulated part, so
no HTTP client and no ``httpx`` dependency is needed. Everything else (the
app's server logic, idempotency, locking) is identical to live mode.
"""
from payments import mock_service
from payments.gateway import (
    CreatePaymentResult,
    InquireResult,
    PaymentGateway,
    RefundResult,
    VerifyResult,
)


class MockGateway(PaymentGateway):
    """The Demo Mode adapter; refuses nothing, fakes nothing else."""

    def create_payment(self, *, amount, callback_url, order_id, description):
        # `description` has no column in mock_gateway.mock_transaction
        # (schema.sql): the mock records what the schema allows and drops it.
        authority, pay_url = mock_service.create_transaction(
            amount=amount,
            callback_url=callback_url,
            order_ref=order_id,
        )
        return CreatePaymentResult(authority=authority, pay_url=pay_url)

    def verify(self, *, authority, expected_amount):
        status, ref_id, fee = mock_service.verify(authority, expected_amount)
        return VerifyResult(status=status, ref_id=ref_id, fee=fee)

    def inquire(self, *, authority):
        status, ref_id, fee = mock_service.inquire(authority)
        return InquireResult(status=status, ref_id=ref_id, fee=fee)

    def refund(self, *, ref_id, amount, reason):
        status, refund_ref = mock_service.refund(
            ref_id=ref_id, amount=amount, reason=reason
        )
        return RefundResult(status=status, refund_ref=refund_ref)

    def inquire_refund(self, *, ref_id):
        status, refund_ref = mock_service.inquire_refund(ref_id=ref_id)
        return RefundResult(status=status, refund_ref=refund_ref)
