"""The public surface: new clients import; removed legacy names say why."""

import importlib

import pytest

import geopayment

CLIENTS = [
    (
        "geopayment.providers.tbc",
        [
            "TBCPaymentsClient",
            "TBCPaymentsConfig",
            "TBCInstallmentsClient",
            "TBCInstallmentsConfig",
        ],
    ),
    ("geopayment.providers.bog", ["BOGPaymentsClient", "BOGPaymentsConfig"]),
    (
        "geopayment.providers.credo",
        [
            "CredoInstallmentsClient",
            "CredoInstallmentsConfig",
            "CredoWidgetClient",
            "CredoWidgetConfig",
        ],
    ),
    ("geopayment.providers.flitt", ["FlittPaymentsClient", "FlittPaymentsConfig"]),
]


@pytest.mark.parametrize("module,names", CLIENTS)
def test_clients_importable(module, names):
    mod = importlib.import_module(module)
    for name in names:
        assert hasattr(mod, name)


@pytest.mark.parametrize(
    "name",
    [
        "TBCProvider",
        "TBCInstallmentProvider",
        "BogProvider",
        "IPayProvider",
        "CredoProvider",
        "IPayInstallmentProvider",
    ],
)
def test_removed_names_explain_the_replacement(name):
    with pytest.raises(AttributeError, match="removed in 0.7.0.*migration"):
        getattr(geopayment, name)


def test_unknown_attribute_is_a_plain_attribute_error():
    with pytest.raises(AttributeError, match="no attribute"):
        geopayment.Nope


def test_no_legacy_modules_left():
    for mod in (
        "geopayment.providers.request",
        "geopayment.providers.utils",
        "geopayment.utils",
        "geopayment.enums",
        "geopayment.crypto",
        "geopayment.providers.tbc.ecomm",
    ):
        with pytest.raises(ImportError):
            importlib.import_module(mod)


PRODUCTS = ("Payments", "Installments", "Widget")


def test_one_naming_scheme_everywhere():
    """Every public client/config is {Provider}{Product}Client|Config."""
    import re

    pattern = re.compile(
        r"^(TBC|BOG|Credo|Flitt)(%s)(Client|Config)$" % "|".join(PRODUCTS)
    )
    for module, names in CLIENTS:
        mod = importlib.import_module(module)
        provider = module.rsplit(".", 1)[1]
        for name in vars(mod):
            if name.endswith(("Client", "Config")) and not name.startswith("_"):
                m = pattern.match(name)
                assert m, f"{module}.{name} breaks the naming scheme"
                assert m.group(1).lower() == provider
                # file is named after the product
                cls = getattr(mod, name)
                assert cls.__module__.endswith(m.group(2).lower())
