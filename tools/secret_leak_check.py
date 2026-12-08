"""Prove no secret reaches a container's configuration or its logs.

The app reads each secret from a file named by ``<NAME>_FILE``
(``stonks.env_secrets``), so a container's environment holds only paths.
``docker inspect`` and the Docker API return that environment to anyone
who can reach the socket, and log viewers show raw container output, so
this check starts the image with a set of fake secrets as files and fails
when any fake value shows up in ``docker inspect`` or ``docker logs``. It
also proves the app really read the files: the fake API token must sign
in to ``/api/auth/me``.

    python tools/secret_leak_check.py run --image stonks:ci
    python tools/secret_leak_check.py scan CONTAINER... --secrets-dir DIR

Standard library only, so CI runs it without installing Stonks. The list
of names must match ``stonks.env_secrets.FILE_SECRETS`` (a unit test keeps
them in step).
"""

from __future__ import annotations

import argparse
import base64
import os
import secrets
import subprocess
import sys
import tempfile
import time
from collections.abc import Mapping, Sequence
from pathlib import Path

#: Every secret the app reads from ``<NAME>_FILE`` (``stonks.env_secrets``).
SECRET_NAMES: tuple[str, ...] = (
    "STONKS_SECRET_KEYS",
    "STONKS_METRICS_TOKEN",
    "STONKS_SMTP_PASSWORD",
    "STONKS_VAPID_PRIVATE_KEY",
    "STONKS_SNAPTRADE_CONSUMER_KEY",
    "STONKS_ASSISTANT_API_KEY",
    "STONKS_TELEGRAM_BOT_TOKEN",
    "STONKS_API_TOKEN",
    "EODHD_API_KEY",
    "ALPACA_API_KEY",
    "ALPACA_SECRET_KEY",
    "STONKS_IBKR_FLEX_TOKEN",
    "STONKS_CAPTCHA_SECRET",
    "STONKS_GOOGLE_CALENDAR_CLIENT_SECRET",
    "STONKS_MONITOR_TOKEN",
    "STONKS_MCP_TOKEN",
    "STONKS_LAB_WORKER_TOKEN",
    "STONKS_NOTIFY_WEBHOOK_URL",
)

#: Where the secret files are mounted in the container.
MOUNT = "/run/secrets/stonks"
CONTAINER = "stonks-leakcheck"


def fake_secrets(names: Sequence[str] = SECRET_NAMES) -> dict[str, str]:
    """A fresh, recognisable fake value per name, in a shape the app takes."""
    out: dict[str, str] = {}
    for name in names:
        tag = secrets.token_hex(12)
        if name == "STONKS_SECRET_KEYS":
            key = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()
            out[name] = f"leakcheck:{key}"
        elif name == "STONKS_NOTIFY_WEBHOOK_URL":
            out[name] = f"https://leakcheck.invalid/hook/{tag}"
        elif name == "STONKS_TELEGRAM_BOT_TOKEN":
            out[name] = f"123456:{tag}"
        else:
            out[name] = f"leakcheck-{tag}"
    return out


def needles(values: Mapping[str, str]) -> dict[str, str]:
    """Each string whose appearance is a leak, with the secret it belongs
    to. A key ring also leaks through its bare key part."""
    out: dict[str, str] = {}
    for name, value in values.items():
        out[value] = name
        if name == "STONKS_SECRET_KEYS":
            for part in value.split(","):
                out[part.split(":", 1)[-1].strip()] = name
    return out


def find_leaks(texts: Mapping[str, str], values: Mapping[str, str]) -> list[tuple[str, str]]:
    """``(where, secret name)`` for every fake value found in ``texts``
    (keyed by where the text came from). Never returns the value."""
    found: list[tuple[str, str]] = []
    for needle, name in needles(values).items():
        for where, text in texts.items():
            if needle and needle in text and (where, name) not in found:
                found.append((where, name))
    return found


def write_secret_files(values: Mapping[str, str], folder: Path) -> dict[str, str]:
    """Write one file per secret into ``folder``; return the container's
    ``<NAME>_FILE`` environment pointing at them."""
    folder.mkdir(parents=True, exist_ok=True)
    folder.chmod(0o755)
    env: dict[str, str] = {}
    for name, value in values.items():
        path = folder / name.lower()
        path.write_text(value + "\n", encoding="utf-8")
        path.chmod(0o644)  # the image runs as uid 10001
        env[f"{name}_FILE"] = f"{MOUNT}/{name.lower()}"
    return env


def _docker(*args: str, check: bool = True) -> str:
    done = subprocess.run(
        ["docker", *args], capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    if check and done.returncode != 0:
        raise RuntimeError(f"docker {args[0]} failed with exit {done.returncode}")
    return done.stdout + done.stderr


def collect(containers: Sequence[str]) -> dict[str, str]:
    """``docker inspect`` and ``docker logs`` text of each container."""
    texts: dict[str, str] = {}
    for name in containers:
        texts[f"{name}: docker inspect"] = _docker("inspect", name)
        texts[f"{name}: docker logs"] = _docker("logs", name, check=False)
    return texts


def _wait_healthy(name: str, seconds: int = 120) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        status = _docker("inspect", "-f", "{{.State.Health.Status}}", name).strip()
        if status == "healthy":
            return
        time.sleep(3)
    raise RuntimeError(f"{name} did not become healthy in {seconds}s")


_SIGN_IN = (
    "import urllib.request;"
    f"t=open('{MOUNT}/stonks_api_token').read().strip();"
    "r=urllib.request.Request('http://127.0.0.1:8000/api/auth/me',"
    "headers={'Authorization':'Bearer '+t});"
    "print(urllib.request.urlopen(r,timeout=10).status)"
)


def _report(found: list[tuple[str, str]]) -> int:
    for where, name in found:
        print(f"LEAK: {name} appears in {where}")
    if found:
        return 1
    print("no secret value in docker inspect or docker logs")
    return 0


def run(image: str) -> int:
    values = fake_secrets()
    with tempfile.TemporaryDirectory(prefix="stonks-leakcheck-") as tmp:
        folder = Path(tmp) / "secrets"
        env = write_secret_files(values, folder)
        args = ["run", "-d", "--name", CONTAINER, "-v", f"{folder}:{MOUNT}:ro"]
        for key, value in env.items():
            args += ["-e", f"{key}={value}"]
        _docker("rm", "-f", CONTAINER, check=False)
        _docker(*args, image)
        try:
            _wait_healthy(CONTAINER)
            status = _docker("exec", CONTAINER, "python", "-c", _SIGN_IN).strip()
            if status != "200":
                print("the API token from its file did not sign in (got a non-200 answer)")
                return 1
            print("the API token was read from its file and signs in")
            return _report(find_leaks(collect([CONTAINER]), values))
        finally:
            print(_tail(_docker("logs", CONTAINER, check=False), values))
            _docker("rm", "-f", CONTAINER, check=False)


def _tail(logs: str, values: Mapping[str, str], lines: int = 20) -> str:
    text = "\n".join(logs.splitlines()[-lines:])
    for needle in needles(values):
        if needle:
            text = text.replace(needle, "***")
    return text


def scan(containers: Sequence[str], secrets_dir: Path) -> int:
    """Check running containers against the secret files in ``secrets_dir``
    (one file per secret, named after it in lower case)."""
    values: dict[str, str] = {}
    for name in SECRET_NAMES:
        path = secrets_dir / name.lower()
        if path.is_file():
            value = path.read_text(encoding="utf-8").strip()
            if value:
                values[name] = value
    return _report(find_leaks(collect(containers), values))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="secret_leak_check", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p_run = sub.add_parser("run", help="start the image with fake secret files and check it")
    p_run.add_argument("--image", required=True)
    p_scan = sub.add_parser("scan", help="check running containers against secret files")
    p_scan.add_argument("containers", nargs="+")
    p_scan.add_argument("--secrets-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "run":
        return run(args.image)
    return scan(args.containers, args.secrets_dir)


if __name__ == "__main__":
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    sys.exit(main())
