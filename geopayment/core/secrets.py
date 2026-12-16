from __future__ import annotations

import os

from geopayment.core.exceptions import ConfigurationError

__all__ = ["Secret", "read_env"]


def read_env(prefix: str, *names: str) -> dict[str, str]:
    """``{name: os.environ[prefix + NAME]}`` for each name, e.g.
    ``read_env("BOG_", "CLIENT_ID")`` reads ``BOG_CLIENT_ID``. Raises
    :class:`ConfigurationError` naming the missing variable (never a value)."""
    values = {}
    for name in names:
        key = f"{prefix}{name.upper()}"
        if key not in os.environ:
            raise ConfigurationError(f"missing environment variable {key}")
        values[name] = os.environ[key]
    return values


class Secret:
    """Wraps a credential so it cannot leak through ``repr``/``str``/logs.

    Call :meth:`reveal` at the single place the value is actually needed.
    """

    __slots__ = ("_value",)

    def __init__(self, value: "str | Secret") -> None:
        self._value = value.reveal() if isinstance(value, Secret) else value

    def reveal(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return "Secret('**********')"

    __str__ = __repr__

    def __bool__(self) -> bool:
        return bool(self._value)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Secret) and self._value == other._value

    def __hash__(self) -> int:
        return hash(self._value)

    def __reduce__(self):
        raise TypeError("Secret cannot be pickled")
