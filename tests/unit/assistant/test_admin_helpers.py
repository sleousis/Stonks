"""Remote model detection, account masking and the default-model eval gate
(CHAT-PRIV-1, CHAT-OBS-8)."""

from __future__ import annotations

from stonks.app.assistant_chat_admin import mask_accounts, remote_host
from stonks.assistant.eval_gate import baseline_allows


def test_local_models_need_no_acceptance():
    assert remote_host("http://127.0.0.1:11434", "qwen3.5:9b") is None
    assert remote_host("http://192.168.1.20:11434/v1", "qwen3.5:9b") is None
    assert remote_host("http://ollama:11434", "qwen3.5:9b") is None
    assert remote_host("http://[::1]:11434", "qwen3.5:9b") is None
    assert remote_host(None, "x") is None


def test_public_hosts_and_cloud_models_are_remote():
    assert remote_host("http://8.8.8.8:11434", "qwen3.5:9b") == "8.8.8.8"
    assert remote_host("http://127.0.0.1:11434", "gpt-oss:120b-cloud") == "127.0.0.1"


def test_account_numbers_keep_their_last_four():
    assert mask_accounts("account U12345678 and 987654321") == "account *****5678 and *****4321"
    assert mask_accounts("bought 100 at 23.5") == "bought 100 at 23.5"


def test_ibans_keep_their_last_four_grouped_or_not():
    """CHAT-PRIV-12: an IBAN, with or without spaces, keeps its last four."""
    assert mask_accounts("pay GB29NWBK60161331926819 now") == "pay ******************6819 now"
    assert mask_accounts("to DE89 3704 0044 0532 0130 00.") == "to " + "*" * 18 + "3000."
    # ordinary words and tickers are left alone
    assert mask_accounts("US10Y AB12 CDEF and AAPL.US") == "US10Y AB12 CDEF and AAPL.US"


def test_the_default_model_needs_an_eval_no_worse_than_the_current_one():
    entries = [
        {"model": "a", "pass_rate": 0.9, "tool_call_validity": 0.95, "run_at": "2026-12-01"},
        {"model": "b", "pass_rate": 0.92, "tool_call_validity": 0.97, "run_at": "2026-12-02"},
        {"model": "c", "pass_rate": 0.8, "tool_call_validity": 0.99, "run_at": "2026-12-02"},
    ]
    assert baseline_allows(entries, "b", "a") is None
    assert "pass rate" in (baseline_allows(entries, "c", "a") or "")
    assert "No eval" in (baseline_allows(entries, "d", "a") or "")
