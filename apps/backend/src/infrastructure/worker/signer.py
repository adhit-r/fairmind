"""Ed25519 Passport signing with an AWS KMS key (key spec ECC_NIST_EDWARDS25519).

The private key never leaves KMS. Every signature is checked against the key's public half before
it is used, so a wrong key spec, algorithm or encoding fails here rather than at admission.
"""

from __future__ import annotations

import base64
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    PublicFormat,
    load_der_public_key,
)


class SignerUnavailable(RuntimeError):
    """KMS could not sign, or returned something that is not a valid Ed25519 signature."""


def public_jwk(public_key: Ed25519PublicKey) -> dict[str, str]:
    """The ``publicJwk`` to register for the issuer key (trust signing key operations)."""
    raw = public_key.public_bytes(Encoding.Raw, PublicFormat.Raw)
    return {"kty": "OKP", "crv": "Ed25519", "x": base64.urlsafe_b64encode(raw).rstrip(b"=").decode()}


class KmsEd25519Signer:
    def __init__(self, kms_client: Any, key_id: str) -> None:
        self._kms = kms_client
        self._key_id = key_id
        response = kms_client.get_public_key(KeyId=key_id)
        if response.get("KeySpec") != "ECC_NIST_EDWARDS25519" or "ED25519_SHA_512" not in response.get(
            "SigningAlgorithms", []
        ):
            raise SignerUnavailable("the KMS key is not an Ed25519 signing key")
        public_key = load_der_public_key(response["PublicKey"])
        if not isinstance(public_key, Ed25519PublicKey):
            raise SignerUnavailable("the KMS key is not an Ed25519 signing key")
        self.public_key = public_key

    def sign(self, message: bytes) -> bytes:
        try:
            signature = self._kms.sign(
                KeyId=self._key_id,
                Message=message,
                MessageType="RAW",  # ED25519_SHA_512 is pure Ed25519 and requires RAW
                SigningAlgorithm="ED25519_SHA_512",
            )["Signature"]
        except Exception as error:  # botocore raises many types; all mean "no signature now"
            raise SignerUnavailable(type(error).__name__) from error
        try:
            self.public_key.verify(signature, message)
        except (InvalidSignature, ValueError) as error:
            raise SignerUnavailable("KMS returned a signature that does not verify") from error
        return signature
