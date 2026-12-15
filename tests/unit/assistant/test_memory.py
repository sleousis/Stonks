"""Free memory readings for the check before a model load (CHAT-MODEL-16)."""

from __future__ import annotations

import subprocess

from stonks.assistant import memory

MB = 1024**2


def test_free_gpu_sums_the_free_memory_of_every_card() -> None:
    assert memory.parse_gpu_free("8000\n 2000 \n") == 10_000 * MB
    assert memory.parse_gpu_free("[N/A]\n") is None
    assert memory.parse_gpu_free("") is None


def test_free_gpu_runs_nvidia_smi_hidden_and_reads_free_memory() -> None:
    seen: list[list[str]] = []

    def run(args: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
        seen.append(args)
        return subprocess.CompletedProcess(args, 0, stdout="4096\n", stderr="")

    assert memory.free_gpu_bytes(exe="nvidia-smi", run=run) == 4096 * MB
    assert seen == [["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"]]


def test_free_gpu_is_none_without_a_card_or_on_any_failure() -> None:
    def failing(args: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
        raise OSError("no driver")

    def exits(args: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, 9, stdout="", stderr="NVML error")

    assert memory.free_gpu_bytes(exe="nvidia-smi", run=failing) is None
    assert memory.free_gpu_bytes(exe="nvidia-smi", run=exits) is None
    assert memory.free_gpu_bytes(exe=None) is None
