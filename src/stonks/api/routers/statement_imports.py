"""CSV statement imports (roadmap 23.17): map a broker's CSV export onto
trades, dividends and cash flows, preview it, import it into the tables a
broker connection fills, and undo an import. Another person's import is a
404, admins included. Column mappings can be saved under a name and are
used again for a file with the same headers. A person runs at most ``[api]
imports_at_once_per_person`` previews and imports at once (429 over it)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path, Query, Response

from stonks.api.deps import PageDep, PrincipalDep, ServicesDep, busy_slot, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.pagination import Page, page_of
from stonks.app.statement_imports import (
    SavedMappingRequest,
    SavedMappingView,
    StatementImportRequest,
    StatementImportService,
    StatementImportView,
    StatementPresetView,
    StatementPreview,
    SymbolMappingRequest,
    SymbolMappingView,
    UndoCheck,
)
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/statement-imports",
    tags=["statement-imports"],
    responses=PROBLEM_RESPONSES,
)

ImportId = Annotated[str, Path(max_length=64)]
MappingId = Annotated[str, Path(max_length=64)]
#: A preview or import holds one of the person's import slots (REQ-BOOKS-LIM-2).
_IMPORT_SLOT = busy_slot("import")


def _service(services: ServicesDep) -> StatementImportService:
    found = getattr(services, "statement_imports", None)
    return (
        found
        if isinstance(found, StatementImportService)
        else StatementImportService(services.context)
    )


@router.get("", response_model=Page[StatementImportView], operation_id="listStatementImports")
def list_statement_imports(
    services: ServicesDep, principal: PrincipalDep, page: PageDep
) -> Page[StatementImportView]:
    """Your CSV imports, newest first, undone ones included."""
    return page_of(_service(services).list(principal), page)


@router.get(
    "/presets", response_model=list[StatementPresetView], operation_id="listStatementPresets"
)
def list_statement_presets(
    services: ServicesDep, principal: PrincipalDep
) -> list[StatementPresetView]:
    """The broker exports Stonks reads without a column mapping (DEGIRO
    Transactions, Account statement and Portfolio), with where to find each."""
    return _service(services).presets(principal)


@router.post(
    "/preview",
    response_model=StatementPreview,
    operation_id="previewStatementImport",
    dependencies=[*needs(Permission.PORTFOLIO_MANAGE), _IMPORT_SLOT],
)
def preview_statement_import(
    body: StatementImportRequest, services: ServicesDep, principal: PrincipalDep
) -> StatementPreview:
    """Each row as new, duplicate or skipped, and the column mapping or the
    broker preset used (a known broker export is found from its headers,
    else the mapping is guessed from them). Writes nothing."""
    return _service(services).preview(principal, body)


@router.post(
    "",
    status_code=201,
    response_model=StatementImportView,
    operation_id="commitStatementImport",
    dependencies=[*needs(Permission.PORTFOLIO_MANAGE), _IMPORT_SLOT],
)
def commit_statement_import(
    body: StatementImportRequest, services: ServicesDep, principal: PrincipalDep
) -> StatementImportView:
    """Import the new rows (409 when every row is a duplicate or skipped)."""
    return _service(services).commit(principal, body)


@router.get(
    "/mappings", response_model=list[SavedMappingView], operation_id="listStatementMappings"
)
def list_statement_mappings(
    services: ServicesDep, principal: PrincipalDep
) -> list[SavedMappingView]:
    """Your saved column mappings, by name."""
    return _service(services).mappings(principal)


@router.post(
    "/mappings",
    status_code=201,
    response_model=SavedMappingView,
    operation_id="saveStatementMapping",
    dependencies=needs(Permission.PORTFOLIO_MANAGE),
)
def save_statement_mapping(
    body: SavedMappingRequest, services: ServicesDep, principal: PrincipalDep
) -> SavedMappingView:
    """Keep a column mapping under a name, with the header row of the file
    it reads. The next file with the same headers, sent with no mapping, is
    read with it (409 when the name is taken or 50
    are kept)."""
    return _service(services).save_mapping(principal, body)


@router.delete(
    "/mappings/{mapping_id}",
    status_code=204,
    operation_id="deleteStatementMapping",
    dependencies=needs(Permission.PORTFOLIO_MANAGE),
)
def delete_statement_mapping(
    mapping_id: MappingId, services: ServicesDep, principal: PrincipalDep
) -> Response:
    """Forget one of your saved mappings."""
    _service(services).delete_mapping(principal, mapping_id)
    return Response(status_code=204)


@router.get(
    "/{import_id}/undo-check", response_model=UndoCheck, operation_id="checkStatementImportUndo"
)
def check_statement_import_undo(
    import_id: ImportId, services: ServicesDep, principal: PrincipalDep
) -> UndoCheck:
    """What undoing this import changes besides its own rows: a later
    import that skipped some of them as already imported, or journal
    reviews on trades it opened. Empty: the undo needs no confirmation."""
    return _service(services).undo_check(principal, import_id)


@router.post(
    "/{import_id}/undo",
    response_model=StatementImportView,
    operation_id="undoStatementImport",
    dependencies=needs(Permission.PORTFOLIO_MANAGE),
)
def undo_statement_import(
    import_id: ImportId,
    services: ServicesDep,
    principal: PrincipalDep,
    confirm: Annotated[
        bool, Query(description="Undo even when the undo check names effects.")
    ] = False,
) -> StatementImportView:
    """Remove exactly the rows this import added and rebuild the holdings.
    409 naming each effect when a later import or a journal review depends
    on the rows, unless ``confirm`` is true."""
    return _service(services).undo(principal, import_id, confirm=confirm)


@router.post(
    "/symbols",
    response_model=SymbolMappingView,
    operation_id="mapStatementSymbol",
    dependencies=needs(Permission.PORTFOLIO_MANAGE),
)
def map_statement_symbol(
    body: SymbolMappingRequest, services: ServicesDep, principal: PrincipalDep
) -> SymbolMappingView:
    """Give an instrument no ticker was found for (an uncovered holding) a
    ticker by hand. Every imported row of yours with that ISIN or symbol
    and no ticker gets it, and the holdings are worked out again, without
    importing the file again (404 when no row of yours has it)."""
    return _service(services).map_symbol(principal, body)


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
