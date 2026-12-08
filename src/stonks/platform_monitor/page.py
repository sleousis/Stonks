"""The tailnet fallback page: the platform detail as one plain HTML page, for
admins while the app (and so the console's Platform tab) is down.

``GET /page`` on the monitor, published with ``tailscale serve`` (never
Funnel). The server lets in only the tailnet logins named in
``fallback_logins``. The page holds no token and no script (its CSP allows
none), reloads itself with a meta refresh, escapes every value and redacts
every log line, and never shows a host path. Nothing on it changes
anything: there is no restart or shell button (a restart there would skip
the drain).
"""

from __future__ import annotations

from datetime import UTC, datetime
from html import escape
from typing import Any

from stonks.platform_monitor.board import board_json
from stonks.platform_monitor.collector import Collector
from stonks.platform_monitor.redact import redact
from stonks.platform_monitor.sources.logs import LogsSource

__all__ = ["CSP", "render_page"]

#: No script, no outside resource, no framing, no form.
CSP = (
    "default-src 'none'; style-src 'unsafe-inline'; img-src 'none'; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
_LOG_LINES = 30

_STYLE = """
:root{color-scheme:light dark;--ink:#1d1b18;--muted:#6b665e;--rule:#d9d4ca;--bg:#f7f4ee;
--up:#2f6b3a;--degraded:#8a5a00;--down:#a1261b;--off:#6b665e}
@media (prefers-color-scheme:dark){:root{--ink:#ece7dd;--muted:#a39d92;--rule:#3a3631;
--bg:#161412;--up:#7cc48a;--degraded:#e0b050;--down:#ef7a6c;--off:#a39d92}}
*{box-sizing:border-box}body{margin:0;padding:16px;background:var(--bg);color:var(--ink);
font:15px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif;max-width:1100px}
h1{font-size:20px;margin:0 0 4px}h2{font-size:15px;margin:24px 0 8px;text-transform:uppercase;
letter-spacing:.06em;color:var(--muted)}p.meta{color:var(--muted);margin:0 0 16px}
.parts{display:grid;gap:8px;grid-template-columns:repeat(auto-fill,minmax(230px,1fr))}
.part{border:1px solid var(--rule);border-radius:6px;padding:10px 12px}
.state{font-weight:600;text-transform:capitalize}.up{color:var(--up)}
.degraded,.unknown{color:var(--degraded)}.down{color:var(--down)}.off{color:var(--off)}
ul{margin:4px 0 0;padding-left:18px;color:var(--muted)}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
th,td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--rule);vertical-align:top}
th{color:var(--muted);font-weight:500}.wrap{overflow-x:auto}
pre{white-space:pre-wrap;word-break:break-word;font:12px/1.5 ui-monospace,Consolas,monospace;
border:1px solid var(--rule);border-radius:6px;padding:8px;margin:0}
.strip{display:grid;gap:8px;grid-template-columns:repeat(auto-fill,minmax(140px,1fr))}
.fig{border:1px solid var(--rule);border-radius:6px;padding:8px 10px}
.fig b{display:block;font-size:20px;font-variant-numeric:tabular-nums}
.fig span{color:var(--muted);font-size:13px}
"""


def _fmt(value: Any, unit: str = "", digits: int = 1) -> str:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return "–"
    return f"{value:.{digits}f}{unit}"


def _fig(label: str, value: str) -> str:
    return f'<div class="fig"><b>{escape(value)}</b><span>{escape(label)}</span></div>'


def render_page(collector: Collector, secrets: tuple[str, ...] = (), refresh: int = 30) -> str:
    """The whole document, from the collector's last pass."""
    snap = collector.snapshot()
    now = collector.clock()
    parts = collector.parts_now()
    board = board_json(parts, now, collector.updating())
    readings = snap.readings

    def clean(text: Any) -> str:
        return escape(redact(str(text), secrets))

    out: list[str] = [
        "<!DOCTYPE html>",
        '<html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        f'<meta http-equiv="refresh" content="{int(refresh)}">',
        '<meta name="robots" content="noindex">',
        "<title>Stonks platform</title>",
        f"<style>{_STYLE}</style></head><body>",
        "<h1>Stonks platform</h1>",
        '<p class="meta">Read only. Overall: '
        f'<span class="state {escape(board["overall"])}">{escape(board["overall"])}</span>'
        + (" · an update is in progress" if board["updating"] else "")
        + f" · {escape(datetime.fromtimestamp(now, tz=UTC).strftime('%Y-%m-%d %H:%M:%S UTC'))}"
        "</p>",
        "<h2>Parts</h2>",
        '<div class="parts">',
    ]
    for key, part in parts.items():
        comp = board["components"][key]
        reasons = "".join(f"<li>{clean(r)}</li>" for r in part.reasons)
        out.append(
            f'<div class="part"><div>{escape(comp["name"])}: '
            f'<span class="state {escape(part.state)}">{escape(part.state)}</span></div>'
            f"<div>{escape(comp['message'])}</div>"
            + (f"<ul>{reasons}</ul>" if reasons else "")
            + "</div>"
        )
    out.append("</div>")

    host = readings.get("host")
    if host is not None and host.ok:
        m = host.metrics
        figs = [
            _fig("CPU", _fmt(m.get("host.cpu_pct"), " %", 0)),
            _fig("RAM used", _fmt(m.get("host.ram_used_pct"), " %", 0)),
            _fig("RAM free", _fmt(m.get("host.ram_available_gb"), " GB")),
        ]
        if "host.vm_rss_gb" in m:
            figs.append(_fig("WSL VM", _fmt(m.get("host.vm_rss_gb"), " GB")))
        for disk in host.detail.get("disks") or []:
            if isinstance(disk, dict):
                figs.append(
                    _fig(f"Disk {disk.get('key')} free", _fmt(disk.get("free_pct"), " %", 0))
                )
        clock = readings.get("clock")
        if clock is not None and clock.ok and "clock.skew_seconds" in clock.metrics:
            figs.append(_fig("Clock skew", _fmt(clock.metrics["clock.skew_seconds"], " s", 2)))
        out += ["<h2>Server</h2>", '<div class="strip">', *figs, "</div>"]
        procs = [p for p in host.detail.get("processes") or [] if isinstance(p, dict)]
        if procs:
            rows = "".join(
                f"<tr><td>{clean(p.get('name'))}</td><td>{_fmt(p.get('count'), '', 0)}</td>"
                f"<td>{_fmt(p.get('rss_mb'), ' MB', 0)}</td></tr>"
                for p in procs
            )
            out.append(
                '<div class="wrap"><table><tr><th>Program</th><th>Running</th>'
                f"<th>Memory</th></tr>{rows}</table></div>"
            )

    gpu = readings.get("gpu")
    if gpu is not None and gpu.ok and gpu.available:
        rows = "".join(
            f"<tr><td>{_fmt(c.get('util_pct'), ' %', 0)}</td>"
            f"<td>{_fmt(c.get('vram_used_mb'), '', 0)} / {_fmt(c.get('vram_total_mb'), ' MB', 0)}"
            f"</td><td>{_fmt(c.get('temp_c'), ' °C', 0)}</td></tr>"
            for c in gpu.detail.get("cards") or []
            if isinstance(c, dict)
        )
        out += [
            "<h2>Graphics card</h2>",
            '<div class="wrap"><table><tr><th>Use</th><th>Memory</th><th>Temperature</th></tr>',
            rows,
            "</table></div>",
        ]

    box = readings.get("containers")
    if box is not None and box.ok:
        rows = "".join(
            f"<tr><td>{clean(r.get('service'))}</td><td>{clean(r.get('state'))}</td>"
            f"<td>{clean(r.get('health') or '–')}</td><td>{_fmt(r.get('cpu_pct'), ' %', 0)}</td>"
            f"<td>{_fmt(r.get('mem_pct'), ' %', 0)}</td>"
            f"<td>{_fmt(r.get('restarts_24h'), '', 0)}</td></tr>"
            for r in box.detail.get("services") or []
            if isinstance(r, dict)
        )
        out += [
            "<h2>Containers</h2>",
            '<div class="wrap"><table><tr><th>Service</th><th>State</th><th>Health</th>'
            "<th>CPU</th><th>RAM of limit</th><th>Starts 24 h</th></tr>",
            rows,
            "</table></div>",
        ]

    logs = collector.sources.get("logs")
    if isinstance(logs, LogsSource):
        out.append("<h2>Recent errors</h2>")
        for spec in collector.settings.log_files:
            lines = logs.tail(spec.name, level="error", limit=_LOG_LINES)
            body = "\n".join(clean(x) for x in lines) or "No errors in the last lines."
            out.append(f"<p>{escape(spec.name)}</p><pre>{body}</pre>")

    out.append("</body></html>")
    return "\n".join(out)
