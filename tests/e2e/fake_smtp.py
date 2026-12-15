"""A mail server on loopback that keeps what it gets, so a journey can read
the email a person would. It speaks the few SMTP commands ``smtplib`` sends
with no TLS and no sign-in, and delivers nothing."""

from __future__ import annotations

import socketserver
import threading
from email import message_from_bytes, policy
from email.message import EmailMessage


class _Session(socketserver.StreamRequestHandler):
    server: SmtpSink

    def _say(self, line: str) -> None:
        self.wfile.write(f"{line}\r\n".encode())

    def handle(self) -> None:
        self._say("220 e2e sink")
        while line := self.rfile.readline():
            verb = line.decode("utf-8", "replace").strip().split(" ", 1)[0].upper()
            if verb == "QUIT":
                self._say("221 bye")
                return
            if verb != "DATA":
                self._say("250 ok")
                continue
            self._say("354 go on")
            body = bytearray()
            while (part := self.rfile.readline()) and part.rstrip(b"\r\n") != b".":
                body += part[1:] if part.startswith(b"..") else part
            parsed = message_from_bytes(bytes(body), policy=policy.default)
            self.server.received.append(parsed)  # type: ignore[arg-type]
            self._say("250 kept")


class SmtpSink(socketserver.ThreadingTCPServer):
    daemon_threads = True

    def __init__(self) -> None:
        self.received: list[EmailMessage] = []
        super().__init__(("127.0.0.1", 0), _Session)
        threading.Thread(target=self.serve_forever, daemon=True).start()

    @property
    def port(self) -> int:
        return int(self.server_address[1])

    def texts(self) -> list[str]:
        """The plain text of every email so far, oldest first."""
        return [m.get_content() for m in list(self.received)]
