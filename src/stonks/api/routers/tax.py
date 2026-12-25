"""Tax settings, specific-lot picks, yearly tax exports and the open-lot
report per portfolio, and FX rate reads (roadmap 20.5, 13.12). Every portfolio is one of yours (404
otherwise). CSV routes answer ``text/csv`` as an attachment."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel

from stonks.api.deps import (
    PageDep,
    PortfolioIdDep,
    PrincipalDep,
    ServicesDep,
    busy_slot,
    client_ip,
    needs,
)
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.etag import PreconditionsDep
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.errors import ValidationError
from stonks.app.pagination import Page, page_of
from stonks.app.tax import (
    DividendYearView,
    LotPicksUpdate,
    LotPickView,
    TaxPreviewView,
    TaxService,
    TaxSettingsChangeView,
    TaxSettingsUpdate,
    TaxSettingsView,
    TaxYearView,
)
from stonks.app.tax_files import TaxFileView, TaxYearDataView
from stonks.auth import Permission
from stonks.core.jurisdictions import Jurisdiction

router = APIRouter(
    route_class=SafeJSONRoute, prefix="/api/tax", tags=["tax"], responses=PROBLEM_RESPONSES
)
#: A tax CSV holds one of the person's export slots (REQ-BOOKS-LIM-2).
_EXPORT_SLOT = busy_slot("export")
fx_router = APIRouter(
    route_class=SafeJSONRoute, prefix="/api/fx", tags=["fx"], responses=PROBLEM_RESPONSES
)

_CSV: dict[int | str, dict[str, Any]] = {
    200: {
        "description": "A CSV file with a header row",
        "content": {"text/csv": {"schema": {"type": "string", "format": "binary"}}},
    }
}

Year = Annotated[int, Query(ge=1900, le=2200, description="Calendar year, e.g. 2025")]


def _service(services: ServicesDep) -> TaxService:
    return TaxService(services.context)


def _csv(body: str, name: str) -> Response:
    return Response(
        content=body.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/settings", response_model=TaxSettingsView, operation_id="getTaxSettings")
def get_tax_settings(
    services: ServicesDep, portfolio_id: PortfolioIdDep, tags: PreconditionsDep
) -> TaxSettingsView:
    """Base currency, jurisdiction, lot method and wash sale switch of one
    of your portfolios (defaults when never set), with their ``ETag`` for
    ``If-Match`` on a change (REQ-API-WRITE-3)."""
    return tags.tag(_service(services).settings(portfolio_id))


@router.put(
    "/settings",
    response_model=TaxSettingsView,
    operation_id="updateTaxSettings",
    dependencies=needs(Permission.PORTFOLIO_MANAGE),
)
def update_tax_settings(
    services: ServicesDep,
    principal: PrincipalDep,
    portfolio_id: PortfolioIdDep,
    body: TaxSettingsUpdate,
    request: Request,
    tags: PreconditionsDep,
) -> TaxSettingsView:
    """Change the fields you send. Audited. 412 when ``If-Match`` names an
    older version."""
    tags.check(lambda: _service(services).settings(portfolio_id))
    return tags.tag(
        _service(services).update_settings(principal, portfolio_id, body, ip=client_ip(request))
    )


@router.get(
    "/settings/preview",
    response_model=TaxSettingsChangeView,
    operation_id="previewTaxSettings",
    dependencies=needs(Permission.PORTFOLIO_MANAGE),
)
def preview_tax_settings(
    services: ServicesDep,
    principal: PrincipalDep,
    portfolio_id: PortfolioIdDep,
    base_currency: Annotated[str | None, Query(pattern=r"^[A-Z]{3}$")] = None,
    jurisdiction: Jurisdiction | None = None,
    lot_method: Literal["fifo", "specific"] | None = None,
    wash_sales: bool | None = None,
    domicile: Literal["domiciled", "non_domiciled"] | None = None,
) -> TaxSettingsChangeView:
    """Before you save a change of the tax settings: the past sales it
    computes anew, each with its gain before and after, and what it does to
    each year's estimated tax. Nothing is saved."""
    body = TaxSettingsUpdate(
        base_currency=base_currency,
        jurisdiction=jurisdiction,
        lot_method=lot_method,
        wash_sales=wash_sales,
        domicile=domicile,
    )
    return _service(services).preview_settings(principal, portfolio_id, body)


@router.get("/lots/picks", response_model=Page[LotPickView], operation_id="listTaxLotPicks")
def list_tax_lot_picks(
    services: ServicesDep,
    portfolio_id: PortfolioIdDep,
    page: PageDep,
    sell_fill_id: int | None = None,
) -> Page[LotPickView]:
    """The specific lots each sell closes (used with lot_method specific)."""
    return page_of(_service(services).picks(portfolio_id, sell_fill_id), page)


@router.put(
    "/lots/picks",
    response_model=list[LotPickView],
    operation_id="setTaxLotPicks",
    dependencies=needs(Permission.PORTFOLIO_MANAGE),
)
def set_tax_lot_picks(
    services: ServicesDep,
    principal: PrincipalDep,
    portfolio_id: PortfolioIdDep,
    body: LotPicksUpdate,
    request: Request,
) -> list[LotPickView]:
    """Replace the lots one sell fill closes (an empty list clears them).
    The buys must be this portfolio's, the same ticker, filled before the
    sell, and fit the sell's and each buy's quantity. Audited."""
    return _service(services).set_picks(principal, portfolio_id, body, ip=client_ip(request))


@router.get(
    "/exports/gains",
    dependencies=[_EXPORT_SLOT],
    operation_id="exportTaxGains",
    response_class=Response,
    responses=_CSV,
    summary="Realized gains per lot as CSV",
)
def export_tax_gains(
    services: ServicesDep, principal: PrincipalDep, portfolio_id: PortfolioIdDep, year: Year
) -> Response:
    """Every lot disposed in ``year``: FIFO or your specific lots, US wash
    sales when on, amounts in the trade and the base currency."""
    body = _service(services).gains_csv(portfolio_id, year, who=principal)
    return _csv(body, f"gains-{portfolio_id}-{year}.csv")


@router.get(
    "/exports/dividends",
    dependencies=[_EXPORT_SLOT],
    operation_id="exportTaxDividends",
    response_class=Response,
    responses=_CSV,
    summary="Dividends and withholding as CSV",
)
def export_tax_dividends(
    services: ServicesDep, principal: PrincipalDep, portfolio_id: PortfolioIdDep, year: Year
) -> Response:
    """Every dividend with its ex-date in ``year``: gross, withholding, net."""
    body = _service(services).dividends_csv(portfolio_id, year, who=principal)
    return _csv(body, f"dividends-{portfolio_id}-{year}.csv")


@router.get(
    "/exports/lots",
    dependencies=[_EXPORT_SLOT],
    operation_id="exportTaxLots",
    response_class=Response,
    responses=_CSV,
    summary="Open tax lots as CSV",
)
def export_tax_lots(
    services: ServicesDep,
    principal: PrincipalDep,
    portfolio_id: PortfolioIdDep,
    as_of: Annotated[date | None, Query(description="YYYY-MM-DD; default today")] = None,
) -> Response:
    """Every lot still open at the end of ``as_of``: quantity, acquired day,
    cost basis (fee and wash sale basis in), days held, holding period, the
    day it turns long term, and the value and unrealized gain at the latest
    close. Your lot method decides which lots earlier sells closed."""
    day = as_of or datetime.now(UTC).date()
    body = _service(services).open_lots_csv(portfolio_id, day, who=principal)
    return _csv(body, f"tax-lots-{portfolio_id}-{day.isoformat()}.csv")


@router.get(
    "/exports/pack",
    operation_id="exportTaxPack",
    response_class=Response,
    responses={
        200: {
            "description": "A ZIP of CSV files and a README",
            "content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}},
        }
    },
    summary="The year's tax pack as a ZIP",
)
def export_tax_pack(
    services: ServicesDep, principal: PrincipalDep, portfolio_id: PortfolioIdDep, year: Year
) -> Response:
    """One file for you or your accountant: the year's gains, dividends,
    fees and interest, and the open lots at the end of the year, each as
    CSV. An estimate, not tax advice."""
    return Response(
        content=_service(services).pack(portfolio_id, year, who=principal),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="tax-pack-{portfolio_id}-{year}.zip"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/preview", response_model=TaxPreviewView, operation_id="previewTradeTax")
def preview_trade_tax(
    services: ServicesDep,
    portfolio_id: PortfolioIdDep,
    ticker: Annotated[str, Query(pattern=r"^[A-Za-z0-9][A-Za-z0-9._\-^=]{0,31}$")],
    side: Annotated[Literal["buy", "sell"], Query()],
    quantity: Annotated[float, Query(gt=0, le=1e9)],
    price: Annotated[float | None, Query(gt=0, description="Default: the latest close")] = None,
) -> TaxPreviewView:
    """Before you trade: the lots a sell closes under your lot method, the
    realised gain and holding period, the estimated tax at the configured
    rate, the after-tax proceeds and a wash sale warning. An estimate, not
    tax advice. Nothing is placed."""
    return _service(services).preview(
        portfolio_id, ticker=ticker, side=side, quantity=quantity, price=price
    )


@router.get("/year", response_model=TaxYearView, operation_id="getTaxYear")
def get_tax_year(
    services: ServicesDep,
    portfolio_id: PortfolioIdDep,
    year: Annotated[int | None, Query(ge=1900, le=2200, description="Default: this year")] = None,
) -> TaxYearView:
    """Gains realised this year so far and the estimated tax owed on them,
    in the base currency. An estimate at the configured rates."""
    return _service(services).year(portfolio_id, year)


@router.get("/year/data", response_model=TaxYearDataView, operation_id="getTaxYearData")
def get_tax_year_data(
    services: ServicesDep, portfolio_id: PortfolioIdDep, year: Year
) -> TaxYearDataView:
    """Which exchange rates and corporate actions the year's tax files use:
    a closed year keeps those known when its first file was made. Corporate
    actions that came later are listed and left out until you rebuild."""
    return _service(services).year_data(portfolio_id, year)


@router.post(
    "/year/rebuild",
    response_model=TaxYearDataView,
    operation_id="rebuildTaxYear",
    dependencies=needs(Permission.PORTFOLIO_MANAGE),
)
def rebuild_tax_year(
    services: ServicesDep,
    principal: PrincipalDep,
    portfolio_id: PortfolioIdDep,
    year: Year,
    request: Request,
) -> TaxYearDataView:
    """Make a closed year's files use today's exchange rates and corporate
    actions. The files then name the corporate actions that are new, and
    the earlier files stay available. Audited."""
    return _service(services).rebuild_year(principal, portfolio_id, year, ip=client_ip(request))


@router.get("/files", response_model=Page[TaxFileView], operation_id="listTaxFiles")
def list_tax_files(
    services: ServicesDep,
    portfolio_id: PortfolioIdDep,
    page: PageDep,
    year: Annotated[int | None, Query(ge=1900, le=2200)] = None,
) -> Page[TaxFileView]:
    """Every tax file made so far with the settings it used, newest first. A
    file that came out the same again is listed once."""
    return _service(services).files(portfolio_id, year, limit=page.limit, offset=page.offset)


@router.get(
    "/files/{file_id}",
    operation_id="downloadTaxFile",
    response_class=Response,
    responses=_CSV,
    summary="An earlier tax file as CSV",
)
def download_tax_file(
    services: ServicesDep, portfolio_id: PortfolioIdDep, file_id: int
) -> Response:
    """The file exactly as it was first made."""
    name, body = _service(services).file(portfolio_id, file_id)
    return _csv(body, name)


@router.get("/dividends", response_model=DividendYearView, operation_id="getTaxDividendYear")
def get_tax_dividend_year(
    services: ServicesDep,
    portfolio_id: PortfolioIdDep,
    year: Annotated[int | None, Query(ge=1900, le=2200, description="Default: this year")] = None,
) -> DividendYearView:
    """The year's dividends in the base currency: gross, withholding (also
    per source country), net, and under cy the Special Defence Contribution a domiciled owner pays at
    that year's rate (none when non-domiciled). An estimate."""
    return _service(services).dividend_year(portfolio_id, year)


class FxRateView(BaseModel):
    base_currency: str
    quote_currency: str
    day: date
    #: Units of quote per one base, or null when no stored rate gives it.
    rate: float | None
    #: The latest stored rate day on or before ``day`` (REQ-API-CORE-18).
    data_as_of: date | None = None
    #: The day of the rate used, the older one of a cross.
    rate_day: date | None = None
    #: The rate is more than 5 business days older than ``day``.
    stale: bool = False


@fx_router.get("/rate", response_model=FxRateView, operation_id="getFxRate")
def get_fx_rate(
    services: ServicesDep,
    base: Annotated[str, Query(pattern=r"^[A-Za-z]{3}$")],
    quote: Annotated[str, Query(pattern=r"^[A-Za-z]{3}$")],
    day: date | None = None,
) -> FxRateView:
    """The rate the system converts with: the latest on or before ``day``
    (default today), the inverse pair, or a cross through USD."""
    from stonks.fx import is_stale, load_fx_rates

    on = day or datetime.now(UTC).date()
    b, q = base.upper(), quote.upper()
    if b == q:
        raise ValidationError("base and quote must differ")
    with services.context.lake() as lake:
        fx = load_fx_rates(lake, {b, q}, end=on)
    used = fx.rate_day(b, q, on)
    return FxRateView(
        base_currency=b,
        quote_currency=q,
        day=on,
        rate=fx.rate(b, q, on),
        data_as_of=fx.last_day(on),
        rate_day=used,
        stale=used is not None and is_stale(used, on),
    )


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (
    Mount(router),
    Mount(fx_router),
)
