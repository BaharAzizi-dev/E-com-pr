"""PaymentGateway adapter interface (PRD 12.2, BR-24, F-09).

All gateway-specific details live behind this interface and the app code calls
only these four methods — the PRD names ``createPayment``, ``verify``,
``inquire`` and ``refund``; Python spelling is ``create_payment`` etc. The app
stores only what PRD 12.2 allows: ``authority``, ``ref_id``, amount, fee,
status and timestamps. ``PAYMENT_MODE`` selects the concrete adapter
(PRD 12.1: only the adapter changes between modes, never the server logic).

No card number, CVV or PIN ever appears in any signature, result or log.
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass

from django.conf import settings


class GatewayError(Exception):
    """The gateway call could not be completed (config, protocol, network)."""


class GatewayUnavailable(GatewayError):
    """No usable adapter exists for the configured ``PAYMENT_MODE``."""


@dataclass(frozen=True)
class CreatePaymentResult:
    """Output of ``createPayment`` (PRD 12.2): start a payment session."""

    authority: str
    pay_url: str


@dataclass(frozen=True)
class VerifyResult:
    """Output of ``verify``: ``paid`` / ``not_paid`` / ``already_verified`` / ``error``."""

    status: str
    ref_id: str | None = None
    fee: int | None = None


@dataclass(frozen=True)
class InquireResult:
    """Output of ``inquire``: ``paid`` / ``failed`` / ``abandoned`` / ``pending``."""

    status: str
    ref_id: str | None = None
    fee: int | None = None


@dataclass(frozen=True)
class RefundResult:
    """Output of ``refund``: ``success`` / ``pending`` / ``failed``."""

    status: str
    refund_ref: str | None = None


class PaymentGateway(ABC):
    """The four-method contract every adapter implements (PRD 12.2)."""

    @abstractmethod
    def create_payment(self, *, amount, callback_url, order_id, description):
        """Start a payment session for ``amount`` rials; return authority + pay_url."""

    @abstractmethod
    def verify(self, *, authority, expected_amount):
        """Server-to-server verification; return status, ref_id and gateway fee."""

    @abstractmethod
    def inquire(self, *, authority):
        """Ask the gateway the current truth about one authority (reconciliation)."""

    @abstractmethod
    def refund(self, *, ref_id, amount, reason):
        """Full refund of a verified payment; return status and refund_ref."""


class UnavailableGateway(PaymentGateway):
    """Adapter used when the configured mode has no usable gateway.

    Every call raises :class:`GatewayUnavailable` and touches nothing — no row,
    no authority, no partial state. This is the honest live-mode state of this
    repository: the real adapter (Appendix A prerequisites) does not exist, so
    checkout must fail with a clear message instead of pretending to take a
    payment. Until the mock adapter lands, mock mode reports the same clear
    unavailability rather than a broken import.
    """

    def __init__(self, reason):
        self.reason = reason

    def _refuse(self):
        raise GatewayUnavailable(self.reason)

    def create_payment(self, *, amount, callback_url, order_id, description):
        self._refuse()

    def verify(self, *, authority, expected_amount):
        self._refuse()

    def inquire(self, *, authority):
        self._refuse()

    def refund(self, *, ref_id, amount, reason):
        self._refuse()


def get_gateway():
    """Return the adapter selected by ``PAYMENT_MODE`` (PRD 12.1).

    Both branches currently refuse: the mock adapter is Phase 4 step 4 (this
    step ships only the interface), and the live adapter does not exist in this
    repository at all (Appendix A prerequisites unmet). Any other mode value is
    refused outright — an unknown mode must never silently fall back to a
    working one. Step 4 swaps the ``mock`` branch for the real mock gateway.
    """
    mode = getattr(settings, 'PAYMENT_MODE', 'mock')
    if mode == 'mock':
        return UnavailableGateway(
            'سرویس درگاه mock هنوز ساخته نشده است (Phase 4 step 4).'
        )
    if mode == 'live':
        return UnavailableGateway(
            'درگاه پرداخت زنده در این مخزن پیاده‌سازی نشده است؛ پرداخت ممکن نیست.'
        )
    raise GatewayUnavailable(f'PAYMENT_MODE={mode!r} has no payment adapter.')
