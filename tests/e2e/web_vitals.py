"""Web vitals as Chromium itself reports them, on a throttled phone.

Two callers share this module:

- ``tests/e2e/test_web_vitals.py`` holds what a browser measures the same way
  every time: layout shift, the number and size of Today's API calls, and the
  loading state behind a slow API. Those fail the build.
- ``tests/e2e/perf_check.py`` reports the timings (first and largest paint,
  interaction to next paint). Shared runners are noisy, so those only warn.

The numbers come from ``PerformanceObserver`` entries collected by
:data:`OBSERVER`, which runs before any page script. Layout shift follows the
standard session windows (at most 5 s long, closed by a 1 s gap,
https://web.dev/articles/cls) and leaves out shifts right after input.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

#: A mid-range phone: 360 to 412 px wide and a CPU four times slower than a
#: desktop (the Lighthouse mobile preset).
PHONE = {"width": 375, "height": 812}
PHONE_CPU = 4.0


@dataclass(frozen=True)
class Link:
    """A network as DevTools shapes it: round trip and download speed."""

    name: str
    rtt_ms: float
    down_kbps: float
    up_kbps: float


#: docs/design/ux-ease.md Targets.
FAST_4G = Link("Fast 4G", 60, 9000, 4500)
#: A phone on a mid-range 4G link that reaches home over Tailscale: the
#: tunnel adds its own hop to the round trip.
TAILSCALE_4G = Link("4G over Tailscale", 120, 4000, 2000)

#: Collects paints, layout shifts with what moved, and slow interactions.
OBSERVER = """
(() => {
  const v = (window.__vitals = { fcp: null, lcp: null, content: null, shifts: [], events: [] });
  const name = (n) => {
    if (!n) return '?';
    const el = n.nodeType === 1 ? n : n.parentElement;
    if (!el) return '?';
    const path = [];
    for (let e = el; e && path.length < 4; e = e.parentElement) {
      const cls = typeof e.className === 'string' ? e.className.trim().split(/\\s+/)[0] : '';
      path.unshift(e.localName + (cls ? '.' + cls : ''));
    }
    return path.join(' > ');
  };
  const watch = (type, each, extra = {}) =>
    new PerformanceObserver((list) => list.getEntries().forEach(each)).observe({
      type, buffered: true, ...extra,
    });
  // First content is the page's own heading, not the frame or the boot mark.
  const heading = new MutationObserver(() => {
    if (!document.querySelector('main#main h1')) return;
    heading.disconnect();
    requestAnimationFrame(() => (v.content = performance.now()));
  });
  heading.observe(document, { childList: true, subtree: true });
  watch('paint', (e) => {
    if (e.name === 'first-contentful-paint') v.fcp = e.startTime;
  });
  watch('largest-contentful-paint', (e) => {
    v.lcp = e.startTime;
    v.lcpElement = name(e.element);
  });
  watch('layout-shift', (e) => {
    if (e.hadRecentInput) return;
    v.shifts.push({
      at: e.startTime,
      value: e.value,
      moved: (e.sources || []).map(
        (s) => `${name(s.node)} y ${Math.round(s.previousRect.y)}->${Math.round(s.currentRect.y)}`
          + ` h ${Math.round(s.previousRect.height)}->${Math.round(s.currentRect.height)}`,
      ),
    });
  });
  watch('event', (e) => {
    if (e.interactionId) v.events.push({ id: e.interactionId, ms: e.duration, type: e.name });
  }, { durationThreshold: 16 });
})();
"""


def filled_script(test: str) -> str:
    """Runs after :data:`OBSERVER`: notes when the JavaScript ``test`` first
    holds, read as ``filled``."""
    return (
        "(() => { const done = new MutationObserver(() => {"
        f" if (!({test})) return; done.disconnect();"
        " requestAnimationFrame(() => (window.__vitals.filled = performance.now())); });"
        " done.observe(document, { childList: true, subtree: true, characterData: true }); })();"
    )


def layout_shift(shifts: Sequence[dict[str, Any]]) -> float:
    """Cumulative layout shift: the worst session window of the shifts."""
    worst = window = 0.0
    first = last = -math.inf
    for shift in sorted(shifts, key=lambda s: s["at"]):
        at = float(shift["at"])
        if at - last >= 1000 or at - first >= 5000:
            window, first = 0.0, at
        window += float(shift["value"])
        last = at
        worst = max(worst, window)
    return worst


def moved(shifts: Sequence[dict[str, Any]]) -> str:
    """What moved, biggest shift first, for a failure message."""
    ordered = sorted(shifts, key=lambda s: -float(s["value"]))
    return "\n".join(
        f"{s['value']:.3f} at {s['at']:.0f} ms: " + "; ".join(s["moved"]) for s in ordered
    )


def percentile_75(values: Sequence[float]) -> float:
    """The 75th percentile, nearest rank: the value Core Web Vitals judges."""
    if not values:
        raise ValueError("no values")
    ordered = sorted(values)
    return ordered[math.ceil(len(ordered) * 0.75) - 1]


def throttle(page: Any, link: Link | None, cpu: float = PHONE_CPU) -> Any:
    """Slow the page's CPU and, with ``link``, its network. Returns the
    DevTools session, so a caller can lift the limits again."""
    cdp = page.context.new_cdp_session(page)
    cdp.send("Emulation.setCPUThrottlingRate", {"rate": cpu})
    if link is not None:
        cdp.send("Network.enable")
        cdp.send(
            "Network.emulateNetworkConditions",
            {
                "offline": False,
                "latency": link.rtt_ms,
                "downloadThroughput": link.down_kbps * 1000 / 8,
                "uploadThroughput": link.up_kbps * 1000 / 8,
            },
        )
    return cdp


def slowest_interaction(events: Sequence[dict[str, Any]]) -> float:
    """The slowest interaction's time to the next paint, in milliseconds. One
    interaction (a tap) reports several events, and the longest one counts.
    Zero when every one finished within a frame, too fast to be reported."""
    return max((float(e["ms"]) for e in events), default=0.0)


def vitals(page: Any) -> dict[str, Any]:
    """What :data:`OBSERVER` collected so far on this page."""
    return page.evaluate("window.__vitals")
