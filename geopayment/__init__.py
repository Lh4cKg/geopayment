"""GeoPayment - Python SDK for Georgian payment providers.

Import clients from their provider package, e.g.
``from geopayment.providers.flitt import FlittPaymentsClient``. Shared models,
exceptions and helpers live in :mod:`geopayment.core`.
"""

__version__ = "0.7.0"

_REMOVED = {
    "TBCProvider": "geopayment.providers.tbc.TBCPaymentsClient (the ecomm/mTLS API "
    "is no longer supported)",
    "TBCInstallmentProvider": "geopayment.providers.tbc.TBCInstallmentsClient",
    "BogProvider": "geopayment.providers.bog.BOGPaymentsClient",
    "IPayProvider": "geopayment.providers.bog.BOGPaymentsClient",
    "CredoProvider": "geopayment.providers.credo.CredoInstallmentsClient "
    "(or CredoWidgetClient)",
    "IPayInstallmentProvider": "geopayment.providers.bog.BOGPaymentsClient",
}


def __getattr__(name: str):
    if name in _REMOVED:
        raise AttributeError(
            f"geopayment.{name} was removed in 0.7.0; use {_REMOVED[name]}. "
            "See docs/migration.md."
        )
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
