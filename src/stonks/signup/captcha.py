"""``CaptchaVerifier``: is the sign-up from a person? (REQ-ACCT-SIGNUP-22).

Off by default (:class:`NoCaptcha`). :class:`TurnstileVerifier` (Cloudflare)
and :class:`HCaptchaVerifier` post the browser's token to the provider's
``siteverify`` endpoint with the secret from ``STONKS_CAPTCHA_SECRET``.
The HTTP call is a seam (``http_post``) so default test runs stay offline.
A provider that can't be reached fails closed: the sign-up is refused with
``captcha_failed`` and the person tries again.
"""

from __future__ import annotations

import os
from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping
from typing import Any

from stonks.logging import get_logger
from stonks.signup.settings import SignupSettings

_log = get_logger("stonks.signup.captcha")

HttpPost = Callable[[str, Mapping[str, str]], Mapping[str, Any]]

#: Origins the console loads the widget from (``api/csp.py`` adds them to
#: ``script-src`` and ``frame-src`` while the provider is on).
PROVIDER_ORIGINS: dict[str, tuple[str, ...]] = {
    "turnstile": ("https://challenges.cloudflare.com",),
    "hcaptcha": ("https://hcaptcha.com", "https://*.hcaptcha.com"),
}


class CaptchaVerifier(ABC):
    provider: str = "none"

    @abstractmethod
    def verify(self, token: str | None, ip: str | None) -> bool: ...


class NoCaptcha(CaptchaVerifier):
    provider = "none"

    def verify(self, token: str | None, ip: str | None) -> bool:
        return True


def _httpx_post(url: str, data: Mapping[str, str]) -> Mapping[str, Any]:
    import httpx2

    resp = httpx2.post(url, data=dict(data), timeout=5.0)
    resp.raise_for_status()
    return resp.json()


class _SiteVerify(CaptchaVerifier):
    url = ""

    def __init__(self, secret: str, *, http_post: HttpPost | None = None) -> None:
        if not secret:
            raise ValueError("captcha needs STONKS_CAPTCHA_SECRET")
        self._secret = secret
        self._post = http_post or _httpx_post

    def verify(self, token: str | None, ip: str | None) -> bool:
        if not token or len(token) > 4096:
            return False
        data = {"secret": self._secret, "response": token}
        if ip:
            data["remoteip"] = ip
        try:
            answer = self._post(self.url, data)
        except Exception as exc:
            _log.warning(
                "signup.captcha_unavailable", provider=self.provider, error_type=type(exc).__name__
            )
            return False
        return bool(answer.get("success"))


class TurnstileVerifier(_SiteVerify):
    provider = "turnstile"
    url = "https://challenges.cloudflare.com/turnstile/v0/siteverify"


class HCaptchaVerifier(_SiteVerify):
    provider = "hcaptcha"
    url = "https://api.hcaptcha.com/siteverify"


def captcha_secret(environ: Mapping[str, str] | None = None) -> str:
    env = os.environ if environ is None else environ
    return env.get("STONKS_CAPTCHA_SECRET", "")


def build_verifier(
    settings: SignupSettings,
    *,
    environ: Mapping[str, str] | None = None,
    http_post: HttpPost | None = None,
) -> CaptchaVerifier:
    """The verifier the settings name. A provider without its secret fails
    every check (sign-up refused), never silently passes."""
    if settings.captcha == "none":
        return NoCaptcha()
    cls = TurnstileVerifier if settings.captcha == "turnstile" else HCaptchaVerifier
    secret = captcha_secret(environ)
    if not secret:
        _log.error("signup.captcha_secret_missing", provider=settings.captcha)
        return _Refuse(settings.captcha)
    return cls(secret, http_post=http_post)


class _Refuse(CaptchaVerifier):
    def __init__(self, provider: str) -> None:
        self.provider = provider

    def verify(self, token: str | None, ip: str | None) -> bool:
        return False
