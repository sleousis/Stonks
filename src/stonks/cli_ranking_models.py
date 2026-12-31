"""``stonks factors ranking-model``: trained ranking models, each one a
factor for a ranking system (REQ-LEAD-RANK-18). Mounted by
:mod:`stonks.cli_factors`.

A model is saved as a recipe in a JSON file, for example::

    {"factors": "alpha158", "universe_id": "sp500",
     "first_cutoff": "2015-12-31", "last_cutoff": "2024-12-31",
     "every_months": 12, "train_years": 5, "horizon_bars": 21}

``train`` fits one version per cutoff. Then put the model's id in a ranking
system: ``{"factor": "rkm_..."}``."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import typer
from rich.table import Table

from stonks import cli_app_writes as app_writes
from stonks import cli_common
from stonks.cli_calendars import call, cli_principal
from stonks.cli_common import JSON_FLAG, console, print_json, require_day
from stonks.cli_forward import through_app

app = typer.Typer(
    help="Trained ranking models, used as factors in a ranking system", no_args_is_help=True
)

_USER = typer.Option(None, "--user", help="act as this user (email or id); default: the owner")
_RECIPE = typer.Option(..., "--recipe", help="a JSON file with what it learns from")


def read_recipe(file: Path) -> dict[str, Any]:
    """The recipe in ``file``."""
    try:
        body = json.loads(file.read_text(encoding="utf-8"))
    except OSError as exc:
        raise typer.BadParameter(f"cannot read {file}: {exc}", param_hint="--recipe") from None
    except json.JSONDecodeError as exc:
        raise typer.BadParameter(f"not JSON: {exc}", param_hint="--recipe") from None
    if not isinstance(body, dict):
        raise typer.BadParameter("must hold a JSON object", param_hint="--recipe")
    return body


@contextmanager
def _service() -> Iterator[tuple[Any, Any]]:
    from stonks.app.ranking_models import RankingModelService

    context = cli_common.shell_context(migrate_lake=True)
    yield context, RankingModelService(context)


def _print(model: Any) -> None:
    console.print(f"{model.id}  {model.name}  ({model.untrained} versions to train)")
    table = Table(title="versions")
    for col in ("data up to", "scores from", "status", "names", "rows", "note"):
        table.add_column(col)
    for v in model.versions:
        table.add_row(
            str(v.data_end),
            str(v.usable_from) if v.status == "ready" else "-",
            v.status,
            "-" if v.names is None else str(v.names),
            "-" if v.rows is None else f"{v.rows:,}",
            v.error or "",
        )
    console.print(table)


@app.command("list")
def list_models(user: str | None = _USER, as_json: bool = JSON_FLAG) -> None:
    """Your ranking models."""
    with _service() as (context, service):
        models = call(lambda: service.models(cli_principal(context, user)))
    if as_json:
        print_json(models)
        return
    if not models:
        console.print("no ranking models")
        return
    table = Table(title="ranking models")
    for col in ("id", "name", "versions", "to train", "newest data"):
        table.add_column(col)
    for m in models:
        ready = [v for v in m.versions if v.status == "ready"]
        newest = str(ready[-1].data_end) if ready else "-"
        table.add_row(m.id, m.name, str(len(ready)), str(m.untrained), newest)
    console.print(table)


@app.command("show")
def show(
    model_id: str = typer.Argument(...), user: str | None = _USER, as_json: bool = JSON_FLAG
) -> None:
    """One ranking model with its dated versions."""
    with _service() as (context, service):
        model = call(lambda: service.get(cli_principal(context, user), model_id))
    if as_json:
        print_json(model)
        return
    _print(model)


@app.command("save")
@through_app(app_writes.ranking_model_save)
def save(
    name: str = typer.Argument(..., help="a name, unique among your ranking models"),
    recipe: Path = _RECIPE,
    user: str | None = _USER,
) -> None:
    """Save a ranking model's recipe. Train it next."""
    from stonks.app.ranking_models import RankingModelCreate

    body = call(
        lambda: RankingModelCreate.model_validate({"name": name, "recipe": read_recipe(recipe)})
    )
    with _service() as (context, service):
        saved = call(lambda: service.create(cli_principal(context, user), body))
    console.print(f"saved {saved.id} ({saved.name}), {saved.untrained} versions to train")


@app.command("train")
@through_app(app_writes.ranking_model_train)
def train(
    model_id: str = typer.Argument(...),
    through: str | None = typer.Option(
        None, "--through", help="move the last cutoff to this day first (YYYY-MM-DD)"
    ),
    user: str | None = _USER,
) -> None:
    """Train the versions the model still misses, one per cutoff."""
    from stonks.app.ranking_models import RankingModelTrain

    body = RankingModelTrain(through=require_day(through, "--through") if through else None)
    with _service() as (context, service):
        _print(call(lambda: service.train(cli_principal(context, user), model_id, body)))


@app.command("delete")
@through_app(app_writes.ranking_model_delete)
def delete(model_id: str = typer.Argument(...), user: str | None = _USER) -> None:
    """Delete a ranking model and its versions."""
    with _service() as (context, service):
        call(lambda: service.delete(cli_principal(context, user), model_id))
    console.print(f"deleted {model_id}")
