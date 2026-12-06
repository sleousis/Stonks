"""Which site a passkey belongs to, from the browser's Origin
(REQ-ACCT-MFA-9): only the Stonks site itself, over https or localhost."""

from __future__ import annotations

import pytest

from stonks.auth.passkeys import RelyingParty


@pytest.mark.parametrize(
    ("origin", "rp_id", "origins", "expected"),
    [
        (
            "https://pc.tail1234.ts.net",
            None,
            (),
            ("pc.tail1234.ts.net", "https://pc.tail1234.ts.net"),
        ),
        ("http://localhost:4200", None, (), ("localhost", "http://localhost:4200")),
        ("https://app.example.com", "example.com", (), ("example.com", "https://app.example.com")),
        (
            "https://pc.lan:8443",
            "pc.lan",
            ("https://pc.lan:8443", "https://pc.lan"),
            ("pc.lan", "https://pc.lan:8443"),
        ),
    ],
)
def test_the_site_comes_from_the_origin(origin, rp_id, origins, expected):
    rp = RelyingParty.for_origin(origin, rp_id=rp_id, name="Stonks", origins=origins)
    assert rp is not None
    assert rp.id == expected[0]
    assert expected[1] in rp.origins


@pytest.mark.parametrize(
    ("origin", "rp_id", "origins"),
    [
        (None, None, ()),
        ("", None, ()),
        ("null", None, ()),
        ("http://pc.lan", None, ()),  # plain http away from localhost
        ("https://evil.example", "example.org", ()),
        ("https://notexample.com", "example.com", ()),
        ("https://pc.lan:9999", "pc.lan", ("https://pc.lan:8443",)),
        ("ftp://pc.lan", None, ()),
    ],
)
def test_other_origins_are_refused(origin, rp_id, origins):
    assert RelyingParty.for_origin(origin, rp_id=rp_id, name="Stonks", origins=origins) is None


def test_the_request_host_is_the_site_by_default():
    assert (
        RelyingParty.for_origin("https://evil.example", rp_id=None, name="S", host="pc.lan") is None
    )
    rp = RelyingParty.for_origin("https://pc.lan", rp_id=None, name="S", host="pc.lan")
    assert rp is not None and rp.id == "pc.lan"
