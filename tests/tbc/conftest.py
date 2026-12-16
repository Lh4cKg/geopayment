import pytest

from geopayment.core import HTTPClient


@pytest.fixture
def http(session):
    return HTTPClient("https://api.tbcbank.ge", session=session)
