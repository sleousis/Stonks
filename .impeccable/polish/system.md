# Stonks console: system guide for page lanes

Derived from the shipped code (web/src/styles/*, shell/, shared/ui/). Operate surfaces: precision, restraint, scanability. Binding identity: PRODUCT.md "Brand Commitments".

## Rules that never bend
- Read tokens only (`styles/_tokens.scss`). No raw hex, px font sizes, shadows or z-index in a page.
- Brass (`--brass`, `--brass-fill`, `--brass-soft`, `.btn-live`, `.live-frame`, LIVE stamp) means real money only. Paper and research stay grey and blue.
- Every figure (price, qty, %, time, countdown) is `.num` (Geist Mono, tabular). Headline figure: `.headline-figure` (Archivo Narrow 600 via `--font-figure`, the only place that face appears), cents in `.minor` (smaller, same ink).
- Sides: `<app-side-tag [side]>` (solid B: `--up-fill` with `--on-up` letter; outlined S: 1.5px loss border). Money mode: `<app-mode-stamp [live] [stage] size="sm|md">`, never a pill.
- Tickers: every ticker field is `<app-ticker-input>` (`[single]="true"` for one), never a plain text box. Removable pills carry "Remove <ticker>" with a 44px touch target. Its list action is "Add a list or index"; a submit that reads it awaits `settleTickerFields` (reads the public `pendingChecks`).
- No cards as page structure, no nested boxes, no eyebrow above a heading, no bar down one side of a box, no gradient text, no modal for a task that needs no protected focus.
- Copy: plain short English, no em dashes. Keep accessible names the e2e journeys select by (grep tests/e2e first).

## Tokens
| Use | Token |
|---|---|
| Page, sunk wells, raised sheets | `--bg`, `--sunk`, `--raise` |
| Hairline, section rule (2px), field edge | `--rule`, `--rule-strong`, `--rule-control` |
| Text: main, secondary, muted | `--ink`, `--ink-2`, `--muted` |
| You or Stonks acting (primary, current, focus) | `--accent`, `--accent-soft`, `--accent-line`, `--on-accent` |
| Gain, loss | `--up`/`--up-soft`, `--down`/`--down-soft` (classes `.gain`, `.loss`) |
| Warning (orange, never brass) | `--warn`, `--warn-soft`; on the ink chrome `--chrome-warn` (Scheduler stopped) |
| Solid buy side tag | `--up-fill`, `--on-up` |
| Halt | `--halt`, `--halt-band`, `--halt-rule`, `--on-halt` |
| Row hover, press | `--hover`, `--pressed` |
| Overlay depth (only overlays have shadows) | `--shadow-overlay`, `--scrim` |
| Chrome bar and rail (ink in both themes) | `--chrome*` (shell only) |

Type scale (fixed rem): `--text-2xs` 11 stamps, `--text-xs` 12 headers/meta, `--text-sm` 12.5 secondary, `--text-md` 13.5 cells/controls, `--text-body` 14, `--text-lead` 15 standfirst, `--text-section` 17 section titles, `--text-stat` 22 strip figures, `--text-title` 34 (26 phone) H1, `--text-figure` 52 (40 phone). Weights `--weight-medium|label|semibold|bold|title`.

Spacing (4px base): `--space-1..10` = 4, 8, 12, 16, 20, 24, 32, 40, 48, 64. `--gutter` 32 / 24 tablet / 16 phone (main already applies it). `--section-gap` 40 / 28 phone. `--column-gap` 56.

Radius: `--r-tag` 4 tags, `--r-ctl` 6 controls, `--r-sheet` 10 sheets/callouts/bands, `--r-pill` chips. Sections and tables are square.

Sizes: `--control-h` 36 (44 phone), `--input-h` 40 (44 phone), `--touch-min` 44, `--row-h` 52, `--header-h` (measured pinned header, use for sticky `top`), `--bottom-nav-h` 64.

Motion: `--dur-fast` 150 (hover, toggles), `--dur-menu` 160 (menus, sheets), `--dur-page` 320 (route enter, shell owns it), `--ease-out`. All zero under reduced motion; never animate layout properties. Layers: `--z-sticky|menu|sheet|palette|toast|skip` only.

## Breakpoints (`@use 'breakpoints' as bp;`, mobile first)
`bp.phone` < 768 (one column, bottom nav, tables become cards), `bp.from-tablet` >= 768, `bp.below-desktop` < 1100, `bp.from-desktop` >= 1100 (two-column bodies, day spine), `bp.from-wide` >= 1280, `bp.coarse` (touch at any width: grow targets to 44). Never write raw media queries.

## Page frame (the shell gives you this)
- Sticky ink chrome bar: brand mark (wordmark from 1100px), workspace menu, workspace tabs (scroll with arrow buttons on overflow), search (full field from 1440, icon below), bell, account. Workspaces: Trade, Markets, Strategies, Portfolio, System (admins); Account lives in the avatar menu. A nav item's `also` lists old addresses it holds. Phones: 52px bar pinned, rail scrolls away, bottom nav (Today, Orders with badge, Strategies, Portfolio, More sheet = the site map).
- Session rail on every page: portfolio picker with PAPER/LIVE stamp, session phase, day spine (desktop), next trading run countdown, Stop trading (brass ring when live). Phones: row 1 picker + red Stop, row 2 one quiet status line. Halts turn it red and add the halt band. Pages never draw their own session or halt strip.
- `main` is max 1440 wide with the gutter and safe areas; on phones it clears the bottom nav. Do not add page-level horizontal padding or max-width again.

## Page header (every page)
```html
<app-page-header title="Orders" [description]="standfirst()" backPath="/x" backLabel="X">
  <a actions class="btn btn-primary" routerLink="...">New order</a>
  <button actions class="btn">Rebalance</button>
  <app-export-button actions kind="orders" label="Orders CSV" [ghost]="true" />
</app-page-header>
```
One H1, one standfirst sentence built from data, no eyebrow. Actions: one primary, then secondary, then ghost. Phones: actions become a 2-column grid; the primary spans the row; without a primary an odd first action spans; ghosts get a hairline so cells read as buttons (`_controls.scss`).

## Sections
```html
<section class="page-section">
  <header class="section-head"><h2>Holdings <span class="count">5</span></h2>
    <a class="text-link" routerLink="/orders">See orders</a></header>
  <div class="section-body">...</div>
</section>
```
Title on a 2px `--rule-strong`, 1px hairlines between rows. `.section-flush` when the body is a table or row list. Stack with `.section-stack` (gap `--section-gap`, one `minmax(0, 1fr)` track so a wide child scrolls inside itself). Start a page body with `.section-stack`; never give `:host` its own grid gap on top of the page header's margin, or the gaps add up. Layout: `.page-grid` + `.span-4|5|6|7|8|12` (12 columns from desktop, one column below), or `.cols` (content + 380 side) and `.cols-facts` (content + 320 facts), one column below 1100. Summary strip: `.summary-strip` of `<app-stat-tile>` cells (2x2 on phones); add `.strip-4` for eight figures as two rows of four from tablet.

The only three boxes: `.sheet-box` (raise, radius 10), `.callout` (sunk; `data-tone="warn|loss|error"` tints it with a hairline all round), `.band` (accent soft, setup prompts; `.band-warn`, `.band-error`). Real money frame: `.live-frame`. Money confirmations: `.ticket` (+ `.live`), `.ticket-head` (items group left, the last one, usually the stamp, sits right), `.ticket-kind`, `.ticket-lines` dl. A small inline note in a panel takes a tint with a hairline all round in its tone (`--up`, `--warn`, `--down` at 45%), never a side bar; `app-error-state` and `app-one-time-secret` follow the same rule.

## Lists and tables
- Data sets: `<app-data-table [rows] [columns] caption="..." [rowKey] [pageSize] [initialSort] [total] [offset] [busy] emptyMessage>` with `<ng-template appCell="key" [appCellOf]="rows" let-row>`. Column `mobile`: `title` (card name), `figure` (right of name), `inline` (under name, no label), `show` (labelled pair, default), `hide`. Every table must set one `title` column and pick `figure`/`hide` deliberately: phones get cards, not a squeezed table. `wrap: true` for long text. Column picker: `<app-columns-picker [columns] storageKey [defaultHidden] (hiddenChange)>`.
- Hand-built tables: `table.table` (headers 36px, rows `--row-h`, `.num`/`.end` cells right aligned). Wrap in `<div class="table-scroll" tabindex="0" role="region" aria-label="...">` so it scrolls inside itself on phones, never the page. Both `.table-scroll` and the data table fade their edges while they scroll sideways (a scroll-driven mask in `_tables.scss`). A `wrap: true` column drops its two-line height in phone cards. Header help tips follow their label in every column.
- Simple rows: `ul.row-list > li` with `.row-main`, `.row-meta`, `.row-figure`. Label/value facts: `dl.fact-list`. Links inside tables: `.table-link` (ink, underline on hover; on touch a quiet `--rule-control` underline and a 44px hit area that keeps the row height).
- Filters: `.filter-pills > .filter-pill` (scroll in one row on phones), `<app-segmented label [options] [(value)] emphasis>`, `<app-watchlist-filter>`. In-page tabs: `<app-page-tabs [tabs] label [(selected)] variant="main|sub">`. Link tabs match by path (exact, or prefix with `exact: false`) and ignore query params unless the tab names some; any tab can carry a `badge` count.

## States
- Loading: `<app-loading-state label="Loading positions" [rows]="5" />` (skeleton in final shape; spinners only inside a working button). Keep the final height to avoid layout shift.
- Empty: `<app-empty-state title message icon="chart|orders|inbox|check|search|plug|pause|doc" tone="default|good" compact>` with a next action projected inside. Teach the next step; never "Nothing here".
- Error: `<app-error-state [error] title (retry)>` names the problem and offers retry. Job errors: `<app-job-failure [text] [detail]>`. Long jobs: `<app-job-progress [handle] label [result]>`.
- Permission: `<app-permission-note permission="...">`. No portfolio: `<app-no-book>`. Offline: the shell swaps in `app-offline-page`.
- Checks: `<app-check-list label [items]>` over `shared/check-status` (passed, failed, not run). Sum a list with its one sentence; "All good" only when every check ran and passed.
- Toasts: `toasts.success|info|error(text, { action: { label, link | run } })`; an action keeps the toast 10s or more. Use it for Undo, View, Reload.

## Forms
`.form-grid` (`.form-grid-2` two columns from 1024) of `.field` (label, `.input`, hint, error). Inputs are 40px (44 and 16px text on phones, so iOS does not zoom). `.check`, `.switch-control`. Strategy parameters: `<app-param-form [params] [(values)] idPrefix [showErrors]>`. Validate inline next to the field, keep input on error, disable submit while busy.

## Dialogs and confirmations
- `<app-sheet [open] labelledBy describedBy [wide] (dismiss)>` with `form.sheet-form`, `h2`, `.sheet-message`, `.sheet-actions`: centred on wide screens, full-screen on phones with actions pinned at the bottom.
- Halts: `<app-resume-sheet>` (`resume` or `clear`) is the one ticket to end a halt, from the red bar for every role (`[allHaltsLink]="true"` adds "See all halts") and on Stop and resume.
- Global confirm: `ConfirmService` renders `<app-confirm-dialog>` (shell owns it). Typed phrase: `<app-typed-confirm phrase inputId [(value)]>`. Hold to confirm: `<app-hold-button label tone [disabled] (confirmed)>`. Money confirmations use `.ticket` with a mode stamp; the live confirm is `.btn-live`.
- Prefer inline disclosure over a modal when the task needs no protected focus.

## Buttons and links
`.btn` (secondary default), `.btn-primary` (one per view), `.btn-ghost`, `.btn-danger` (filled inside dialogs, or `.btn-danger-fill`), `.btn-live` (real money only), `.btn-link`, `.btn-compact` (32 with a mouse, 44 on phones and touch), `.btn-icon` (square, needs aria-label). Text actions: `.text-link` (44px hit area on touch without changing the line); inline links needing a 44px hit box elsewhere: `.touch-link`. Disabled reads dashed and faded.

## Other shared pieces
`app-status-pill [status] [label] [tone] [form]` (tone positive|negative|info|progress|warn|neutral; form lamp|receipt|working|alarm), `app-stat-tile label value detail detailTone loading featured live bare amount format help`, `app-help-tip [term]` (glossary, tap not hover), `app-copy-button [text] label`, `app-export-button kind label [ghost] runId`, `app-one-time-secret`, `app-strategy-verdict`, `app-monthly-returns [months] caption`, `app-days-ring`, `app-trial-meter`, `app-why-not-panel`, `app-alerts-panel`, `app-retrain-job`, `app-data-plan-note kind`, `app-brand-mark mode size` (the rising line: loader and empty mark). Charts: `shared/chart` (`time-series-chart`, `price-chart`, `equity-area`, `sparkline`) read `--chart-*` tokens at runtime; give each chart a fixed height box so it never shifts layout, and `@defer (on viewport)` charts below the fold.

## Browser surfaces
Global: focus ring 2px `--accent` offset 2 (`:focus-visible` only), `::selection` in accent soft, `accent-color` and `caret-color` in accent, themed scrollbar color, `scroll-padding-top` clears the pinned header. Do not restyle these per page.

## Performance
Components: `ChangeDetectionStrategy.OnPush`, signals and `computed`, `track` by a stable id in every `@for`, `@defer` for heavy below-the-fold parts (charts, long tables, dialogs on first use). No new intervals: the rail already ticks every second and reads the schedule every 5 minutes; reuse `TradingDayService`. Reserve space for async content (skeletons at final height).

## Phone checklist (390x844 and 360 wide)
No horizontal page scroll; one column; every target 44px; nothing only on hover; tables are cards or scroll in `.table-scroll`; dialogs full screen; sticky elements use `top: var(--header-h)`; content clears the bottom nav (the shell does this for `main`).
