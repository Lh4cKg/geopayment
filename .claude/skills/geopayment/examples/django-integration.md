# Django integration

A complete, layered example. The provider logic lives in `payments/gateways/`
and the business logic in `payments/services.py`. Views are thin. It assumes
an existing `shop.Order` with `total` (`DecimalField`), `currency`, `user`
and a `mark_paid()` method. Adapt the names to the real project, and
**reuse the project's existing payment models if they exist**.

```text
payments/
  models.py            PaymentAttempt, ProcessedCallback
  store.py             DjangoCallbackStore (transactional CallbackStore)
  gateways/
    __init__.py        get_gateway(name): registry, clients built once
    base.py            Checkout, GatewayResult, domain exceptions
    bog.py  flitt.py  tbc.py
  services.py          start_payment, process_callback, refresh_from_provider
  views.py  urls.py
  tests/test_callbacks.py
```

## settings.py: configuration from the environment

```python
import os

PAYMENTS = {
    "PUBLIC_BASE_URL": os.environ["PAYMENTS_PUBLIC_BASE_URL"],   # https://shop.example.ge
    "BOG_SANDBOX": os.environ.get("BOG_SANDBOX") == "1",
    "ENABLED": os.environ.get("PAYMENTS_ENABLED", "bog,flitt").split(","),
}
# Credentials stay in env: BOG_CLIENT_ID, BOG_CLIENT_SECRET, FLITT_MERCHANT_ID,
# FLITT_SECRET_KEY, TBC_API_KEY, TBC_CLIENT_ID, TBC_CLIENT_SECRET.
# Never put them in settings modules that get printed, or in templates.
```

## models.py

```python
import uuid
from django.db import models


def new_reference() -> str:          # module-level so migrations can serialise it
    return uuid.uuid4().hex


class PaymentAttempt(models.Model):
    class Status(models.TextChoices):
        CREATED = "created"
        PENDING = "pending"
        AUTHORIZED = "authorized"
        PAID = "paid"
        FAILED = "failed"
        REFUNDED = "refunded"
        PARTIALLY_REFUNDED = "partially_refunded"
        UNKNOWN = "unknown"          # outcome unknown (timeout) -> reconcile
        REVIEW = "review"            # amount mismatch etc. -> manual

    order = models.ForeignKey("shop.Order", on_delete=models.PROTECT, related_name="payment_attempts")
    provider = models.CharField(max_length=16)
    # our id sent to the provider (BOG external_order_id, Flitt order_id, TBC merchant_payment_id)
    reference = models.CharField(max_length=64, unique=True, default=new_reference)
    idempotency_key = models.UUIDField(default=uuid.uuid4, unique=True)
    provider_id = models.CharField(max_length=128, null=True, blank=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3, default="GEL")
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.CREATED)
    provider_status = models.CharField(max_length=64, blank=True, default="")
    error_code = models.CharField(max_length=64, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["provider", "provider_id"], name="uniq_provider_payment"),
        ]


class ProcessedCallback(models.Model):
    key = models.CharField(max_length=255, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
```

## store.py: the CallbackStore lives in the same DB transaction

```python
from django.db import IntegrityError, transaction
from .models import ProcessedCallback


class DjangoCallbackStore:
    """geopayment.core.CallbackStore. Call it inside transaction.atomic():
    if the order update later fails, the rollback also removes the key, so the
    provider's retry is processed again instead of being treated as a duplicate."""

    def add_if_new(self, key: str) -> bool:
        try:
            with transaction.atomic():            # savepoint
                ProcessedCallback.objects.create(key=key)
            return True
        except IntegrityError:
            return False
```

## gateways/base.py

```python
from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class Checkout:
    provider_id: str
    redirect_url: str


@dataclass(frozen=True)
class GatewayResult:
    provider_id: str
    status: str                 # PaymentAttempt.Status value
    provider_status: str | None


class GatewayError(Exception): ...
class GatewayUnavailable(GatewayError): ...      # transport/timeout/5xx: outcome may be unknown
class GatewayRejected(GatewayError):
    def __init__(self, code=None): super().__init__(code); self.code = code
class InvalidCallback(GatewayError): ...
class DuplicateCallback(GatewayError): ...
class AmountMismatch(GatewayError): ...
```

## gateways/bog.py and gateways/flitt.py: the only modules importing geopayment.providers

```python
# gateways/_common.py
from contextlib import contextmanager
from geopayment.core import PaymentStatus
from geopayment.core.exceptions import (
    APIError, AmountMismatchError, DuplicateCallbackError,
    SignatureVerificationError, TransportError, ValidationError,
)
from .base import AmountMismatch, DuplicateCallback, GatewayRejected, GatewayUnavailable, InvalidCallback

STATUS = {
    PaymentStatus.CREATED: "pending", PaymentStatus.PENDING: "pending",
    PaymentStatus.AUTHORIZED: "authorized", PaymentStatus.SUCCEEDED: "paid",
    PaymentStatus.FAILED: "failed", PaymentStatus.CANCELLED: "failed",
    PaymentStatus.EXPIRED: "failed", PaymentStatus.REFUNDED: "refunded",
    PaymentStatus.PARTIALLY_REFUNDED: "partially_refunded",
    PaymentStatus.UNKNOWN: "unknown",
}

@contextmanager
def translate_errors():
    try:
        yield
    except DuplicateCallbackError:
        raise DuplicateCallback() from None
    except AmountMismatchError:
        raise AmountMismatch() from None
    except SignatureVerificationError:
        raise InvalidCallback() from None
    except TransportError:                       # incl. TimeoutError_
        raise GatewayUnavailable() from None
    except APIError as e:
        if e.status_code is None or e.status_code >= 500:
            raise GatewayUnavailable() from None
        raise GatewayRejected(e.code) from None
    # ValidationError is a programming/input error in the caller's data:
    # let it propagate, EXCEPT while parsing callbacks (handled below).
```

```python
# gateways/bog.py
from django.conf import settings
from geopayment.core.exceptions import ValidationError
from geopayment.providers.bog import BOGPaymentsClient, BOGPaymentsConfig
from ._common import STATUS, translate_errors
from .base import Checkout, GatewayResult, InvalidCallback


class BOGGateway:
    name = "bog"

    def __init__(self, client: BOGPaymentsClient):
        self.client = client

    @classmethod
    def from_settings(cls):
        import os
        if settings.PAYMENTS["BOG_SANDBOX"]:
            config = BOGPaymentsConfig.sandbox(os.environ["BOG_CLIENT_ID"], os.environ["BOG_CLIENT_SECRET"])
        else:
            config = BOGPaymentsConfig.from_env()
        return cls(BOGPaymentsClient(config))

    def start(self, attempt) -> Checkout:
        base = settings.PAYMENTS["PUBLIC_BASE_URL"]
        back = f"{base}/payments/return/{attempt.reference}/"
        with translate_errors():
            pay = self.client.create_payment(
                amount=attempt.amount, currency=attempt.currency,
                callback_url=f"{base}/payments/bog/callback/",
                external_order_id=attempt.reference,
                redirect_urls={"success": back, "fail": back},
                idempotency_key=str(attempt.idempotency_key),
            )
        return Checkout(provider_id=pay.id, redirect_url=pay.checkout_url)

    def callback_provider_id(self, body: bytes, headers) -> str:
        try:
            with translate_errors():
                return self.client.parse_callback(body, headers).resource_id
        except ValidationError:
            raise InvalidCallback() from None

    def verify_callback(self, body: bytes, headers, *, attempt, store) -> GatewayResult:
        with translate_errors():
            p = self.client.handle_callback(
                body, headers, store=store,
                expected_amount=attempt.amount, expected_currency=attempt.currency,
            )
        return GatewayResult(p.id, STATUS[p.status], p.provider_status)

    def fetch(self, attempt) -> GatewayResult:
        from geopayment.providers.bog.callbacks import check_paid_amount
        with translate_errors():
            p = self.client.get_payment(attempt.provider_id)
            check_paid_amount(p, attempt.amount, attempt.currency)
        return GatewayResult(p.id, STATUS[p.status], p.provider_status)
```

```python
# gateways/flitt.py: same shape, different provider details
import os
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from geopayment.core import Secret
from geopayment.core.exceptions import ValidationError
from geopayment.providers.flitt import FlittPaymentsClient, FlittPaymentsConfig
from geopayment.providers.flitt.callbacks import check_paid_amount
from ._common import STATUS, translate_errors
from .base import Checkout, GatewayResult, InvalidCallback


class FlittGateway:
    name = "flitt"

    def __init__(self, client: FlittPaymentsClient):
        self.client = client

    @classmethod
    def from_settings(cls):
        return cls(FlittPaymentsClient(FlittPaymentsConfig(
            merchant_id=int(os.environ["FLITT_MERCHANT_ID"]),
            secret_key=Secret(os.environ["FLITT_SECRET_KEY"]),
        )))

    def start(self, attempt) -> Checkout:
        base = settings.PAYMENTS["PUBLIC_BASE_URL"]
        if not base.startswith("https://"):       # Flitt URLs are not https-checked by the SDK
            raise ImproperlyConfigured("PAYMENTS_PUBLIC_BASE_URL must be https")
        with translate_errors():
            pay = self.client.create_payment(
                amount=attempt.amount, currency=attempt.currency,
                order_id=attempt.reference,        # Flitt order_id == our reference == Payment.id
                order_desc=f"Order {attempt.order_id}",
                callback_url=f"{base}/payments/flitt/callback/",
                response_url=f"{base}/payments/return/{attempt.reference}/",
            )
        return Checkout(provider_id=pay.id, redirect_url=pay.checkout_url)

    def callback_provider_id(self, body: bytes, headers) -> str:
        try:
            with translate_errors():
                return self.client.parse_callback(body, headers).resource_id
        except ValidationError:
            raise InvalidCallback() from None

    def verify_callback(self, body: bytes, headers, *, attempt, store) -> GatewayResult:
        with translate_errors():
            p = self.client.handle_callback(body, headers, store=store,
                                            expected_amount=attempt.amount,
                                            expected_currency=attempt.currency)
        return GatewayResult(p.id, STATUS[p.status], p.provider_status)

    def fetch(self, attempt) -> GatewayResult:
        with translate_errors():
            p = self.client.get_payment(attempt.provider_id)
            check_paid_amount(p, attempt.amount, attempt.currency)
        return GatewayResult(p.id, STATUS[p.status], p.provider_status)
```

A TBC gateway has the same shape, with these differences: build it from
`TBCPaymentsConfig.from_env()`; pass `return_url=`, `merchant_payment_id=attempt.reference`
and `currency=` to `create_payment`; call `handle_callback(body, store=store)`
(there is no `expected_amount`), then
`geopayment.core.security.check_expected(p.amount, p.currency, attempt.amount, attempt.currency)`.
Store `pay.id` (`payId`) as `provider_id`. On `GatewayUnavailable` during
`start`, the outcome cannot be reconciled through the SDK.

## gateways/__init__.py: registry, clients built once

```python
from functools import lru_cache
from django.conf import settings

_GATEWAYS = {"bog": "payments.gateways.bog.BOGGateway",
             "flitt": "payments.gateways.flitt.FlittGateway"}

class UnknownProvider(LookupError): ...

@lru_cache(maxsize=None)
def get_gateway(name: str):
    if name not in _GATEWAYS or name not in settings.PAYMENTS["ENABLED"]:
        raise UnknownProvider(name)
    from django.utils.module_loading import import_string
    return import_string(_GATEWAYS[name]).from_settings()
```

## services.py: business logic, no geopayment imports

```python
import logging
from django.db import transaction
from .gateways import get_gateway
from .gateways.base import (AmountMismatch, DuplicateCallback, GatewayRejected,
                            GatewayUnavailable, InvalidCallback)
from .models import PaymentAttempt
from .store import DjangoCallbackStore

log = logging.getLogger(__name__)
S = PaymentAttempt.Status

ALLOWED = {   # current -> allowed next statuses
    S.CREATED: {S.PENDING, S.PAID, S.FAILED, S.UNKNOWN},
    S.PENDING: {S.AUTHORIZED, S.PAID, S.FAILED, S.UNKNOWN},
    S.UNKNOWN: {S.PENDING, S.AUTHORIZED, S.PAID, S.FAILED},
    S.AUTHORIZED: {S.PAID, S.FAILED},
    S.PAID: {S.REFUNDED, S.PARTIALLY_REFUNDED},
    S.PARTIALLY_REFUNDED: {S.REFUNDED},
    S.FAILED: set(), S.REFUNDED: set(), S.REVIEW: set(),
}


def start_payment(order, provider: str) -> str:
    """Return the checkout URL. The amount comes from the DB order, never the request."""
    gateway = get_gateway(provider)
    # Committed BEFORE the network call (do not wrap this in an outer atomic block,
    # and mark the view @transaction.non_atomic_requests if ATOMIC_REQUESTS=True).
    attempt = PaymentAttempt.objects.create(
        order=order, provider=provider, amount=order.total, currency=order.currency,
    )
    try:
        checkout = gateway.start(attempt)            # never auto-retried
    except GatewayUnavailable:
        attempt.status = S.UNKNOWN                   # reconcile job decides later
        attempt.save(update_fields=["status", "updated_at"])
        raise
    except GatewayRejected as e:
        attempt.status, attempt.error_code = S.FAILED, e.code or ""
        attempt.save(update_fields=["status", "error_code", "updated_at"])
        raise
    attempt.provider_id, attempt.status = checkout.provider_id, S.PENDING
    attempt.save(update_fields=["provider_id", "status", "updated_at"])
    return checkout.redirect_url


def apply_result(attempt: PaymentAttempt, result) -> None:
    """Idempotent transition. Must run inside transaction.atomic() on a locked row."""
    attempt.provider_status = result.provider_status or ""
    new = result.status
    if new == attempt.status or new not in ALLOWED.get(attempt.status, set()):
        if new != attempt.status:
            log.warning("ignored transition attempt=%s %s->%s", attempt.pk, attempt.status, new)
        attempt.save(update_fields=["provider_status", "updated_at"])
        return
    attempt.status = new
    attempt.save(update_fields=["status", "provider_status", "updated_at"])
    if new == S.PAID:
        attempt.order.mark_paid()                    # once: PAID is only entered once
        # side effects (emails, shipping) after commit:
        transaction.on_commit(lambda: notify_paid(attempt.order_id))   # your function


def process_callback(provider: str, body: bytes, headers) -> int:
    """Return the HTTP status for the provider."""
    gateway = get_gateway(provider)
    try:
        provider_id = gateway.callback_provider_id(body, headers)   # verified
    except InvalidCallback:
        log.warning("invalid %s callback", provider)                # no body in logs
        return 400
    try:
        with transaction.atomic():
            attempt = (PaymentAttempt.objects.select_for_update()
                       .filter(provider=provider, provider_id=provider_id).first())
            if attempt is None:
                log.warning("%s callback for unknown payment %s", provider, provider_id)
                return 404
            try:
                result = gateway.verify_callback(body, headers, attempt=attempt,
                                                 store=DjangoCallbackStore())
            except DuplicateCallback:
                return 200
            except AmountMismatch:
                attempt.status = S.REVIEW
                attempt.save(update_fields=["status", "updated_at"])
                log.error("amount mismatch attempt=%s", attempt.pk)
                return 200                                   # stop retries; humans decide
            apply_result(attempt, result)
        return 200
    except (GatewayUnavailable, GatewayRejected):
        return 503       # re-fetch failed: transaction rolled back, nothing recorded -> provider retries
```

Trade-off: `verify_callback` re-fetches from the provider while the row lock
and transaction are held (bounded by the SDK timeout of 15 s read). That is
what makes the store, the status update and the duplicate key atomic. If lock
time matters more than that, use `store=None`, rely on `ALLOWED` plus the row
lock for idempotency, and accept that duplicates are re-fetched.

```python
def refresh_from_provider(attempt_reference: str) -> PaymentAttempt:
    """Return page / reconciliation job: ask the provider, never trust the redirect."""
    attempt = PaymentAttempt.objects.get(reference=attempt_reference)
    if not attempt.provider_id:
        return attempt
    try:
        result = get_gateway(attempt.provider).fetch(attempt)
    except AmountMismatch:
        PaymentAttempt.objects.filter(pk=attempt.pk).update(status=S.REVIEW)
        return attempt
    except (GatewayUnavailable, GatewayRejected):
        return attempt
    with transaction.atomic():
        locked = PaymentAttempt.objects.select_for_update().get(pk=attempt.pk)
        apply_result(locked, result)
    return locked
```

## views.py and urls.py

```python
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from shop.models import Order
from . import services
from .gateways import UnknownProvider
from .gateways.base import GatewayError


@login_required
@require_POST
@transaction.non_atomic_requests
def start(request, order_id: int, provider: str):
    order = get_object_or_404(Order, pk=order_id, user=request.user, status=Order.Status.AWAITING_PAYMENT)
    try:
        url = services.start_payment(order, provider)
    except UnknownProvider:
        raise Http404
    except GatewayError:
        return render(request, "payments/unavailable.html", status=503)
    return redirect(url)                    # checkout_url returned by the SDK


@login_required
def return_page(request, reference: str):
    attempt = services.refresh_from_provider(reference)     # NOT proof by itself
    if attempt.order.user_id != request.user.id:
        raise Http404
    return render(request, "payments/return.html", {"attempt": attempt})


@csrf_exempt                     # providers cannot send CSRF tokens; authenticity = signature + re-fetch
@require_POST
def callback(request, provider: str):
    try:
        status = services.process_callback(provider, request.body, request.headers)  # RAW bytes
    except UnknownProvider:
        raise Http404
    return HttpResponse(status=status)
```

```python
# urls.py
from django.urls import path
from . import views

urlpatterns = [
    path("payments/start/<int:order_id>/<str:provider>/", views.start, name="payments-start"),
    path("payments/return/<str:reference>/", views.return_page, name="payments-return"),
    path("payments/<str:provider>/callback/", views.callback, name="payments-callback"),
]
```

Do not read `request.POST` before `request.body` in middleware for these
URLs. Do not let a proxy rewrite the body, because BOG signs the exact bytes.

## Reconciliation job (management command or Celery beat)

```python
from datetime import timedelta
from django.utils import timezone

def reconcile_stale():
    cutoff = timezone.now() - timedelta(minutes=15)
    for ref in (PaymentAttempt.objects
                .filter(status__in=[S.PENDING, S.UNKNOWN], provider_id__isnull=False,
                        updated_at__lt=cutoff)
                .values_list("reference", flat=True)[:200]):
        services.refresh_from_provider(ref)
```

An `UNKNOWN` attempt without `provider_id` (a timeout on create) cannot be
fetched. For Flitt, the provider id equals the reference, so it can be set and
fetched. For BOG, re-call `create_payment` with the **same** `idempotency_key`
to recover the original order. For TBC, reconcile manually.

## tests/test_callbacks.py: mocked HTTP, no network

```python
import json
import requests
import pytest
from decimal import Decimal
from geopayment.core import HTTPClient
from geopayment.providers.flitt import FlittPaymentsClient, FlittPaymentsConfig, sign
from payments.gateways.flitt import FlittGateway
from payments import services
from payments.models import PaymentAttempt


class FakeSession:                      # same idea as geopayment's tests/fakes.py
    def __init__(self, responses): self.responses, self.calls = responses, []
    def request(self, method, url, **kw):
        self.calls.append((method, url)); return self.responses[(method, url.split("flitt.com")[1])]
    def close(self): pass


def response(body):
    r = requests.Response(); r.status_code = 200; r._content = json.dumps(body).encode(); return r


@pytest.fixture
def gateway(monkeypatch):
    status = response({"response": {"response_status": "success", "order_id": "ref-1",
                                    "order_status": "approved", "amount": "2500", "currency": "GEL"}})
    session = FakeSession({("POST", "/api/status/order_id"): status})
    cfg = FlittPaymentsConfig.test_mode()
    gw = FlittGateway(FlittPaymentsClient(cfg, http=HTTPClient(cfg.base_url, session=session)))
    monkeypatch.setattr(services, "get_gateway", lambda name: gw)
    return gw


def signed_body(**fields):
    params = {"merchant_id": 1549901, "order_id": "ref-1", "order_status": "approved",
              "amount": "2500", "currency": "GEL", **fields}
    params["signature"] = sign("test", params)
    return json.dumps(params).encode()


@pytest.mark.django_db(transaction=True)
def test_paid_once_and_duplicate_is_200(gateway, order):   # `order`: your project's fixture
    PaymentAttempt.objects.create(order=order, provider="flitt", reference="ref-1",
                                  provider_id="ref-1", amount=Decimal("25.00"), status="pending")
    body = signed_body()
    assert services.process_callback("flitt", body, {}) == 200
    assert services.process_callback("flitt", body, {}) == 200          # duplicate
    assert PaymentAttempt.objects.get(reference="ref-1").status == "paid"


@pytest.mark.django_db
def test_bad_signature_is_400(gateway):
    body = json.loads(signed_body()); body["amount"] = "1"
    assert services.process_callback("flitt", json.dumps(body).encode(), {}) == 400
```

These tests prove the wiring only. Before going live, run the flow against
the provider sandbox (Flitt `test_mode()`, `BOGPaymentsConfig.sandbox`).
