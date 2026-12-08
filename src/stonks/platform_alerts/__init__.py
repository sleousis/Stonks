"""Platform warnings for admins, from the native platform monitor.

The ``platform_alerts`` scheduler job reads ``stonks-monitor``'s
``GET /alerts`` on loopback and sends each warning (RAM, disk filling or
trending full, VRAM, GPU heat, log error spikes, clock drift, a container
near its memory limit) and the stale-backup warning to the admins through
the notify routing, once per episode, with a "back to normal" note when it
clears. Critical alerts are not sent here: the status page (Gatus) sends
them through Telegram, so they arrive when the app itself is dead. Nothing
new is sent while the deployer is updating (docs/monitoring.md "Alerts").
"""
