"""``stonks-monitor``: the platform watcher that runs outside the app.

It reads the host (CPU, RAM, disks, the WSL VM), the GPU, the containers
(through ``monitor-bridge``), the clock skew of the VM, native log files and
the auto deployer's state, keeps 7 days of history in its own SQLite file
and serves a token-protected board in the shape of the app's
``GET /api/status/components`` for the status page (docs/monitoring.md).

Rules this package keeps:

- It only reads. It never starts, stops or restarts anything.
- It imports only the standard library, ``psutil``, ``pydantic`` and, when
  installed, ``pynvml`` (``nvidia-ml-py``), so it runs from its own small
  install and a bad app release cannot take its watcher down. A test
  enforces the import set.
- Any child program runs with ``CREATE_NO_WINDOW`` (``hidden.py``).
- The board carries states and fixed sentences only, never figures, names,
  hosts or log text.
"""
