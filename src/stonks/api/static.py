"""Serve the built UI (``web/dist``) at ``/`` with single-page-app fallback.

PWA details: the Angular service worker (``ngsw-worker.js``), its manifest
(``ngsw.json``) and ``index.html`` (also the fallback for every console
route) go out with ``Cache-Control: no-cache``, so a new deployment is
picked up on the next load or check instead of whenever the HTTP cache
expires. Without it the browser reused a days-old ``index.html``, and with
it the old hashed bundles, for hours (heuristic freshness, 2026-12-08); ``*.webmanifest`` gets its registered media type whatever
the platform's MIME table says.

Speed: the build's hashed bundles (``main-<hash>.js``, ``chunk-<hash>.js``,
``styles-<hash>.css``) never change under their name, so they go out with
a one-year ``immutable`` cache. Text files are gzipped once per file version
and kept in memory, for a client that accepts gzip: the JavaScript of the
landing page shrinks from about 1.25 MB to about 0.3 MB. A compressing proxy
in front (Caddy's ``encode``) leaves an encoded response alone.
"""

from __future__ import annotations

import gzip
import mimetypes
import re
import threading
from email.utils import formatdate
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse, Response

#: Files the browser must revalidate on every fetch.
NO_CACHE_FILES = frozenset(
    {"index.html", "ngsw-worker.js", "ngsw.json", "safety-worker.js", "stonks-worker.js"}
)
#: Media types by suffix that platform MIME tables often lack.
MEDIA_TYPES = {".webmanifest": "application/manifest+json"}


#: Build outputs whose name carries a content hash (Angular's esbuild names).
HASHED_FILE = re.compile(r"^(?:chunk|main|polyfills|styles|worker)-[A-Za-z0-9_-]{8}\.(?:js|css)$")
IMMUTABLE = "public, max-age=31536000, immutable"
#: Suffixes worth gzipping (fonts and images are compressed already).
COMPRESSIBLE = frozenset({".js", ".css", ".html", ".json", ".svg", ".webmanifest", ".txt", ".map"})
#: Smaller files go out as they are: gzip would barely help.
MIN_GZIP_BYTES = 1024
_GZIP_CACHE: dict[Path, tuple[tuple[int, int], bytes, str]] = {}
_GZIP_LOCK = threading.Lock()


def cache_control(path: Path) -> str | None:
    """``no-cache`` for index.html and the service worker files, one year for hashed bundles."""
    if path.name in NO_CACHE_FILES:
        return "no-cache"
    if HASHED_FILE.match(path.name):
        return IMMUTABLE
    return None


def accepts_gzip(request: Request) -> bool:
    encodings = request.headers.get("accept-encoding", "").lower()
    return any(
        part.split(";")[0].strip() == "gzip" and "q=0" not in part.replace(" ", "")
        for part in encodings.split(",")
    )


def gzipped(path: Path) -> tuple[bytes, str] | None:
    """The file gzipped and its ETag, compressed once per version (mtime, size)."""
    if path.suffix not in COMPRESSIBLE:
        return None
    st = path.stat()
    if st.st_size < MIN_GZIP_BYTES:
        return None
    version = (st.st_mtime_ns, st.st_size)
    with _GZIP_LOCK:
        hit = _GZIP_CACHE.get(path)
        if hit and hit[0] == version:
            return hit[1], hit[2]
    body = gzip.compress(path.read_bytes(), compresslevel=9, mtime=0)
    etag = f'"{st.st_mtime_ns:x}-{st.st_size:x}-gz"'
    with _GZIP_LOCK:
        _GZIP_CACHE[path] = (version, body, etag)
    return body, etag


def _file_response(path: Path, request: Request) -> Response:
    headers = {"Vary": "Accept-Encoding"} if path.suffix in COMPRESSIBLE else {}
    if control := cache_control(path):
        headers["Cache-Control"] = control
    media_type = MEDIA_TYPES.get(path.suffix)
    packed = gzipped(path) if accepts_gzip(request) else None
    if packed is None:
        return FileResponse(path, media_type=media_type, headers=headers or None)
    body, etag = packed
    headers |= {
        "ETag": etag,
        "Last-Modified": formatdate(path.stat().st_mtime, usegmt=True),
        "Content-Encoding": "gzip",
    }
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    media_type = media_type or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return Response(body, media_type=media_type, headers=headers)


def mount_spa(app: FastAPI, dist: Path) -> None:
    root = dist.resolve()
    index = root / "index.html"

    @app.post("/share-target", include_in_schema=False)
    def share_target() -> Response:
        """A share from another app that no service worker took (CHAT-PHONE-12).

        The worker answers this path itself. A phone whose worker is gone lands
        here: the body is never read, and the assistant says to share it again.
        """
        return RedirectResponse("/assistant?share_id=lost", status_code=303)

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str, request: Request) -> Response:
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404)
        if full_path:
            candidate = (root / full_path).resolve()
            # resolve() collapses ``..`` and symlinks; anything outside the
            # dist root falls through to index.html instead of being served.
            if candidate.is_relative_to(root) and candidate.is_file():
                return _file_response(candidate, request)
            # A bundle of an older build. The service worker of a console
            # left open over a deploy recovers from a 404 (it reports the
            # broken state and the console reloads), never from index.html.
            if HASHED_FILE.match(candidate.name):
                raise HTTPException(status_code=404)
        if not index.is_file():
            raise HTTPException(status_code=404)
        return _file_response(index, request)
