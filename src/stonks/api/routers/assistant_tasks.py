"""Your repeated tasks for the assistant (CHAT-TASK): a saved question, a
schedule and an optional condition. Each run is a read-only chat turn of its
own. Another person's task is a 404, admins included."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path, Response

from stonks.api.deps import PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.assistant_tasks import (
    TaskRunsView,
    TasksPause,
    TaskStarted,
    TasksView,
    TaskView,
    TaskWrite,
)
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/assistant/tasks",
    tags=["assistant"],
    responses=PROBLEM_RESPONSES,
)

TaskId = Annotated[str, Path(max_length=64)]


@router.get("", response_model=TasksView, operation_id="getAssistantTasks")
def get_tasks(services: ServicesDep, principal: PrincipalDep) -> TasksView:
    """Your tasks, oldest first, each with its next and last run, and
    whether you paused them all."""
    return services.assistant_tasks.view(principal)


@router.post(
    "",
    status_code=201,
    response_model=TaskView,
    operation_id="createAssistantTask",
    dependencies=needs(Permission.NOTIFICATIONS_MANAGE),
)
def create_task(body: TaskWrite, services: ServicesDep, principal: PrincipalDep) -> TaskView:
    """A new task: a question, when to ask it (a time of your day, or around
    an exchange's open or close) and, if you like, a condition for telling
    you. It only reads, and it can never place, draft or approve an order."""
    return services.assistant_tasks.create(principal, body)


@router.put(
    "/pause",
    response_model=TasksView,
    operation_id="pauseAssistantTasks",
    dependencies=needs(Permission.NOTIFICATIONS_MANAGE),
)
def pause_tasks(body: TasksPause, services: ServicesDep, principal: PrincipalDep) -> TasksView:
    """Pause all your tasks and briefings, or go on from now. Times that
    passed while paused are not caught up."""
    return services.assistant_tasks.set_paused(principal, body)


@router.put(
    "/{task_id}",
    response_model=TaskView,
    operation_id="changeAssistantTask",
    dependencies=needs(Permission.NOTIFICATIONS_MANAGE),
)
def change_task(
    task_id: TaskId, body: TaskWrite, services: ServicesDep, principal: PrincipalDep
) -> TaskView:
    """Replace the task's question, schedule and condition, or turn it on or off."""
    return services.assistant_tasks.change(principal, task_id, body)


@router.delete(
    "/{task_id}",
    status_code=204,
    response_class=Response,
    operation_id="deleteAssistantTask",
    dependencies=needs(Permission.NOTIFICATIONS_MANAGE),
)
async def delete_task(task_id: TaskId, services: ServicesDep, principal: PrincipalDep) -> Response:
    """Delete the task and its history. The chats with its answers stay."""
    await services.assistant_tasks.delete(principal, task_id)
    return Response(status_code=204)


@router.get("/{task_id}/runs", response_model=TaskRunsView, operation_id="listAssistantTaskRuns")
def list_task_runs(task_id: TaskId, services: ServicesDep, principal: PrincipalDep) -> TaskRunsView:
    """The task's last runs, newest first: told, quiet, failed, missed or
    stopped, with the reason and the chat."""
    return services.assistant_tasks.runs(principal, task_id)


@router.post(
    "/{task_id}/run",
    status_code=202,
    response_model=TaskStarted,
    operation_id="runAssistantTask",
    dependencies=needs(Permission.NOTIFICATIONS_MANAGE),
)
async def run_task(task_id: TaskId, services: ServicesDep, principal: PrincipalDep) -> TaskStarted:
    """Run the task once now. It counts as one of your messages, its
    schedule stays as it is, and the answer is in the chat this returns."""
    return await services.assistant_tasks.run_now(principal, task_id)


MOUNTS = (Mount(router),)
