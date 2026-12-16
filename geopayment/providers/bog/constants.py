"""BOG endpoints and the vocabulary accepted by Payment Manager.

Each ``Literal`` alias is the single source of truth: the runtime validation
sets are derived from it with :func:`typing.get_args`, so type hints and
runtime checks cannot drift apart.
"""

from __future__ import annotations

import typing as t

__all__ = [
    "PRODUCTION_API",
    "PRODUCTION_AUTH",
    "SANDBOX_API",
    "SANDBOX_AUTH",
    "Currency",
    "PaymentMethod",
    "Language",
    "Theme",
    "SaveCard",
    "ApplicationType",
    "RedirectKey",
    "CURRENCIES",
    "PAYMENT_METHODS",
    "MANUAL_CAPTURE_METHODS",
    "LANGUAGES",
    "THEMES",
    "SAVE_CARD_MODES",
    "REDIRECT_KEYS",
    "TTL_MIN_MINUTES",
    "TTL_MAX_MINUTES",
]

PRODUCTION_API = "https://api.bog.ge"
PRODUCTION_AUTH = "https://oauth2.bog.ge/auth/realms/bog/protocol/openid-connect/token"
SANDBOX_API = "https://api-sandbox.bog.ge"
SANDBOX_AUTH = (
    "https://oauth2-sandbox.bog.ge/auth/realms/bog/protocol/openid-connect/token"
)

Currency = t.Literal["GEL", "USD", "EUR", "GBP"]
PaymentMethod = t.Literal[
    "card",
    "google_pay",
    "apple_pay",
    "bog_p2p",
    "bog_loyalty",
    "bnpl",
    "bog_loan",
    "gift_card",
]
# Methods that support ``capture='manual'`` (pre-authorization).
ManualCaptureMethod = t.Literal["card", "google_pay", "apple_pay"]
Language = t.Literal["ka", "en"]
Theme = t.Literal["light", "dark"]
SaveCard = t.Literal["recurrent", "subscription"]
ApplicationType = t.Literal["web", "mobile"]
RedirectKey = t.Literal["success", "fail"]

CURRENCIES = frozenset(t.get_args(Currency))
PAYMENT_METHODS = frozenset(t.get_args(PaymentMethod))
MANUAL_CAPTURE_METHODS = frozenset(t.get_args(ManualCaptureMethod))
LANGUAGES = frozenset(t.get_args(Language))
THEMES = frozenset(t.get_args(Theme))
SAVE_CARD_MODES = frozenset(t.get_args(SaveCard))
REDIRECT_KEYS = frozenset(t.get_args(RedirectKey))

TTL_MIN_MINUTES = 2
TTL_MAX_MINUTES = 1440
