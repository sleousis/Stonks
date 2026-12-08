"""Passkeys and phone biometrics (WebAuthn) as a second factor, behind our
own seam (REQ-ACCT-MFA-9, REQ-UX-PHONE-11).

:class:`PasskeyFactor` is the seam; :class:`WebAuthnPasskeys` wraps the
maintained ``webauthn`` library (py_webauthn) and no type of it leaves this
module. Options go out and answers come in as the plain JSON a browser's
``PublicKeyCredential`` gives, so the transports never see the library.

A passkey is a second factor here, after the password: the phone's
fingerprint or face check (user verification) is asked for but not
required, so a security key without a PIN still works. The stored state is
the public key and the signature counter; a counter that goes backwards
means a cloned authenticator and the answer is refused.
"""

from __future__ import annotations

import json
from abc import abstractmethod
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.exceptions import (
    InvalidAuthenticationResponse,
    InvalidJSONStructure,
    InvalidRegistrationResponse,
)
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    AuthenticatorTransport,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from stonks.auth.totp import SecondFactor

#: How long a browser has to answer a ceremony (also the challenge lifetime).
CEREMONY_SECONDS = 300


class PasskeyError(Exception):
    """The answer is not valid for this challenge, site or key."""


@dataclass(frozen=True)
class RelyingParty:
    """The site a passkey belongs to. ``id`` is a host name (no scheme or
    port) and ``origins`` are the exact ``scheme://host[:port]`` values the
    browser may report."""

    id: str
    name: str
    origins: tuple[str, ...]

    @classmethod
    def for_origin(
        cls,
        origin: str | None,
        *,
        rp_id: str | None,
        name: str,
        origins: tuple[str, ...] = (),
        host: str | None = None,
    ) -> RelyingParty | None:
        """The relying party for a request from ``origin``, or ``None`` when
        the origin is missing or not this site. ``rp_id`` and ``origins``
        come from settings; unset, the site is the host the request was
        sent to (``host``), else the origin's own host."""
        parts = urlsplit(origin or "")
        seen = (parts.hostname or "").lower()
        if parts.scheme not in ("https", "http") or not seen:
            return None
        # WebAuthn needs a secure context: https, or plain http on localhost.
        if parts.scheme == "http" and seen not in ("localhost", "127.0.0.1", "::1"):
            return None
        site = (rp_id or host or seen).lower()
        if seen != site and not seen.endswith("." + site):
            return None
        allowed = tuple(origins) or (f"{parts.scheme}://{parts.netloc}",)
        if f"{parts.scheme}://{parts.netloc}" not in allowed:
            return None
        return cls(id=site, name=name, origins=allowed)


@dataclass(frozen=True)
class Ceremony:
    """Options for the browser plus the challenge to keep server side."""

    options: dict[str, Any]
    challenge: str


@dataclass(frozen=True)
class KnownPasskey:
    id: str
    transports: tuple[str, ...] = ()


@dataclass(frozen=True)
class NewPasskey:
    id: str
    public_key: bytes
    sign_count: int
    aaguid: str
    backed_up: bool
    transports: tuple[str, ...]


class PasskeyFactor(SecondFactor):
    """The WebAuthn ceremonies. Every method takes and returns JSON-ready
    values; a bad answer raises :class:`PasskeyError`."""

    name = "passkey"

    @abstractmethod
    def registration(
        self,
        rp: RelyingParty,
        *,
        user_handle: bytes,
        user_name: str,
        display_name: str,
        exclude: list[KnownPasskey],
    ) -> Ceremony: ...

    @abstractmethod
    def verify_registration(
        self, rp: RelyingParty, challenge: str, credential: dict[str, Any]
    ) -> NewPasskey: ...

    @abstractmethod
    def authentication(self, rp: RelyingParty, *, allow: list[KnownPasskey]) -> Ceremony: ...

    @abstractmethod
    def credential_id(self, credential: dict[str, Any]) -> str:
        """The base64url credential id an answer claims (before checking)."""

    @abstractmethod
    def verify_authentication(
        self,
        rp: RelyingParty,
        challenge: str,
        credential: dict[str, Any],
        *,
        public_key: bytes,
        sign_count: int,
    ) -> int:
        """The new signature counter to store."""


def _transports(values: tuple[str, ...]) -> list[AuthenticatorTransport] | None:
    known = {t.value for t in AuthenticatorTransport}
    picked = [AuthenticatorTransport(v) for v in values if v in known]
    return picked or None


def _descriptors(keys: list[KnownPasskey]) -> list[PublicKeyCredentialDescriptor]:
    return [
        PublicKeyCredentialDescriptor(
            id=base64url_to_bytes(k.id), transports=_transports(k.transports)
        )
        for k in keys
    ]


class WebAuthnPasskeys(PasskeyFactor):
    """:class:`PasskeyFactor` on py_webauthn."""

    def registration(
        self,
        rp: RelyingParty,
        *,
        user_handle: bytes,
        user_name: str,
        display_name: str,
        exclude: list[KnownPasskey],
    ) -> Ceremony:
        options = generate_registration_options(
            rp_id=rp.id,
            rp_name=rp.name,
            user_id=user_handle,
            user_name=user_name,
            user_display_name=display_name,
            timeout=CEREMONY_SECONDS * 1000,
            exclude_credentials=_descriptors(exclude),
            authenticator_selection=AuthenticatorSelectionCriteria(
                resident_key=ResidentKeyRequirement.PREFERRED,
                user_verification=UserVerificationRequirement.PREFERRED,
            ),
        )
        return Ceremony(
            options=json.loads(options_to_json(options)),
            challenge=bytes_to_base64url(options.challenge),
        )

    def verify_registration(
        self, rp: RelyingParty, challenge: str, credential: dict[str, Any]
    ) -> NewPasskey:
        try:
            verified = verify_registration_response(
                credential=credential,
                expected_challenge=base64url_to_bytes(challenge),
                expected_rp_id=rp.id,
                expected_origin=list(rp.origins),
            )
        except (InvalidRegistrationResponse, InvalidJSONStructure, ValueError, KeyError) as exc:
            raise PasskeyError(str(exc)) from None
        response = credential.get("response") or {}
        transports = tuple(str(t) for t in response.get("transports") or [] if isinstance(t, str))
        return NewPasskey(
            id=bytes_to_base64url(verified.credential_id),
            public_key=verified.credential_public_key,
            sign_count=verified.sign_count,
            aaguid=str(verified.aaguid),
            backed_up=bool(verified.credential_backed_up),
            transports=transports[:8],
        )

    def authentication(self, rp: RelyingParty, *, allow: list[KnownPasskey]) -> Ceremony:
        options = generate_authentication_options(
            rp_id=rp.id,
            timeout=CEREMONY_SECONDS * 1000,
            allow_credentials=_descriptors(allow),
            user_verification=UserVerificationRequirement.PREFERRED,
        )
        return Ceremony(
            options=json.loads(options_to_json(options)),
            challenge=bytes_to_base64url(options.challenge),
        )

    def credential_id(self, credential: dict[str, Any]) -> str:
        raw = credential.get("rawId") or credential.get("id")
        if not isinstance(raw, str) or not raw:
            raise PasskeyError("the answer names no passkey")
        try:
            return bytes_to_base64url(base64url_to_bytes(raw))
        except ValueError:
            raise PasskeyError("the answer names no passkey") from None

    def verify_authentication(
        self,
        rp: RelyingParty,
        challenge: str,
        credential: dict[str, Any],
        *,
        public_key: bytes,
        sign_count: int,
    ) -> int:
        try:
            verified = verify_authentication_response(
                credential=credential,
                expected_challenge=base64url_to_bytes(challenge),
                expected_rp_id=rp.id,
                expected_origin=list(rp.origins),
                credential_public_key=public_key,
                credential_current_sign_count=sign_count,
            )
        except (InvalidAuthenticationResponse, InvalidJSONStructure, ValueError, KeyError) as exc:
            raise PasskeyError(str(exc)) from None
        return verified.new_sign_count
