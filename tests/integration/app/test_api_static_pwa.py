"""Serving the built console as a PWA: the service worker and its manifest
must never be cached by the browser (or updates stall), and the web app
manifest needs its registered media type."""

from __future__ import annotations

import gzip

import pytest
from fastapi.testclient import TestClient

from stonks.api import create_app
from tests.integration.app.test_api import LOOPBACK


def _app(settings, tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>app</html>")
    (dist / "ngsw-worker.js").write_text("self.addEventListener('fetch', () => {});")
    (dist / "stonks-worker.js").write_text("importScripts('./ngsw-worker.js');")
    (dist / "ngsw.json").write_text('{"configVersion": 1}')
    (dist / "manifest.webmanifest").write_text('{"name": "Stonks"}')
    (dist / "assets" / "main.js").write_text("console.log(1)")
    settings.api.ui_dist = dist
    settings.api.allowed_hosts = ["testserver"]
    return create_app(settings)


def test_service_worker_files_are_not_cached(settings, seeded, tmp_path):
    with TestClient(_app(settings, tmp_path), client=LOOPBACK) as c:
        for path in ("/stonks-worker.js", "/ngsw-worker.js", "/ngsw.json"):
            resp = c.get(path)
            assert resp.status_code == 200, path
            assert resp.headers["cache-control"] == "no-cache", path
        assert "no-cache" not in c.get("/assets/main.js").headers.get("cache-control", "")


def test_index_html_is_revalidated_on_every_load(settings, seeded, tmp_path):
    # Without a Cache-Control header the browser may reuse index.html from its
    # HTTP cache for hours (heuristic freshness), and with it the old bundles,
    # even under the service worker's "freshness" navigation strategy.
    with TestClient(_app(settings, tmp_path), client=LOOPBACK) as c:
        for path in ("/", "/index.html", "/portfolio/positions"):
            for enc in ("identity", "gzip"):
                resp = c.get(path, headers={"Accept-Encoding": enc})
                assert resp.status_code == 200, path
                assert resp.headers["cache-control"] == "no-cache", (path, enc)


def test_webmanifest_media_type(settings, seeded, tmp_path):
    with TestClient(_app(settings, tmp_path), client=LOOPBACK) as c:
        resp = c.get("/manifest.webmanifest")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("application/manifest+json")


def _bundles(settings, tmp_path):
    app = _app(settings, tmp_path)
    dist = settings.api.ui_dist
    (dist / "chunk-AB12cd_-.js").write_text("export const big = 1;\n" * 400)
    (dist / "styles-3COBICER.css").write_text(".a { color: red; }\n" * 200)
    (dist / "tiny-file.js").write_text("1")
    return app


def test_hashed_bundles_are_cached_for_a_year(settings, seeded, tmp_path):
    with TestClient(_bundles(settings, tmp_path), client=LOOPBACK) as c:
        for path in ("/chunk-AB12cd_-.js", "/styles-3COBICER.css"):
            assert c.get(path).headers["cache-control"] == "public, max-age=31536000, immutable"
        # Names without a build hash can change under the same name.
        assert "immutable" not in c.get("/assets/main.js").headers.get("cache-control", "")
        assert "immutable" not in c.get("/index.html").headers.get("cache-control", "")


def test_text_files_go_out_gzipped_when_the_client_accepts_it(settings, seeded, tmp_path):
    with TestClient(_bundles(settings, tmp_path), client=LOOPBACK) as c:
        raw = (settings.api.ui_dist / "chunk-AB12cd_-.js").read_bytes()
        resp = c.get("/chunk-AB12cd_-.js", headers={"Accept-Encoding": "gzip, br"})
        assert resp.headers["content-encoding"] == "gzip"
        assert "Accept-Encoding" in resp.headers["vary"]
        assert resp.headers["content-type"].startswith(
            ("text/javascript", "application/javascript")
        )
        assert int(resp.headers["content-length"]) < len(raw) / 10
        assert resp.content == raw  # the client decodes it
        # A revalidation with the ETag gets a 304.
        again = c.get(
            "/chunk-AB12cd_-.js",
            headers={"Accept-Encoding": "gzip", "If-None-Match": resp.headers["etag"]},
        )
        assert again.status_code == 304
        # Without gzip, or for a tiny file, the bytes go out as they are.
        plain = c.get("/chunk-AB12cd_-.js", headers={"Accept-Encoding": "identity"})
        assert "content-encoding" not in plain.headers and plain.content == raw
        tiny = c.get("/tiny-file.js", headers={"Accept-Encoding": "gzip"})
        assert "content-encoding" not in tiny.headers


def test_the_spa_fallback_is_gzipped_too(settings, seeded, tmp_path):
    with TestClient(_bundles(settings, tmp_path), client=LOOPBACK) as c:
        (settings.api.ui_dist / "index.html").write_text("<html>" + "x" * 5000 + "</html>")
        resp = c.get("/landing", headers={"Accept-Encoding": "gzip"})
    assert resp.status_code == 200
    assert resp.headers["content-encoding"] == "gzip"
    assert resp.text.startswith("<html>")


def test_a_bundle_of_an_older_build_is_missing_not_the_console_page(settings, seeded, tmp_path):
    """The service worker loads a page's chunk when the page is opened, so a
    console left open over a deploy can ask for a chunk the new build does
    not have. A 404 is what makes the worker report that it cannot recover,
    and the console then reloads itself. index.html with a 200 would leave
    the page dead with no notice."""
    with TestClient(_bundles(settings, tmp_path), client=LOOPBACK) as c:
        for path in ("/chunk-OLDbuild.js", "/main-OLDbuild.js", "/styles-OLDbuild.css"):
            assert c.get(path).status_code == 404, path
        # every other unknown path is a page of the console
        assert c.get("/chunky").status_code == 200


def test_a_share_no_worker_took_opens_the_assistant(settings, seeded, tmp_path):
    """CHAT-PHONE-12: the phone's share lands in the chat with a plain word, not on a 405."""
    with TestClient(_app(settings, tmp_path), client=LOOPBACK) as c:
        resp = c.post(
            "/share-target",
            files={"share_files": ("shot.png", b"png", "image/png")},
            follow_redirects=False,
        )
    assert resp.status_code == 303
    assert resp.headers["location"] == "/assistant?share_id=lost"


BUNDLE = "chunk-AB12cd_-.js"


def _packed(settings, tmp_path):
    """A build with the ``.br`` files web/scripts/pack-brotli.mjs writes. The
    test client cannot unpack Brotli, so the bytes are a marker."""
    app = _bundles(settings, tmp_path)
    (settings.api.ui_dist / f"{BUNDLE}.br").write_bytes(b"packed with brotli")
    return app


def _raw(client: TestClient, path: str, **headers: str):
    """The answer with its body as sent, not unpacked."""
    with client.stream(
        "GET", path, headers={k.replace("_", "-"): v for k, v in headers.items()}
    ) as resp:
        return resp, b"".join(resp.iter_raw())


@pytest.mark.parametrize(
    ("accept", "sent"),
    [
        ("gzip, deflate, br, zstd", "br"),  # today's browsers
        ("br", "br"),
        ("BR", "br"),
        ("*", "br"),
        ("gzip", "gzip"),
        ("gzip, br;q=0", "gzip"),
        ("*;q=0.1, br;q=0", "gzip"),
        ("br;q=0.2, gzip;q=0.8", "gzip"),  # the client's own order wins
        ("br;q=0.5", "br"),  # not "q=0"
        ("br; q=0.000, gzip; q=0", None),
        ("br;q=nonsense", None),
        ("identity", None),
        ("", None),
    ],
)
def test_the_smallest_encoding_the_client_takes_is_sent(settings, seeded, tmp_path, accept, sent):
    with TestClient(_packed(settings, tmp_path), client=LOOPBACK) as c:
        plain = (settings.api.ui_dist / BUNDLE).read_bytes()
        resp, body = _raw(c, f"/{BUNDLE}", Accept_Encoding=accept)
    assert resp.status_code == 200
    assert resp.headers.get("content-encoding") == sent
    assert "Accept-Encoding" in resp.headers["vary"]
    assert resp.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert resp.headers["content-type"].startswith(("text/javascript", "application/javascript"))
    assert int(resp.headers["content-length"]) == len(body)
    if sent == "br":
        assert body == b"packed with brotli"
    elif sent == "gzip":
        assert gzip.decompress(body) == plain
    else:
        assert body == plain


def test_each_encoding_has_its_own_etag_and_its_own_304(settings, seeded, tmp_path):
    with TestClient(_packed(settings, tmp_path), client=LOOPBACK) as c:
        tags = {}
        for enc in ("br", "gzip", "identity"):
            resp, _ = _raw(c, f"/{BUNDLE}", Accept_Encoding=enc)
            tags[enc] = resp.headers["etag"]
        assert len(set(tags.values())) == 3
        for enc, tag in tags.items():
            # Exact, weakened by a proxy, one of several, or any at all.
            for sent in (tag, f"W/{tag}", f'"other", {tag}', "*"):
                resp, body = _raw(c, f"/{BUNDLE}", Accept_Encoding=enc, If_None_Match=sent)
                assert (resp.status_code, body) == (304, b""), (enc, sent)
                assert resp.headers["etag"] == tag
                assert "Accept-Encoding" in resp.headers["vary"]
        # A tag of another encoding is not this answer.
        resp, body = _raw(c, f"/{BUNDLE}", Accept_Encoding="br", If_None_Match=tags["gzip"])
        assert resp.status_code == 200 and body


def test_fonts_keep_for_a_year_and_icons_do_not(settings, seeded, tmp_path):
    app = _bundles(settings, tmp_path)
    dist = settings.api.ui_dist
    for path in ("fonts/archivo-text-latin.woff2", "fonts/ARCHIVO-OFL.txt", "icons/icon-192.png"):
        (dist / path).parent.mkdir(exist_ok=True)
        (dist / path).write_bytes(b"x")
    with TestClient(app, client=LOOPBACK) as c:
        font = c.get("/fonts/archivo-text-latin.woff2")
        assert font.headers["cache-control"] == "public, max-age=31536000, immutable"
        for path in ("/fonts/ARCHIVO-OFL.txt", "/icons/icon-192.png"):
            assert "immutable" not in c.get(path).headers.get("cache-control", ""), path
        # A missing font is not the console page kept for a year.
        assert "immutable" not in c.get("/fonts/gone.woff2").headers.get("cache-control", "")
