import base64
import json
import uuid
from decimal import Decimal

import pytest
import requests
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from geopayment.core import (
    HTTPClient,
    InMemoryCallbackStore,
    InstallmentStatus,
    PaymentStatus,
    Secret,
)
from geopayment.core.exceptions import (
    APIError,
    AuthenticationError,
    ConfigurationError,
    DuplicateCallbackError,
    SignatureVerificationError,
    TimeoutError_,
    TransportError,
    ValidationError,
)
from geopayment.core.interfaces import (
    SupportsCallbacks,
    SupportsCancellation,
    SupportsCardPayments,
    SupportsInstallments,
    SupportsPreAuthorization,
    SupportsRefunds,
)
from geopayment.providers.bog import BOGPaymentsClient, BOGPaymentsConfig
from geopayment.providers.bog.payments import (
    map_installment_status,
    map_payment_status,
)
from geopayment.providers.bog.signature import (
    BOG_CALLBACK_PUBLIC_KEY,
    verify_callback_signature,
)
from tests.fakes import make_response as R

TOKEN = R(200, {"access_token": "jwt-1", "token_type": "Bearer", "expires_in": 3600})
ORDERS = "/payments/v1/ecommerce/orders"
OID = "a767a276-cddd-43ec-9db3-9f9b39eee02d"
CREATED = {
    "id": OID,
    "_links": {
        "details": {"href": f"https://api.bog.ge/payments/v1/receipt/{OID}"},
        "redirect": {"href": f"https://payment.bog.ge/?order_id={OID}"},
    },
}
CB = "https://shop.example/callback"

_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PUB = (
    _KEY.public_key()
    .public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    .decode()
)


def sign(body: bytes, key=_KEY) -> str:
    return base64.b64encode(
        key.sign(body, padding.PKCS1v15(), hashes.SHA256())
    ).decode()


@pytest.fixture
def bog(session):
    session.add("POST", "/auth/realms/bog/protocol/openid-connect/token", TOKEN)
    cfg = BOGPaymentsConfig(
        client_id="cid", client_secret=Secret("CSECRET"), callback_public_key=PUB
    )
    return BOGPaymentsClient(
        cfg, http=HTTPClient("https://api.bog.ge", session=session)
    )


def create(bog, **kw):
    args = dict(amount=Decimal("10.50"), callback_url=CB, external_order_id="ORD1")
    args.update(kw)
    return bog.create_payment(**args)


def body_of(session, path=ORDERS, method="POST"):
    return session.calls_to(method, path)[0][2]["json"]


# --- config ---------------------------------------------------------------


def test_config_secret_hidden_and_sandbox():
    cfg = BOGPaymentsConfig.sandbox("cid", "CSECRET")
    assert "CSECRET" not in repr(cfg)
    assert "sandbox" in cfg.base_url and "sandbox" in cfg.auth_url
    with pytest.raises(ConfigurationError):
        BOGPaymentsConfig(client_id="", client_secret="x")
    with pytest.raises(ConfigurationError):
        BOGPaymentsConfig(
            client_id="c", client_secret="x", base_url="http://api.bog.ge"
        )


def test_from_env(monkeypatch):
    monkeypatch.setenv("BOG_CLIENT_ID", "i")
    monkeypatch.setenv("BOG_CLIENT_SECRET", "s")
    assert BOGPaymentsConfig.from_env().client_id == "i"
    monkeypatch.delenv("BOG_CLIENT_SECRET")
    with pytest.raises(ConfigurationError):
        BOGPaymentsConfig.from_env()


def test_capabilities(bog):
    assert isinstance(bog, SupportsCardPayments)
    assert isinstance(bog, SupportsRefunds)
    assert isinstance(bog, SupportsPreAuthorization)
    assert isinstance(bog, SupportsInstallments)
    assert isinstance(bog, SupportsCallbacks)
    assert not isinstance(bog, SupportsCancellation)  # no such BOG API


# --- auth -----------------------------------------------------------------


def test_token_request_basic_form(bog, session):
    session.add("POST", ORDERS, R(200, CREATED))
    create(bog)
    _, _, kw = session.calls_to(
        "POST", "/auth/realms/bog/protocol/openid-connect/token"
    )[0]
    assert (
        kw["headers"]["Authorization"]
        == "Basic " + base64.b64encode(b"cid:CSECRET").decode()
    )
    assert kw["data"] == {"grant_type": "client_credentials"}
    assert (
        session.calls_to("POST", ORDERS)[0][2]["headers"]["Authorization"]
        == "Bearer jwt-1"
    )


def test_bad_credentials(session):
    session.add(
        "POST",
        "/auth/realms/bog/protocol/openid-connect/token",
        R(401, {"error": "unauthorized_client"}),
    )
    p = BOGPaymentsClient(
        BOGPaymentsConfig(client_id="c", client_secret="bad"),
        http=HTTPClient("https://api.bog.ge", session=session),
    )
    with pytest.raises(AuthenticationError):
        create(p)


def test_implausible_expires_in_does_not_cache_forever(session):
    session.add(
        "POST",
        "/auth/realms/bog/protocol/openid-connect/token",
        R(200, {"access_token": "t", "expires_in": 1634719923245}),
    )
    p = BOGPaymentsClient(
        BOGPaymentsConfig(client_id="c", client_secret="s"),
        http=HTTPClient("https://api.bog.ge", session=session),
    )
    assert p._fetch_token() == ("t", 300.0)


def test_401_refreshes_token_once(bog, session):
    session.add(
        "POST",
        "/auth/realms/bog/protocol/openid-connect/token",
        TOKEN,
        R(200, {"access_token": "jwt-2", "expires_in": 3600}),
    )
    session.add("POST", ORDERS, R(401, {}), R(200, CREATED))
    assert create(bog).id == OID
    auths = [c[2]["headers"]["Authorization"] for c in session.calls_to("POST", ORDERS)]
    assert auths == ["Bearer jwt-1", "Bearer jwt-2"]
    keys = {
        c[2]["headers"]["Idempotency-Key"] for c in session.calls_to("POST", ORDERS)
    }
    assert len(keys) == 1  # same key on the retry -> no duplicate order


# --- create ---------------------------------------------------------------


def test_create_payment(bog, session):
    session.add("POST", ORDERS, R(200, CREATED))
    pay = create(
        bog,
        redirect_urls={"success": "https://s/ok", "fail": "https://s/no"},
        language="en",
        theme="dark",
        ttl=30,
        buyer={"full_name": "A B"},
    )
    assert pay.id == OID and pay.status is PaymentStatus.CREATED
    assert pay.checkout_url == f"https://payment.bog.ge/?order_id={OID}"
    assert pay.amount == Decimal("10.50") and pay.raw["id"] == OID
    body = body_of(session)
    assert body == {
        "callback_url": CB,
        "external_order_id": "ORD1",
        "purchase_units": {
            "currency": "GEL",
            "total_amount": 10.5,
            "basket": [{"product_id": "ORD1", "quantity": 1, "unit_price": 10.5}],
        },
        "redirect_urls": {"success": "https://s/ok", "fail": "https://s/no"},
        "ttl": 30,
        "buyer": {"full_name": "A B"},
    }
    h = session.calls_to("POST", ORDERS)[0][2]["headers"]
    assert h["Accept-Language"] == "en" and h["Theme"] == "dark"
    uuid.UUID(h["Idempotency-Key"])


def test_explicit_basket_methods_config_passthrough(bog, session):
    session.add("POST", ORDERS, R(200, CREATED))
    split = {"split": {"split_payments": [{"iban": "GE00", "amount": 1}]}}
    create(
        bog,
        amount="20",
        basket=[{"product_id": "p1", "quantity": 2, "unit_price": "10.00"}],
        payment_methods=["card", "apple_pay"],
        config=split,
        delivery_amount="2.00",
        total_discount_amount="1.00",
    )
    body = body_of(session)
    assert body["purchase_units"]["basket"] == [
        {"product_id": "p1", "quantity": 2, "unit_price": 10.0}
    ]
    assert body["purchase_units"]["delivery"] == {"amount": 2.0}
    assert body["purchase_units"]["total_discount_amount"] == 1.0
    assert body["payment_method"] == ["card", "apple_pay"]
    assert body["config"] == split


def test_preauth_sets_manual_capture(bog, session):
    session.add("POST", ORDERS, R(200, CREATED))
    create(bog, pre_auth=True)
    assert body_of(session)["capture"] == "manual"


def test_save_card_field(bog, session):
    session.add("POST", ORDERS, R(200, CREATED))
    create(bog, save_card="recurrent")
    assert body_of(session)["save_card"] == "recurrent"


def test_caller_idempotency_key_used(bog, session):
    session.add("POST", ORDERS, R(200, CREATED))
    k = uuid.uuid4()
    create(bog, idempotency_key=k)
    assert session.calls_to("POST", ORDERS)[0][2]["headers"]["Idempotency-Key"] == str(
        k
    )


@pytest.mark.parametrize(
    "kw",
    [
        dict(amount=0),
        dict(amount="1.001"),
        dict(currency="JPY"),
        dict(callback_url="http://x"),
        dict(callback_url=""),
        dict(payment_methods=["paypal"]),
        dict(payment_methods=["card", "card"]),
        dict(pre_auth=True, payment_methods=["bnpl"]),
        dict(ttl=1),
        dict(ttl=1441),
        dict(language="de"),
        dict(theme="red"),
        dict(save_card="x"),
        dict(redirect_urls={"success": "http://x"}),
        dict(redirect_urls={"oops": "https://x"}),
        dict(external_order_id=None, basket=None),
        dict(basket=[{"quantity": 1, "unit_price": 1}]),
        dict(basket=[{"product_id": "a", "quantity": 0, "unit_price": 1}]),
        dict(basket=[{"product_id": "a", "quantity": 1}]),
        dict(basket=[{"product_id": "a", "quantity": 1, "unit_price": -1}]),
        dict(idempotency_key="not-a-uuid"),
    ],
)
def test_create_validation_sends_nothing(bog, session, kw):
    with pytest.raises(ValidationError):
        create(bog, **kw)
    assert session.calls_to("POST", ORDERS) == []


def test_create_api_error_redacted(bog, session):
    session.add("POST", ORDERS, R(400, {"message": "bad", "token": "leak"}))
    with pytest.raises(APIError) as ei:
        create(bog)
    assert ei.value.status_code == 400 and "leak" not in str(ei.value.body)


def test_create_timeout_not_retried(bog, session):
    session.add("POST", ORDERS, requests.exceptions.ReadTimeout())
    with pytest.raises(TimeoutError_):
        create(bog)
    assert len(session.calls_to("POST", ORDERS)) == 1


def test_create_network_error(bog, session):
    session.add("POST", ORDERS, requests.exceptions.ConnectionError())
    with pytest.raises(TransportError):
        create(bog)


def test_create_response_without_id(bog, session):
    session.add("POST", ORDERS, R(200, {"x": 1}))
    with pytest.raises(APIError):
        create(bog)


# --- get / status ---------------------------------------------------------


@pytest.mark.parametrize(
    "key,expected",
    [
        ("created", PaymentStatus.CREATED),
        ("processing", PaymentStatus.PENDING),
        ("completed", PaymentStatus.SUCCEEDED),
        ("rejected", PaymentStatus.FAILED),
        ("refund_requested", PaymentStatus.PENDING),
        ("refunded", PaymentStatus.REFUNDED),
        ("refunded_partially", PaymentStatus.PARTIALLY_REFUNDED),
        ("auth_requested", PaymentStatus.PENDING),
        ("blocked", PaymentStatus.AUTHORIZED),
        ("partial_completed", PaymentStatus.SUCCEEDED),
        ("new_thing", PaymentStatus.UNKNOWN),
        (None, PaymentStatus.UNKNOWN),
    ],
)
def test_payment_status_mapping(key, expected):
    assert map_payment_status(key) is expected


def test_get_payment(bog, session):
    session.add(
        "GET",
        f"/payments/v1/receipt/{OID}",
        R(
            200,
            {
                "order_id": OID,
                "order_status": {"key": "completed"},
                "purchase_units": {
                    "request_amount": "100.5",
                    "transfer_amount": "100.5",
                    "currency_code": "GEL",
                },
                "payment_detail": {"code": "100"},
            },
        ),
    )
    pay = bog.get_payment(OID)
    assert pay.status is PaymentStatus.SUCCEEDED
    assert pay.amount == Decimal("100.5") and pay.currency == "GEL"
    assert pay.raw["payment_detail"]["code"] == "100"


def test_get_payment_rejected_has_reason(bog, session):
    session.add(
        "GET",
        f"/payments/v1/receipt/{OID}",
        R(
            200,
            {
                "order_id": OID,
                "order_status": {"key": "rejected"},
                "reject_reason": "expiration",
            },
        ),
    )
    pay = bog.get_payment(OID)
    assert pay.status is PaymentStatus.FAILED
    assert pay.raw["reject_reason"] == "expiration"


@pytest.mark.parametrize("bad", ["", "../x", "a/b", "a b", None])
def test_order_id_validated(bog, bad):
    with pytest.raises(ValidationError):
        bog.get_payment(bad)


def test_get_payment_non_json(bog, session):
    session.add("GET", f"/payments/v1/receipt/{OID}", R(200, ["x"]))
    with pytest.raises(APIError):
        bog.get_payment(OID)


# --- refunds / pre-auth ---------------------------------------------------


def test_full_refund_sends_no_amount(bog, session):
    p = f"/payments/v1/payment/refund/{OID}"
    session.add(
        "POST",
        p,
        R(200, {"key": "request_received", "message": "ok", "action_id": "act-1"}),
    )
    r = bog.refund_payment(OID)
    assert r.id == "act-1" and r.status is PaymentStatus.PENDING
    assert body_of(session, p) == {}
    assert "Idempotency-Key" in session.calls_to("POST", p)[0][2]["headers"]


def test_partial_refund(bog, session):
    p = f"/payments/v1/payment/refund/{OID}"
    session.add("POST", p, R(200, {"key": "request_received", "action_id": "a"}))
    r = bog.refund_payment(OID, amount="10.50")
    assert r.amount == Decimal("10.50") and body_of(session, p) == {"amount": 10.5}


def test_refund_invalid_amount(bog, session):
    with pytest.raises(ValidationError):
        bog.refund_payment(OID, amount=-5)
    assert session.calls == []


def test_refund_rejected_by_bank(bog, session):
    session.add(
        "POST",
        f"/payments/v1/payment/refund/{OID}",
        R(400, {"message": "Refund amount exceeds"}),
    )
    with pytest.raises(APIError):
        bog.refund_payment(OID, amount=999)


def test_capture_and_reject_preauth(bog, session):
    ap = f"/payments/v1/payment/authorization/approve/{OID}"
    rj = f"/payments/v1/payment/authorization/cancel/{OID}"
    session.add("POST", ap, R(200, {"key": "request_received", "action_id": "a1"}))
    session.add("POST", rj, R(200, {"key": "request_received", "action_id": "a2"}))
    cap = bog.capture_payment(OID, amount="5", description="partial")
    assert cap.status is PaymentStatus.PENDING and cap.id == OID
    assert body_of(session, ap) == {"amount": 5.0, "description": "partial"}
    bog.reject_preauthorization(OID, description="no stock")
    assert body_of(session, rj) == {"description": "no stock"}


# --- saved cards ----------------------------------------------------------


def test_save_card_calls(bog, session):
    session.add("PUT", f"/payments/v1/orders/{OID}/cards", R(202, None))
    session.add("PUT", f"/payments/v1/orders/{OID}/subscriptions", R(202, None))
    session.add("DELETE", f"/payments/v1/charges/card/{OID}", R(202, None))
    bog.save_card_for_recurring(OID)
    bog.save_card_for_subscription(OID)
    bog.delete_saved_card(OID)
    assert len(session.calls_to("DELETE", f"/payments/v1/charges/card/{OID}"))


def test_pay_with_saved_card_and_expired(bog, session):
    p = f"{ORDERS}/{OID}"
    session.add(
        "POST",
        p,
        R(200, {"id": "new-1"}),
        R(400, {"message": "Payment declined because the card has expired"}),
    )
    pay = bog.pay_with_saved_card(OID, amount="5", callback_url=CB)
    assert (
        pay.id == "new-1"
        and body_of(session, p)["purchase_units"]["total_amount"] == 5.0
    )
    with pytest.raises(APIError):
        bog.pay_with_saved_card(OID, amount="5", callback_url=CB)


def test_charge_subscription(bog, session):
    p = f"{ORDERS}/{OID}/subscribe"
    session.add("POST", p, R(200, {"id": "new-2"}))
    assert bog.charge_subscription(OID).id == "new-2"
    assert body_of(session, p) == {}


# --- installments ---------------------------------------------------------


def test_create_installment(bog, session):
    session.add("POST", ORDERS, R(200, CREATED))
    inst = bog.create_installment(
        amount="45", callback_url=CB, months=3, external_order_id="ORD1"
    )
    assert inst.id == OID and inst.checkout_url.startswith("https://payment")
    assert inst.status is InstallmentStatus.CREATED
    body = body_of(session)
    assert body["payment_method"] == ["bog_loan"]
    assert body["config"] == {"loan": {"type": "standard", "month": 3}}
    assert body["purchase_units"]["currency"] == "GEL"


def test_create_bnpl(bog, session):
    session.add("POST", ORDERS, R(200, CREATED))
    bog.create_installment(
        amount="45",
        callback_url=CB,
        months=4,
        loan_type="zero",
        bnpl=True,
        external_order_id="ORD1",
    )
    body = body_of(session)
    assert body["payment_method"] == ["bnpl"]
    assert body["config"]["loan"] == {"type": "zero", "month": 4}


@pytest.mark.parametrize(
    "kw", [dict(months=0), dict(months=True), dict(months="3"), dict(loan_type="")]
)
def test_installment_validation(bog, session, kw):
    args = dict(amount="45", callback_url=CB, months=3, external_order_id="O")
    args.update(kw)
    with pytest.raises(ValidationError):
        bog.create_installment(**args)
    assert session.calls_to("POST", ORDERS) == []


@pytest.mark.parametrize(
    "key,reason,expected",
    [
        ("created", None, InstallmentStatus.CREATED),
        ("processing", None, InstallmentStatus.PENDING),
        ("completed", None, InstallmentStatus.CONFIRMED),
        ("rejected", None, InstallmentStatus.REJECTED),
        ("rejected", "expiration", InstallmentStatus.EXPIRED),
        ("refunded", None, InstallmentStatus.CANCELLED),
        ("???", None, InstallmentStatus.UNKNOWN),
    ],
)
def test_installment_status_mapping(key, reason, expected):
    assert map_installment_status(key, reason) is expected


def test_get_installment(bog, session):
    session.add(
        "GET",
        f"/payments/v1/receipt/{OID}",
        R(
            200,
            {
                "order_id": OID,
                "order_status": {"key": "rejected"},
                "reject_reason": "Client declined",
                "purchase_units": {"request_amount": "45"},
            },
        ),
    )
    inst = bog.get_installment(OID)
    assert inst.status is InstallmentStatus.REJECTED
    assert inst.amount == Decimal("45")


# --- signatures & callbacks ----------------------------------------------


def cb_body(key="completed", action="act-1", oid=OID):
    return json.dumps(
        {
            "event": "order_payment",
            "zoned_request_time": "2022-11-23T18:06:37Z",
            "body": {
                "order_id": oid,
                "order_status": {"key": key},
                "actions": [{"action_id": action, "action": "authorize"}],
            },
        }
    ).encode()


def test_valid_signature_passes():
    body = cb_body()
    verify_callback_signature(body, sign(body), PUB)


def test_published_key_is_valid_rsa_public_key():
    from cryptography.hazmat.primitives.serialization import load_pem_public_key

    assert load_pem_public_key(BOG_CALLBACK_PUBLIC_KEY.encode()).key_size == 2048


def test_tampered_body_rejected():
    body = cb_body()
    sig = sign(body)
    with pytest.raises(SignatureVerificationError):
        verify_callback_signature(body.replace(b"completed", b"rejected"), sig, PUB)


def test_whitespace_change_breaks_signature():
    body = cb_body()
    with pytest.raises(SignatureVerificationError):
        verify_callback_signature(
            json.dumps(json.loads(body), indent=1), sign(body), PUB
        )


def test_wrong_key_rejected():
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    body = cb_body()
    with pytest.raises(SignatureVerificationError):
        verify_callback_signature(body, sign(body, other), PUB)


@pytest.mark.parametrize("sig", [None, "", "!!!not base64!!!", "QUJD"])
def test_bad_signature_values(sig):
    with pytest.raises(SignatureVerificationError):
        verify_callback_signature(cb_body(), sig, PUB)


def test_invalid_public_key():
    with pytest.raises(SignatureVerificationError):
        verify_callback_signature(b"x", "QUJD", "not a key")


def hdr(body, name="Callback-Signature"):
    return {name: sign(body)}


def test_parse_callback_ok_case_insensitive_header(bog):
    body = cb_body()
    ev = bog.parse_callback(body, hdr(body, "callback-signature"))
    assert ev.resource_id == OID and ev.provider == "bog"
    assert ev.event_id == f"bog:{OID}:completed:act-1"


def test_parse_callback_missing_or_invalid_signature(bog):
    body = cb_body()
    with pytest.raises(SignatureVerificationError):
        bog.parse_callback(body, {})
    with pytest.raises(SignatureVerificationError):
        bog.parse_callback(body, {"Callback-Signature": sign(b"other")})


def test_unsigned_body_never_parsed(bog, session):
    with pytest.raises(SignatureVerificationError):
        bog.handle_callback(cb_body(), {})
    assert session.calls == []  # no API call before the signature is OK


@pytest.mark.parametrize("payload", [b"not json", b"[]", b"{}", b'{"body": {}}'])
def test_signed_but_malformed_callback(bog, payload):
    with pytest.raises(ValidationError):
        bog.parse_callback(payload, hdr(payload))


def test_handle_callback_fetches_authoritative_state(bog, session):
    session.add(
        "GET",
        f"/payments/v1/receipt/{OID}",
        R(200, {"order_id": OID, "order_status": {"key": "rejected"}}),
    )
    body = cb_body(key="completed")  # signed callback claims "completed"
    pay = bog.handle_callback(body, hdr(body))
    assert pay.status is PaymentStatus.FAILED  # API wins


def test_handle_callback_without_api(bog, session):
    body = cb_body(key="completed")
    pay = bog.handle_callback(body, hdr(body), verify_with_api=False)
    assert pay.status is PaymentStatus.SUCCEEDED and session.calls == []


def test_duplicate_callback(bog, session):
    session.add(
        "GET",
        f"/payments/v1/receipt/{OID}",
        R(200, {"order_id": OID, "order_status": {"key": "completed"}}),
    )
    store = InMemoryCallbackStore()
    body = cb_body()
    bog.handle_callback(body, hdr(body), store=store)
    with pytest.raises(DuplicateCallbackError):
        bog.handle_callback(body, hdr(body), store=store)


def test_refund_callback_is_distinct_event(bog, session):
    session.add(
        "GET",
        f"/payments/v1/receipt/{OID}",
        R(200, {"order_id": OID, "order_status": {"key": "refunded"}}),
    )
    store = InMemoryCallbackStore()
    paid, refunded = cb_body("completed", "a1"), cb_body("refunded", "a2")
    bog.handle_callback(paid, hdr(paid), store=store)
    bog.handle_callback(refunded, hdr(refunded), store=store)  # not a dup


def test_failed_refetch_does_not_burn_callback(bog, session):
    session.add(
        "GET",
        f"/payments/v1/receipt/{OID}",
        requests.exceptions.ConnectionError(),
        R(200, {"order_id": OID, "order_status": {"key": "completed"}}),
    )
    store = InMemoryCallbackStore()
    body = cb_body()
    with pytest.raises(TransportError):
        bog.handle_callback(body, hdr(body), store=store)
    assert bog.handle_callback(body, hdr(body), store=store)


# -- additions: expected-amount guard, basket total, deterministic keys ------


def _paid(transfer, cur="GEL"):
    return R(
        200,
        {
            "order_id": OID,
            "order_status": {"key": "completed"},
            "purchase_units": {"transfer_amount": transfer, "currency_code": cur},
        },
    )


def test_callback_expected_amount_ok_and_mismatch(bog, session):
    from geopayment.core.exceptions import AmountMismatchError

    body = cb_body()
    session.add("GET", f"/payments/v1/receipt/{OID}", _paid("100.00"))
    bog.handle_callback(body, hdr(body), expected_amount="100", expected_currency="gel")
    session.add("GET", f"/payments/v1/receipt/{OID}", _paid("1.00"))
    store = InMemoryCallbackStore()
    with pytest.raises(AmountMismatchError):
        bog.handle_callback(body, hdr(body), store=store, expected_amount="100")
    # a mismatch must not burn the event id
    assert store.add_if_new(f"bog:{OID}:completed:act-1")


def test_callback_missing_transfer_amount_is_mismatch(bog, session):
    from geopayment.core.exceptions import AmountMismatchError

    body = cb_body()
    session.add(
        "GET",
        f"/payments/v1/receipt/{OID}",
        R(200, {"order_id": OID, "order_status": {"key": "completed"}}),
    )
    with pytest.raises(AmountMismatchError):
        bog.handle_callback(body, hdr(body), expected_amount="100")


def test_validate_basket_total(bog, session):
    session.add(
        "POST",
        "/payments/v1/ecommerce/orders",
        R(200, {"id": OID, "_links": {"redirect": {"href": "https://pay.bog.ge/x"}}}),
    )
    basket = [{"product_id": "a", "quantity": 2, "unit_price": "10.00"}]
    bog.create_payment(
        amount="25",
        delivery_amount="5",
        basket=basket,
        callback_url="https://m/cb",
        validate_basket_total=True,
    )
    with pytest.raises(ValidationError):
        bog.create_payment(
            amount="99",
            basket=basket,
            callback_url="https://m/cb",
            validate_basket_total=True,
        )
    with pytest.raises(ValidationError):  # discounts are not guessed at
        bog.create_payment(
            amount="20",
            basket=basket,
            callback_url="https://m/cb",
            total_discount_amount="1",
            validate_basket_total=True,
        )
