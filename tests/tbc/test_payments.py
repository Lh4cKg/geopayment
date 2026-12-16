import json
from decimal import Decimal

import pytest
import requests

from geopayment.core import (
    InMemoryCallbackStore,
    PaymentStatus,
    Secret,
)
from geopayment.core.exceptions import (
    APIError,
    AuthenticationError,
    ConfigurationError,
    DuplicateCallbackError,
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
from geopayment.providers.tbc import (
    TBCPaymentMethod,
    TBCPaymentsClient,
    TBCPaymentsConfig,
)
from geopayment.providers.tbc.payments import map_payment_status
from tests.fakes import make_response as R

TOKEN = R(200, {"access_token": "tok-1", "token_type": "Bearer", "expires_in": 86400})
P = "/v1/tpay/payments"
CREATED = {
    "payId": "tpay-1",
    "status": "Created",
    "currency": "GEL",
    "amount": 12.5,
    "links": [
        {
            "uri": "https://api.tbcbank.ge/v1/tpay/payments/tpay-1",
            "method": "GET",
            "rel": "self",
        },
        {
            "uri": "https://tpay.tbcbank.ge/checkout/choose-payment-method/tpay-1",
            "method": "REDIRECT",
            "rel": "approval_url",
        },
    ],
    "httpStatusCode": 200,
}


@pytest.fixture
def provider(session, http):
    session.add("POST", "/v1/tpay/access-token", TOKEN)
    cfg = TBCPaymentsConfig(
        api_key=Secret("APIKEY"), client_id="cid", client_secret=Secret("CSECRET")
    )
    return TBCPaymentsClient(cfg, http=http)


def create(provider, **kw):
    args = dict(
        amount=Decimal("12.50"),
        currency="GEL",
        return_url="https://shop.example/return",
    )
    args.update(kw)
    return provider.create_payment(**args)


# --- config / secrets ------------------------------------------------------


def test_config_hides_secrets_and_requires_https():
    cfg = TBCPaymentsConfig(api_key="APIKEY", client_id="cid", client_secret="CSECRET")
    assert "APIKEY" not in repr(cfg) and "CSECRET" not in repr(cfg)
    with pytest.raises(ConfigurationError):
        TBCPaymentsConfig(api_key="", client_id="c", client_secret="s")
    with pytest.raises(ConfigurationError):
        TBCPaymentsConfig(
            api_key="a",
            client_id="c",
            client_secret="s",
            base_url="http://api.tbcbank.ge",
        )


def test_from_env(monkeypatch):
    monkeypatch.setenv("TBC_API_KEY", "k")
    monkeypatch.setenv("TBC_CLIENT_ID", "i")
    monkeypatch.setenv("TBC_CLIENT_SECRET", "s")
    assert TBCPaymentsConfig.from_env().client_id == "i"
    monkeypatch.delenv("TBC_API_KEY")
    with pytest.raises(ConfigurationError):
        TBCPaymentsConfig.from_env()


def test_capabilities(provider):
    assert isinstance(provider, SupportsCardPayments)
    assert isinstance(provider, SupportsRefunds)
    assert isinstance(provider, SupportsCancellation)
    assert isinstance(provider, SupportsPreAuthorization)
    assert isinstance(provider, SupportsCallbacks)
    assert not isinstance(provider, SupportsInstallments)  # separate API


# --- create ---------------------------------------------------------------


def test_create_payment_success(provider, session):
    session.add("POST", P, R(200, CREATED))
    pay = create(
        provider,
        callback_url="https://shop.example/cb",
        methods=[5, 9],
        merchant_payment_id="M1",
        description="Order 1",
        language="en",
    )
    assert pay.id == "tpay-1" and pay.status is PaymentStatus.CREATED
    assert pay.amount == Decimal("12.5")
    assert pay.checkout_url.endswith("/tpay-1")
    assert pay.raw["payId"] == "tpay-1"

    method, path, kw = session.calls_to("POST", P)[0]
    assert kw["json"] == {
        "amount": {"currency": "GEL", "total": 12.5},
        "returnurl": "https://shop.example/return",
        "preAuth": False,
        "callbackUrl": "https://shop.example/cb",
        "description": "Order 1",
        "methods": [5, 9],
        "language": "EN",
        "merchantPaymentId": "M1",
    }
    assert kw["headers"]["apikey"] == "APIKEY"
    assert kw["headers"]["Authorization"] == "Bearer tok-1"
    assert kw["timeout"] and kw["allow_redirects"] is False


def test_token_requested_as_form_with_apikey(provider, session):
    session.add("POST", P, R(200, CREATED))
    create(provider)
    _, _, kw = session.calls_to("POST", "/v1/tpay/access-token")[0]
    assert kw["data"] == {"client_id": "cid", "client_secret": "CSECRET"}
    assert kw["headers"]["apikey"] == "APIKEY"


def test_token_is_cached(provider, session):
    session.add("POST", P, R(200, CREATED))
    create(provider)
    create(provider)
    assert len(session.calls_to("POST", "/v1/tpay/access-token")) == 1


@pytest.mark.parametrize(
    "kw",
    [
        dict(amount=0),
        dict(amount=-1),
        dict(amount="1.005"),
        dict(currency="JPY"),
        dict(return_url="http://insecure"),
        dict(return_url=""),
        dict(extra="x" * 26),
        dict(extra2="é"),
        dict(description="d" * 31),
        dict(methods=[5, 5]),
        dict(methods=[99]),
        dict(methods=[8], currency="USD"),
        dict(save_card_to_date="1330"),
        dict(language="de"),
        dict(save_card=True, methods=[9]),
    ],
)
def test_create_validation_makes_no_request(provider, session, kw):
    with pytest.raises(ValidationError):
        create(provider, **kw)
    assert session.calls == []


def test_create_failure_has_code_and_redacted_body(provider, session):
    session.add(
        "POST",
        P,
        R(
            400,
            {
                "title": "",
                "status": "400",
                "resultCode": "decline_general",
                "client_secret": "leak",
            },
        ),
    )
    with pytest.raises(APIError) as ei:
        create(provider)
    assert ei.value.code == "decline_general"
    assert ei.value.body["client_secret"] == "***"
    assert "leak" not in str(ei.value)


def test_error_inside_200_envelope(provider, session):
    session.add("POST", P, R(200, {"httpStatusCode": 400, "developerMessage": "bad"}))
    with pytest.raises(APIError):
        create(provider)


def test_save_card_options(provider, session):
    session.add("POST", P, R(200, CREATED))
    create(provider, save_card=True, save_card_to_date="1230")
    body = session.calls_to("POST", P)[0][2]["json"]
    assert body["saveCard"] is True and body["saveCardToDate"] == "1230"


def test_card_registration_zero_amount(provider, session):
    session.add("POST", P, R(200, CREATED))
    provider.create_card_registration(
        currency="GEL", return_url="https://shop.example/r"
    )
    body = session.calls_to("POST", P)[0][2]["json"]
    assert body["amount"]["total"] == 0 and body["saveCard"] is True


# --- auth failures --------------------------------------------------------


def test_invalid_credentials(session, http):
    session.add(
        "POST",
        "/v1/tpay/access-token",
        R(400, {"systemCode": "tpay-access-token.400.001"}),
    )
    p = TBCPaymentsClient(
        TBCPaymentsConfig(api_key="k", client_id="bad", client_secret="bad"), http=http
    )
    with pytest.raises(AuthenticationError):
        create(p)


def test_invalid_api_key_401(session, http):
    session.add("POST", "/v1/tpay/access-token", R(401, {"title": "Invalid Api Key"}))
    p = TBCPaymentsClient(
        TBCPaymentsConfig(api_key="k", client_id="c", client_secret="s"), http=http
    )
    with pytest.raises(AuthenticationError):
        create(p)


def test_expired_token_refreshed_once(provider, session):
    session.add(
        "POST",
        "/v1/tpay/access-token",
        TOKEN,
        R(200, {"access_token": "tok-2", "expires_in": 86400}),
    )
    session.add("POST", P, R(401, {"title": "expired"}), R(200, CREATED))
    pay = create(provider)
    assert pay.id == "tpay-1"
    auths = [c[2]["headers"]["Authorization"] for c in session.calls_to("POST", P)]
    assert auths == ["Bearer tok-1", "Bearer tok-2"]


def test_persistent_401_not_retried_forever(provider, session):
    session.add("POST", P, R(401, {}))
    with pytest.raises(AuthenticationError):
        create(provider)
    assert len(session.calls_to("POST", P)) == 2


# --- network --------------------------------------------------------------


def test_timeout_on_create_is_not_retried(provider, session):
    session.add("POST", P, requests.exceptions.ReadTimeout())
    with pytest.raises(TimeoutError_):
        create(provider)
    assert len(session.calls_to("POST", P)) == 1


def test_network_error(provider, session):
    session.add("POST", P, requests.exceptions.ConnectionError("dns"))
    with pytest.raises(TransportError):
        create(provider)


# --- get / statuses -------------------------------------------------------


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("Created", PaymentStatus.CREATED),
        ("Processing", PaymentStatus.PENDING),
        ("Succeeded", PaymentStatus.SUCCEEDED),
        ("Failed", PaymentStatus.FAILED),
        ("Expired", PaymentStatus.EXPIRED),
        ("WaitingConfirm", PaymentStatus.AUTHORIZED),
        ("CancelPaymentProcessing", PaymentStatus.PENDING),
        ("PaymentCompletionProcessing", PaymentStatus.PENDING),
        ("Returned", PaymentStatus.REFUNDED),
        ("PartialReturned", PaymentStatus.PARTIALLY_REFUNDED),
        ("Surprise", PaymentStatus.UNKNOWN),
        (None, PaymentStatus.UNKNOWN),
    ],
)
def test_status_mapping(raw, expected):
    assert map_payment_status(raw) is expected


def test_get_payment_succeeded_and_failed(provider, session):
    session.add(
        "GET",
        f"{P}/ok",
        R(
            200,
            {
                "payId": "ok",
                "status": "Succeeded",
                "amount": 3000,
                "currency": "GEL",
                "paymentMethod": 5,
                "links": None,
            },
        ),
    )
    session.add("GET", f"{P}/bad", R(200, {"payId": "bad", "status": "Failed"}))
    assert provider.get_payment("ok").status is PaymentStatus.SUCCEEDED
    assert provider.get_payment("ok").raw["paymentMethod"] == 5
    assert provider.get_payment("bad").status is PaymentStatus.FAILED


def test_get_payment_rejects_path_injection(provider):
    for bad in ("../x", "a/b", "", "a b"):
        with pytest.raises(ValidationError):
            provider.get_payment(bad)


def test_get_payment_retries_safe_get_only(session):
    from geopayment.core import HTTPClient

    http = HTTPClient("https://api.tbcbank.ge", session=session, max_retries=1)
    session.add("POST", "/v1/tpay/access-token", TOKEN)
    session.add(
        "GET",
        f"{P}/p1",
        requests.exceptions.ConnectionError(),
        R(200, {"payId": "p1", "status": "Succeeded"}),
    )
    p = TBCPaymentsClient(
        TBCPaymentsConfig(api_key="k", client_id="c", client_secret="s"), http=http
    )
    assert p.get_payment("p1").status is PaymentStatus.SUCCEEDED


# --- cancel / refund / capture -------------------------------------------


def test_full_cancel(provider, session):
    session.add("POST", f"{P}/p1/cancel", R(200, None))
    session.add("GET", f"{P}/p1", R(200, {"payId": "p1", "status": "Returned"}))
    pay = provider.cancel_payment("p1")
    assert pay.status is PaymentStatus.REFUNDED
    assert session.calls_to("POST", f"{P}/p1/cancel")[0][2]["json"] == {}


def test_partial_refund(provider, session):
    session.add("POST", f"{P}/p1/cancel", R(200, None))
    session.add("GET", f"{P}/p1", R(200, {"payId": "p1", "status": "PartialReturned"}))
    refund = provider.refund_payment("p1", amount=Decimal("2"))
    assert refund.status is PaymentStatus.PARTIALLY_REFUNDED
    assert refund.amount == Decimal("2.00")
    assert session.calls_to("POST", f"{P}/p1/cancel")[0][2]["json"] == {"amount": 2.0}


def test_refund_invalid_amount(provider, session):
    with pytest.raises(ValidationError):
        provider.refund_payment("p1", amount=Decimal("-1"))
    assert session.calls_to("POST", f"{P}/p1/cancel") == []


def test_refund_rejected_by_bank(provider, session):
    session.add("POST", f"{P}/p1/cancel", R(400, {"resultCode": "decline_general"}))
    with pytest.raises(APIError) as ei:
        provider.refund_payment("p1")
    assert ei.value.code == "decline_general"


def test_capture_preauth(provider, session):
    session.add(
        "POST",
        f"{P}/p1/completion",
        R(
            200,
            {
                "status": "Succeeded",
                "amount": 10,
                "confirmedAmount": 0.1,
                "httpStatusCode": 200,
            },
        ),
    )
    pay = provider.capture_payment("p1", amount=Decimal("0.10"))
    assert pay.id == "p1" and pay.status is PaymentStatus.SUCCEEDED
    assert session.calls_to("POST", f"{P}/p1/completion")[0][2]["json"] == {
        "amount": 0.1
    }


def test_preauth_flag_sent(provider, session):
    session.add("POST", P, R(200, dict(CREATED, preAuth=True)))
    create(provider, pre_auth=True)
    assert session.calls_to("POST", P)[0][2]["json"]["preAuth"] is True


# --- recurring ------------------------------------------------------------


def test_pay_with_saved_card(provider, session):
    session.add(
        "POST",
        f"{P}/execution",
        R(200, {"payId": "r1", "status": "Succeeded", "currency": "GEL", "amount": 1}),
    )
    pay = provider.pay_with_saved_card(
        rec_id="REC123",
        amount="1.00",
        currency="GEL",
        merchant_initiated=True,
        merchant_payment_id="M9",
    )
    assert pay.status is PaymentStatus.SUCCEEDED
    assert session.calls_to("POST", f"{P}/execution")[0][2]["json"] == {
        "money": {"amount": 1.0, "currency": "GEL"},
        "recId": "REC123",
        "preAuth": False,
        "initiator": "merchant",
        "merchantPaymentId": "M9",
    }


def test_delete_saved_card(provider, session):
    session.add("POST", f"{P}/REC123/delete", R(200, None))
    provider.delete_saved_card("REC123")
    assert session.calls_to("POST", f"{P}/REC123/delete")


# --- callbacks ------------------------------------------------------------

BODY = json.dumps({"PaymentId": "p1"})


def test_parse_callback(provider):
    ev = provider.parse_callback(BODY, {})
    assert ev.resource_id == "p1" and ev.provider == "tbc"
    assert provider.parse_callback(BODY.encode(), {}).resource_id == "p1"


@pytest.mark.parametrize(
    "body", ["", "nope", "[]", "{}", '{"PaymentId": 5}', '{"PaymentId": "../x"}']
)
def test_parse_callback_invalid(provider, body):
    with pytest.raises(ValidationError):
        provider.parse_callback(body, {})


def test_handle_callback_trusts_api_not_body(provider, session):
    """A forged 'PaymentId' for an unpaid payment must not look paid."""
    session.add("GET", f"{P}/p1", R(200, {"payId": "p1", "status": "Failed"}))
    pay = provider.handle_callback(BODY, {})
    assert pay.status is PaymentStatus.FAILED
    assert len(session.calls_to("GET", f"{P}/p1")) == 1


def test_duplicate_callback_rejected(provider, session):
    session.add("GET", f"{P}/p1", R(200, {"payId": "p1", "status": "Succeeded"}))
    store = InMemoryCallbackStore()
    assert (
        provider.handle_callback(BODY, {}, store=store).status
        is PaymentStatus.SUCCEEDED
    )
    with pytest.raises(DuplicateCallbackError):
        provider.handle_callback(BODY, {}, store=store)


def test_failed_fetch_does_not_burn_callback(provider, session):
    store = InMemoryCallbackStore()
    session.add(
        "GET",
        f"{P}/p1",
        requests.exceptions.ConnectionError(),
        R(200, {"payId": "p1", "status": "Succeeded"}),
    )
    with pytest.raises(TransportError):
        provider.handle_callback(BODY, {}, store=store)
    assert (
        provider.handle_callback(BODY, {}, store=store).status
        is PaymentStatus.SUCCEEDED
    )


def test_non_final_callback_not_recorded(provider, session):
    session.add(
        "GET",
        f"{P}/p1",
        R(200, {"payId": "p1", "status": "Processing"}),
        R(200, {"payId": "p1", "status": "Succeeded"}),
    )
    store = InMemoryCallbackStore()
    provider.handle_callback(BODY, {}, store=store)
    provider.handle_callback(BODY, {}, store=store)


def test_payment_methods_constants():
    assert TBCPaymentMethod.CARD == 5 and 14 in TBCPaymentMethod.ALL
