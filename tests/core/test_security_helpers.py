from decimal import Decimal

import pytest

from geopayment.core.exceptions import AmountMismatchError, ValidationError
from geopayment.core.money import split_amount
from geopayment.core.security import (
    check_expected,
    deterministic_key,
    is_safe_redirect_url,
)


@pytest.mark.parametrize(
    "total,parts,expected",
    [
        ("100", 4, ["25.00"] * 4),
        ("100.01", 4, ["25.01", "25.00", "25.00", "25.00"]),
        ("0.05", 3, ["0.02", "0.02", "0.01"]),
        ("10", 1, ["10.00"]),
    ],
)
def test_split_amount(total, parts, expected):
    out = split_amount(total, parts)
    assert out == [Decimal(x) for x in expected]
    assert sum(out) == Decimal(total)


@pytest.mark.parametrize("bad", [0, -1, True, 1.5, "2"])
def test_split_amount_invalid_parts(bad):
    with pytest.raises(ValidationError):
        split_amount("10", bad)


@pytest.mark.parametrize(
    "url,ok",
    [
        ("https://ganvadeba.credo.ge/x", True),
        ("https://credo.ge/", True),
        ("http://credo.ge/", False),
        ("https://evilcredo.ge/", False),
        ("https://credo.ge.evil.com/", False),
        ("https://evil.com/credo.ge", False),
        ("https://user@evil.com\\@credo.ge/", False),
        (None, False),
        ("", False),
        ("javascript:alert(1)", False),
    ],
)
def test_safe_redirect(url, ok):
    assert is_safe_redirect_url(url, ["credo.ge"]) is ok


def test_deterministic_key():
    a = deterministic_key("sess", "x2", "10.00", 4)
    assert a == deterministic_key("sess", "x2", "10.00", 4)
    assert a != deterministic_key("sess", "x2", "10.01", 4)
    assert a != deterministic_key("sess", "x2", "10.00", 4, namespace="o")


def test_check_expected():
    check_expected(Decimal("10.00"), "GEL", "10", "gel")
    check_expected(Decimal("10"), None)  # nothing expected
    with pytest.raises(AmountMismatchError):
        check_expected(Decimal("10.00"), "GEL", "10.01")
    with pytest.raises(AmountMismatchError):
        check_expected(None, "GEL", "10")
    with pytest.raises(AmountMismatchError):
        check_expected(Decimal("10"), "USD", None, "GEL")
