"""Request metrics per route and route group (REQ-API-OPS-2, REQ-OPS-OBS-6,
REQ-QUAL-OBS-4): rate, errors, latency and saturation, with bounded labels."""

from __future__ import annotations

import pytest

from stonks.app.http_metrics import HttpMetrics, route_group


@pytest.mark.parametrize(
    ("template", "group"),
    [
        ("/api/lab/runs/{run_id}", "lab"),
        ("/api/health", "health"),
        ("/metrics", "metrics"),
        ("unmatched", "unmatched"),
        ("console", "console"),
    ],
)
def test_route_group_is_the_first_part_after_api(template, group):
    assert route_group(template) == group


class Ticker:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_counts_and_latency_per_route_and_status():
    metrics = HttpMetrics(clock=Ticker())
    metrics.observe("GET", "/api/jobs/{job_id}", 200, 0.02)
    metrics.observe("GET", "/api/jobs/{job_id}", 200, 0.03)
    metrics.observe("GET", "/api/jobs/{job_id}", 404, 0.001)
    text = metrics.render()
    labels = 'group="jobs",method="GET",route="/api/jobs/{job_id}"'
    assert f'stonks_http_requests_total{{{labels},status="200"}} 2' in text
    assert f'stonks_http_requests_total{{{labels},status="404"}} 1' in text
    assert f'stonks_http_request_duration_seconds_count{{{labels},status_class="2xx"}} 2' in text
    assert f'stonks_http_request_duration_seconds_count{{{labels},status_class="4xx"}} 1' in text
    assert 'le="0.025"' in text and 'le="+Inf"' in text


def test_errors_by_status_class_per_group():
    metrics = HttpMetrics(clock=Ticker())
    metrics.observe("GET", "/api/jobs", 503, 0.1)
    metrics.observe("POST", "/api/jobs", 500, 0.1)
    metrics.observe("GET", "/api/jobs", 404, 0.1)
    metrics.observe("GET", "/api/jobs", 200, 0.1)
    text = metrics.render()
    assert 'stonks_http_errors_total{group="jobs",status_class="5xx"} 2' in text
    assert 'stonks_http_errors_total{group="jobs",status_class="4xx"} 1' in text


def test_recent_p50_and_p95_per_group_forget_old_requests():
    clock = Ticker()
    metrics = HttpMetrics(clock=clock, window_seconds=300)
    metrics.observe("GET", "/api/jobs", 200, 9.0)
    clock.now += 301
    for ms in range(1, 101):
        metrics.observe("GET", "/api/jobs", 200, ms / 1000)
    text = metrics.render()
    line = {
        q: float(row.rsplit(" ", 1)[1])
        for q in ("0.5", "0.95")
        for row in text.splitlines()
        if row.startswith("stonks_http_latency_recent_seconds{") and f'quantile="{q}"' in row
    }
    assert line["0.5"] == pytest.approx(0.0505, abs=0.001)
    assert line["0.95"] == pytest.approx(0.095, abs=0.001)


def test_a_stream_counts_but_stays_out_of_the_latency():
    metrics = HttpMetrics(clock=Ticker())
    metrics.observe("GET", "/api/jobs/{job_id}/events", 200, 600.0, stream=True)
    text = metrics.render()
    assert "stonks_http_requests_total{" in text
    assert "stonks_http_request_duration_seconds_count{" not in text


def test_saturation_comes_from_the_caller():
    text = HttpMetrics(clock=Ticker()).render(
        in_progress=3, streams=2, lanes={"lake_write": (4, 12.5)}
    )
    assert "stonks_http_requests_in_progress 3" in text
    assert "stonks_http_streams_open 2" in text
    assert 'stonks_lane_waiting{lane="lake_write"} 4' in text
    assert 'stonks_lane_oldest_wait_seconds{lane="lake_write"} 12.5' in text


def test_an_unknown_method_never_makes_a_new_label():
    metrics = HttpMetrics(clock=Ticker())
    metrics.observe("BREW", "unmatched", 405, 0.001)
    assert 'method="OTHER"' in metrics.render()


def test_times_of_a_status_for_the_spike_alert():
    clock = Ticker()
    metrics = HttpMetrics(clock=clock)
    metrics.observe("GET", "/api/jobs", 429, 0.001)
    clock.now += 400
    metrics.observe("GET", "/api/jobs", 429, 0.001)
    assert metrics.limited_between(clock.now - 300, clock.now) == 1
    assert metrics.limited_between(0, clock.now) == 2
