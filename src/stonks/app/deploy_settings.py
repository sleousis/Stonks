"""``[deploy]`` settings: automatic deploys on the home PC and the graceful
drain every restart uses (docs/design/auto-deploy.md, REQ-OPS-CD).

``home`` is the deployer's folder (``%LOCALAPPDATA%\\StonksDeploy``). Empty
means automatic deploys are off: the Deploys view says so and the app never
writes a command anywhere.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

__all__ = ["DeploySettings"]


class DeploySettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: The deploy home the deployer and the app share (state, history and
    #: the command inbox). Empty: automatic deploys are off.
    home: str = ""
    #: A drain not finished in this many minutes is lifted and the deploy
    #: put off with an alert; nothing is stopped (REQ-OPS-CD-10).
    drain_max_minutes: int = Field(default=10, ge=1, le=120)
    #: A drained app that nobody asks to exit lifts its own drain after this
    #: many minutes, so it is never left holding work (REQ-OPS-CD-10).
    drain_expiry_minutes: int = Field(default=15, ge=1, le=240)
    #: A trading run due within this many minutes blocks a restart (CD-8).
    trading_lead_minutes: int = Field(default=15, ge=0, le=240)
    #: Lab runs and other long jobs during a deploy: ``wait`` for them, or
    #: let them ``checkpoint`` after the current trial and resume (CD-49).
    long_jobs: Literal["wait", "checkpoint"] = "wait"
    #: Seconds a chat turn may run on before it pauses at its next step
    #: for a restart (CD-53).
    chat_turn_grace_seconds: int = Field(default=120, ge=0, le=1800)
    #: The Deploys view says the deployer is down when ``state.json`` is
    #: older than this many minutes.
    deployer_stale_minutes: int = Field(default=3, ge=1, le=120)
    #: Health warns when the deployer has not reported for this many
    #: minutes, or a deploy has been deferred or skipped this long (CD-39).
    health_deployer_minutes: int = Field(default=15, ge=1, le=1440)
    health_waiting_hours: int = Field(default=24, ge=1, le=720)
