from decimal import Decimal

import pytest
import requests

from geopayment.core import HTTPClient, InstallmentStatus, Secret
from geopayment.core.exceptions import (
    APIError,
    AuthenticationError,
    ConfigurationError,
    TimeoutError_,
    ValidationError,
)
from geopayment.core.interfaces import SupportsCallbacks, SupportsInstallments
from geopayment.providers.tbc import (
    TBCInstallmentProduct,
    TBCInstallmentsClient,
    TBCInstallmentsConfig,
)
from geopayment.providers.tbc.installments import map_installment_status
from tests.fakes import make_response as R

SID = "289838bb-f41f-40c2-b9c9-151407acbbbf"
A = "/v1/online-installments/applications"
M = "/v1/online-installments/merchant/applications"
TOKEN = R(
    200,
    {
        "access_token": "inst-tok",
        "token_type": "BearerToken",
        "scope": "online_installments",
        "expires_in": 7775999000,
    },
)


@pytest.fixture
def client(session):
    session.add("POST", "/oauth/token", TOKEN)
    http = HTTPClient("https://test-api.tbcbank.ge", session=session)
    cfg = TBCInstallmentsConfig(
        api_key=Secret("KEY"),
        api_secret=Secret("SEC"),
        merchant_key="MK",
        campaign_id="1",
    )
    return TBCInstallmentsClient(cfg, http=http)


def test_config_defaults_to_sandbox_and_hides_secrets():
    cfg = TBCInstallmentsConfig(api_key="KEY", api_secret="SEC", merchant_key="MK")
    assert "test-api" in cfg.base_url
    assert "KEY" not in repr(cfg) and "SEC" not in repr(cfg)
    with pytest.raises(ConfigurationError):
        TBCInstallmentsConfig(api_key="k", api_secret="s", merchant_key="")


def test_capabilities_no_callbacks(client):
    assert isinstance(client, SupportsInstallments)
    assert not isinstance(client, SupportsCallbacks)


def test_auth_uses_basic_and_scope(client, session):
    session.add("GET", f"{A}/{SID}/status", R(200, {"statusId": 0}))
    client.get_installment(SID)
    _, _, kw = session.calls_to("POST", "/oauth/token")[0]
    import base64

    assert (
        kw["headers"]["Authorization"]
        == "Basic " + base64.b64encode(b"KEY:SEC").decode()
    )
    assert kw["data"] == {
        "grant_type": "client_credentials",
        "scope": "online_installments",
    }


def test_create_success(client, session):
    session.add(
        "POST",
        A,
        R(
            201,
            {"sessionId": SID},
            {
                "location": "https://tbcinstallmenttst.tbcbank.ge/Installment/"
                f"InitializeNewLoan?sessionId={SID}"
            },
        ),
    )
    inst = client.create_installment(
        products=[
            TBCInstallmentProduct(price="100.00", quantity=1, name="A"),
            {"price": Decimal("50.33"), "quantity": 2},
        ],
        invoice_id="123",
    )
    assert inst.id == SID and inst.checkout_url.endswith(SID)
    assert inst.status is InstallmentStatus.CREATED
    assert inst.amount == Decimal("150.33")
    body = session.calls_to("POST", A)[0][2]["json"]
    assert body == {
        "merchantKey": "MK",
        "priceTotal": 150.33,
        "campaignId": "1",
        "invoiceId": "123",
        "products": [
            {"price": 100.0, "quantity": 1, "name": "A"},
            {"price": 50.33, "quantity": 2},
        ],
    }
    assert (
        session.calls_to("POST", A)[0][2]["headers"]["Authorization"]
        == "Bearer inst-tok"
    )


def test_explicit_price_total(client, session):
    session.add("POST", A, R(201, {"sessionId": SID}, {"location": "https://x"}))
    client.create_installment(
        products=[{"price": "10", "quantity": 3}], price_total="30.00"
    )
    assert session.calls_to("POST", A)[0][2]["json"]["priceTotal"] == 30.0


@pytest.mark.parametrize(
    "products",
    [
        [],
        [{"price": 0, "quantity": 1}],
        [{"price": "-1", "quantity": 1}],
        [{"price": "1.005", "quantity": 1}],
        [{"price": "1", "quantity": 0}],
        [{"price": "1", "quantity": True}],
        [{"price": "1", "quantity": 1.5}],
    ],
)
def test_create_validation(client, session, products):
    with pytest.raises(ValidationError):
        client.create_installment(products=products)
    assert session.calls == []


def test_create_without_location_is_error(client, session):
    session.add("POST", A, R(201, {"sessionId": SID}))
    with pytest.raises(APIError):
        client.create_installment(products=[{"price": "1", "quantity": 1}])


def test_create_api_error(client, session):
    session.add(
        "POST", A, R(400, {"code": "online-installments.400.001", "systemMessage": "x"})
    )
    with pytest.raises(APIError) as ei:
        client.create_installment(products=[{"price": "1", "quantity": 1}])
    assert ei.value.code == "online-installments.400.001"


def test_create_timeout_not_retried(client, session):
    session.add("POST", A, requests.exceptions.ReadTimeout())
    with pytest.raises(TimeoutError_):
        client.create_installment(products=[{"price": "1", "quantity": 1}])
    assert len(session.calls_to("POST", A)) == 1


def test_invalid_credentials(session):
    session.add("POST", "/oauth/token", R(401, {"fault": "Invalid"}))
    http = HTTPClient("https://test-api.tbcbank.ge", session=session)
    c = TBCInstallmentsClient(
        TBCInstallmentsConfig(api_key="k", api_secret="s", merchant_key="m"), http=http
    )
    with pytest.raises(AuthenticationError):
        c.get_installment(SID)


@pytest.mark.parametrize("sid", ["", "abc", "../x", None])
def test_session_id_validated(client, sid):
    with pytest.raises(ValidationError):
        client.get_installment(sid)


def test_get_status_uses_get_with_merchant_key(client, session):
    session.add(
        "GET",
        f"{A}/{SID}/status",
        R(
            200,
            {
                "amount": 150.33,
                "contributionAmount": None,
                "statusId": 8,
                "description": "Disbursed",
            },
        ),
    )
    inst = client.get_installment(SID)
    assert inst.status is InstallmentStatus.CONFIRMED
    assert inst.amount == Decimal("150.33") and inst.provider_status == "8"
    assert session.calls_to("GET", f"{A}/{SID}/status")[0][2]["json"] == {
        "merchantKey": "MK"
    }


@pytest.mark.parametrize(
    "sid,expected",
    [
        (0, InstallmentStatus.PENDING),
        (1, InstallmentStatus.PENDING),
        (2, InstallmentStatus.PENDING),
        (3, InstallmentStatus.EXPIRED),
        (4, InstallmentStatus.CANCELLED),
        (5, InstallmentStatus.APPROVED),
        (6, InstallmentStatus.REJECTED),
        (7, InstallmentStatus.CANCELLED),
        (8, InstallmentStatus.CONFIRMED),
        (9, InstallmentStatus.PENDING),
        (10, InstallmentStatus.PENDING),
        (11, InstallmentStatus.PENDING),
        (12, InstallmentStatus.PENDING),
        (13, InstallmentStatus.REJECTED),
        (99, InstallmentStatus.UNKNOWN),
        (None, InstallmentStatus.UNKNOWN),
        ("x", InstallmentStatus.UNKNOWN),
    ],
)
def test_status_mapping(sid, expected):
    assert map_installment_status(sid) is expected


def test_pending_disbursement_is_not_final_success():
    assert not map_installment_status(9).is_final


def test_confirm_and_cancel(client, session):
    session.add("POST", f"{A}/{SID}/confirm", R(200, {"id": None}))
    session.add("POST", f"{A}/{SID}/cancel", R(200, {"id": None}))
    client.confirm_installment(SID)
    client.cancel_installment(SID)
    for op in ("confirm", "cancel"):
        assert session.calls_to("POST", f"{A}/{SID}/{op}")[0][2]["json"] == {
            "merchantKey": "MK"
        }


def test_confirm_unknown_session(client, session):
    session.add(
        "POST",
        f"{A}/{SID}/confirm",
        R(
            401,
            {"title": "Active installment with sessionId not exists", "code": "001"},
        ),
    )
    session.add("POST", "/oauth/token", TOKEN)
    with pytest.raises(AuthenticationError) as ei:
        client.confirm_installment(SID)
    assert ei.value.status_code == 401


def test_status_changes_and_sync(client, session):
    session.add(
        "GET",
        f"{M}/status-changes",
        R(
            200,
            {
                "synchronizationRequestId": "sync-1",
                "totalCount": 2,
                "statusChanges": [
                    {"sessionId": SID, "statusId": 5, "amount": 10.5},
                    {"sessionId": "other", "statusId": 6},
                ],
            },
        ),
    )
    session.add("POST", f"{M}/status-changes-sync", R(200, None))
    res = client.list_status_changes(take=10)
    assert res["synchronization_request_id"] == "sync-1"
    assert [c.status for c in res["changes"]] == [
        InstallmentStatus.APPROVED,
        InstallmentStatus.REJECTED,
    ]
    assert session.calls_to("GET", f"{M}/status-changes")[0][2]["json"] == {
        "merchantKey": "MK",
        "take": 10,
    }
    client.sync_status_changes("sync-1")
    assert session.calls_to("POST", f"{M}/status-changes-sync")[0][2]["json"] == {
        "merchantKey": "MK",
        "synchronizationRequestId": "sync-1",
    }


def test_sync_without_id_omits_field(client, session):
    session.add("POST", f"{M}/status-changes-sync", R(200, None))
    client.sync_status_changes()
    assert session.calls_to("POST", f"{M}/status-changes-sync")[0][2]["json"] == {
        "merchantKey": "MK"
    }


def test_invalid_take(client):
    with pytest.raises(ValidationError):
        client.list_status_changes(take=0)
