"""A software WebAuthn authenticator for tests (a virtual passkey).

It answers the browser half of a ceremony the way a phone or a security
key would: a P-256 key per credential, ``none`` attestation, a signature
over ``authenticatorData || SHA-256(clientDataJSON)`` and a counter that
goes up on every use. The output is the JSON a browser's
``PublicKeyCredential.toJSON()`` gives, which is what the console posts.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import struct
from dataclasses import dataclass, field
from typing import Any

import cbor2
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

_UP, _UV, _BE, _BS, _AT = 0x01, 0x04, 0x08, 0x10, 0x40


def b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def unb64url(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


@dataclass
class _Credential:
    id: bytes
    rp_id: str
    user_handle: bytes
    key: ec.EllipticCurvePrivateKey
    sign_count: int = 0


@dataclass
class VirtualAuthenticator:
    """``origin`` is what the browser would write into clientDataJSON;
    ``user_verified`` mimics a biometric or PIN check."""

    origin: str = "https://stonks.test"
    user_verified: bool = True
    credentials: list[_Credential] = field(default_factory=list)

    # ---- registration (navigator.credentials.create) -----------------------

    def create(
        self,
        options: dict[str, Any],
        *,
        origin: str | None = None,
        credential_id: bytes | None = None,
    ) -> dict[str, Any]:
        rp_id = options["rp"]["id"]
        cred = _Credential(
            id=credential_id or os.urandom(32),
            rp_id=rp_id,
            user_handle=unb64url(options["user"]["id"]),
            key=ec.generate_private_key(ec.SECP256R1()),
        )
        excluded = {unb64url(c["id"]) for c in options.get("excludeCredentials", [])}
        if any(c.id in excluded for c in self.credentials):
            raise ValueError("InvalidStateError: this authenticator is already registered")
        self.credentials.append(cred)
        numbers = cred.key.public_key().public_numbers()
        cose = cbor2.dumps(
            {
                1: 2,
                3: -7,
                -1: 1,
                -2: numbers.x.to_bytes(32, "big"),
                -3: numbers.y.to_bytes(32, "big"),
            }
        )
        attested = bytes(16) + struct.pack(">H", len(cred.id)) + cred.id + cose
        auth_data = self._auth_data(rp_id, _AT, 0) + attested
        client = self._client_data("webauthn.create", options["challenge"], origin)
        attestation = cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": auth_data})
        return {
            "id": b64url(cred.id),
            "rawId": b64url(cred.id),
            "type": "public-key",
            "authenticatorAttachment": "platform",
            "clientExtensionResults": {},
            "response": {
                "clientDataJSON": b64url(client),
                "attestationObject": b64url(attestation),
                "transports": ["internal", "hybrid"],
            },
        }

    # ---- sign-in (navigator.credentials.get) --------------------------------

    def get(
        self,
        options: dict[str, Any],
        *,
        origin: str | None = None,
        credential: _Credential | None = None,
    ) -> dict[str, Any]:
        rp_id = options["rpId"]
        allowed = {unb64url(c["id"]) for c in options.get("allowCredentials", [])}
        cred = credential or next(
            (c for c in self.credentials if c.rp_id == rp_id and (not allowed or c.id in allowed)),
            None,
        )
        if cred is None:
            raise ValueError("NotAllowedError: no passkey for this site")
        cred.sign_count += 1
        auth_data = self._auth_data(rp_id, 0, cred.sign_count)
        client = self._client_data("webauthn.get", options["challenge"], origin)
        signature = cred.key.sign(
            auth_data + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256())
        )
        return {
            "id": b64url(cred.id),
            "rawId": b64url(cred.id),
            "type": "public-key",
            "authenticatorAttachment": "platform",
            "clientExtensionResults": {},
            "response": {
                "clientDataJSON": b64url(client),
                "authenticatorData": b64url(auth_data),
                "signature": b64url(signature),
                "userHandle": b64url(cred.user_handle),
            },
        }

    # ---- parts ----------------------------------------------------------------

    def _auth_data(self, rp_id: str, extra: int, count: int) -> bytes:
        flags = _UP | _BE | _BS | extra | (_UV if self.user_verified else 0)
        return hashlib.sha256(rp_id.encode()).digest() + bytes([flags]) + struct.pack(">I", count)

    def _client_data(self, kind: str, challenge: str, origin: str | None) -> bytes:
        return json.dumps(
            {
                "type": kind,
                "challenge": challenge,
                "origin": origin or self.origin,
                "crossOrigin": False,
            },
            separators=(",", ":"),
        ).encode()
