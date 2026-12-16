"""Verification of BOG callback signatures.

Docs: https://api.bog.ge/docs/en/payments/standard-process/callback.md
``Callback-Signature`` = signature of the *raw request body* made with BOG's
private key using SHA256withRSA; verify it with the public key below
**before** deserialising the body (the byte sequence must stay unchanged).
"""

from __future__ import annotations

import base64
import binascii
import typing as t

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from geopayment.core.exceptions import SignatureVerificationError

__all__ = ["BOG_CALLBACK_PUBLIC_KEY", "verify_callback_signature", "get_header"]

# Published by BOG in the callback documentation (public, not a secret).
BOG_CALLBACK_PUBLIC_KEY = """-----BEGIN PUBLIC KEY-----
MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAu4RUyAw3+CdkS3ZNILQh
zHI9Hemo+vKB9U2BSabppkKjzjjkf+0Sm76hSMiu/HFtYhqWOESryoCDJoqffY0Q
1VNt25aTxbj068QNUtnxQ7KQVLA+pG0smf+EBWlS1vBEAFbIas9d8c9b9sSEkTrr
TYQ90WIM8bGB6S/KLVoT1a7SnzabjoLc5Qf/SLDG5fu8dH8zckyeYKdRKSBJKvhx
tcBuHV4f7qsynQT+f2UYbESX/TLHwT5qFWZDHZ0YUOUIvb8n7JujVSGZO9/+ll/g
4ZIWhC1MlJgPObDwRkRd8NFOopgxMcMsDIZIoLbWKhHVq67hdbwpAq9K9WMmEhPn
PwIDAQAB
-----END PUBLIC KEY-----"""


def get_header(headers: t.Mapping[str, str] | None, name: str) -> str | None:
    """Case-insensitive header lookup."""
    lname = name.lower()
    for k, v in (headers or {}).items():
        if k.lower() == lname:
            return v
    return None


def verify_callback_signature(
    body: bytes | str,
    signature: str | None,
    public_key: str | bytes | None = None,
) -> None:
    """Raise ``SignatureVerificationError`` unless the signature is valid."""
    if not signature:
        raise SignatureVerificationError("Callback-Signature header missing")
    raw = body.encode() if isinstance(body, str) else body
    try:
        sig = base64.b64decode(signature, validate=True)
    except (binascii.Error, ValueError):
        raise SignatureVerificationError("signature is not base64") from None
    pem = public_key or BOG_CALLBACK_PUBLIC_KEY
    if isinstance(pem, str):
        pem = pem.encode()
    try:
        key = serialization.load_pem_public_key(pem)
    except ValueError:
        raise SignatureVerificationError("invalid public key") from None
    if not isinstance(key, rsa.RSAPublicKey):
        raise SignatureVerificationError("public key is not RSA")
    try:
        key.verify(sig, raw, padding.PKCS1v15(), hashes.SHA256())
    except InvalidSignature:
        raise SignatureVerificationError("invalid callback signature") from None
