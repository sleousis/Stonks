# Trader console (web UI)

The Angular app in `web/` is the trader console: sign-in, Today,
profile, the first-run guide (Get set up), watchlists, charts, the calendar, strategies, orders,
approvals and trade costs, insights, notifications and alert settings, the research pages
(Strategy Studio, the Lab, trial results, leaderboard and tear sheets, screener,
options, strategy review) and the admin pages (dashboard, health, schedule and
backups, data, data quality, universes, model versions, halts, users). It talks only to the
REST API (`src/stonks/api/`) through a client generated from the checked-in
contract `web/openapi.json`.

![Dashboard, desktop, light theme](img/ui-dashboard-desktop-light.png)

## Run it

Node 22+ and npm. From `web/`:

```bash
npm install                 # once
npm start                   # dev server on http://localhost:4200, proxies /api to 127.0.0.1:8000
```

In another terminal, from the repo root, run the API:

```bash
uv run stonks serve     # 127.0.0.1:8000
```

`npm run build` writes the production bundle to `web/dist/`; `stonks serve` then
serves it at `/` with single-page fallback (`[api].ui_dist`), so one process
serves both. The dev server origin (`http://localhost:4200`) is the API's
`[api].ui_origin` for CORS in the dev profile only (`STONKS_PROFILE=dev`),
although the proxy makes CORS unnecessary in dev.

Every call needs a credential. Sign in, or paste an API token in the
closed "For scripts" section of the sign-in page, open only in dev (kept in
`sessionStorage` for that tab only). Tokens are made on **Profile**, under
API tokens. For local UI work, start the API with
`STONKS_PROFILE=dev` so reads from 127.0.0.1 work without signing in. See
`docs/security.md` and [Sign-in and the trader home](#sign-in-and-the-trader-home).

| Command | What it does |
|---|---|
| `npm start` | Dev server with the `/api` proxy (`proxy.conf.json`) |
| `npm run build` | Production build into `web/dist/`, then `scripts/preload-routes.mjs` (see [Lighthouse budget](#lighthouse-budget)) and `scripts/check-csp.mjs` (see [security.md](security.md#content-security-policy)) |
| `npm test` | Unit tests once, headless (Vitest + jsdom via `ng test`) |
| `npm run test:watch` | Unit tests in watch mode |
| `npm run lint` | ESLint (angular-eslint, template accessibility rules), the node specs in `scripts/`, and the copy check |
| `npm run format` / `format:check` | Prettier |
| `npm run api:generate` | Regenerate the typed client from `openapi.json` |
| `npm run api:check` | Regenerate and fail if the committed client differs (CI) |

When the backend changes a route: `uv run python -m stonks.api.openapi` (writes
`web/openapi.json`), then `npm run api:generate` in `web/`, and commit both.

## Stack

- Angular 22 (standalone components, signals, `resource()`, new control flow,
  zoneless, OnPush everywhere), TypeScript 6 strict with strict templates.
- `@hey-api/openapi-ts` generates `src/app/api/generated/` (Angular HttpClient
  client, so interceptors apply). Never edit it; ESLint and Prettier skip it.
  The calls come out in one file per API tag (`generated/sdk/orders.gen.ts`),
  because the bundler keeps whole files together: one file with every call
  puts them all into the first download (`openapi-ts.config.ts`).
- TradingView Lightweight Charts, behind the `ChartEngine` seam.
- `@angular/service-worker` for the app-shell cache and Web Push.
- Archivo and Martian Mono, self-hosted woff2 files in `public/fonts/` (see [Identity](#identity)).
- Vitest (Angular's default runner) with jsdom; ESLint; Prettier.

## Folders

```
web/src/
  styles.scss                 global primitives: buttons, fields, panels, page grid
  styles/_tokens.scss         design tokens + light/dark palettes
  styles/_breakpoints.scss    phone / tablet / desktop mixins
  testing/                    test helpers (nextRequest, tick, fake chart)
  app/
    api/                      the only code that touches the generated client
      generated/              openapi-ts output (do not edit)
      models.ts               contract types re-exported for the app
      api-call.ts             unwrap(): SDK result -> data or ApiError
      provide-api.ts          HttpClient + interceptors + client binding
      <domain>.service.ts     portfolio, ticks, health, strategies, lab, market,
                              orders, shadow, ingest, studio, system, jobs-api
    core/                     cross-cutting services
      auth/                   AuthTokenService (sessionStorage only), SessionService,
                              session interceptor, guards, StepUpService + dialog, qr.ts
      commands/               CommandRegistry (palette commands), ShortcutsService (keys)
      help/                   glossary.ts: one-line help for every metric
      http/                   ApiError + problem-details mapping, interceptors
      jobs/                   JobsService (SSE via fetch + polling), SseParser
      notify/                 ToastService
      confirm/                ConfirmService
      theme/                  ThemeService
      storage/                stored.ts: readStored / writeStored with codecs, the one way
                              to keep a choice in localStorage or sessionStorage
      format/                 money / percent / date formatting; FormatService (locale, time zone), TimeZoneService (the zone on the account)
      pwa/                    ConnectivityService (offline, updates), NotificationPermissionService,
                              PushSubscriptionApi (Web Push seam, HTTP implementation)
    shared/
      ui/                     page header, stat tile, status pill, data table,
                              loading/empty/error states, confirm dialog, toasts,
                              help tip, command palette, shortcut cheat sheet,
                              display and notification settings panels, offline page
      chart/                  ChartEngine seam, lightweight-charts engine,
                              <app-time-series-chart>
      format.pipes.ts         money, pct, num, day, dateTime, ago pipes
    shell/                    app frame, navigation, palette commands (shell-commands.ts)
    pages/<name>/             one folder per page: <name>.routes.ts + <name>.page.*
```

## Conventions for page agents

Follow these exactly; the dashboard (`pages/dashboard/`) is the reference
implementation.

### Add or build a page

1. Your page already has a folder, a lazy route file and a placeholder
   component (`pages/<name>/`). Replace the placeholder's template; delete the
   `<app-planned-page>` usage.
2. Child routes (e.g. `strategies/:id`) go in your own `<name>.routes.ts`:
   ```ts
   export default [
     { path: '', title: 'Strategies', loadComponent: () => import('./strategies.page').then((m) => m.StrategiesPage) },
     { path: ':id', title: 'Strategy', loadComponent: () => import('./strategy-detail.page').then((m) => m.StrategyDetailPage) },
   ] satisfies Routes;
   ```
   Route params bind to inputs (`withComponentInputBinding`): `readonly id = input.required<string>()`.
   Do not edit `app.routes.ts` or `shell/nav-items.ts` unless you add a new
   top-level page.
3. Every page starts with `<app-page-header title=".." description="..">` and
   puts page actions in `<button actions ...>`. The shell focuses the page's
   `h1` after each navigation.
4. Components: standalone, `ChangeDetectionStrategy.OnPush`, `inject()` (no
   constructor injection), `input()` / `output()` / `model()`, signals and
   `computed()`, `@if` / `@for` / `@switch`. Page-only components live in the
   page folder; anything two pages use goes to `shared/ui/`.
5. Name files `<thing>.page.ts` for routed pages, plain `<thing>.ts` for
   components; styles in `.scss` next to them, using tokens only.

### Load data

- A page with two or more sections puts `*appSection`
  (`shared/ui/guarded-section.ts`) on each one:
  `<section class="panel" *appSection>`. When showing one section fails,
  "This part of the page stopped working" with Try again stands in its
  place and the other sections go on. It adds no element, so the layout
  stays as it is (REQ-UX-RESIL-3). `npm run lint` fails on a section without it.
- Call domain services in `src/app/api/`; never import from
  `api/generated/` in components (ESLint enforces it). Types come from
  `api/models`. A service imports its calls from the file of their tag,
  `./generated/sdk/<tag>.gen`.
- Missing a call? Add a method to the matching domain service, one line per
  route: `get(id: string) { return unwrap(getThing({ path: { thing_id: id } })); }`.
- Reads use `resource()`, one per panel, so one failing route never blanks the
  page:
  ```ts
  protected readonly strategies = resource({
    params: () => ({ status: this.status() }),
    loader: ({ params }) => this.strategiesApi.list(params),
  });
  ```
- Every panel renders four states in this order:
  ```html
  @if (res.error(); as err) { <app-error-state [error]="err" (retry)="res.reload()" /> }
  @else if (!res.hasValue()) { <app-loading-state label="Loading strategies" /> }
  @else if (res.value().items.length === 0) { <app-empty-state title=".." message="what fills this and how" /> }
  @else { ...data... }
  ```
  Never read `res.value()` without `hasValue()`; it throws in the error state.
- Errors are `ApiError`s with a ready-to-show `message` (the API's
  problem-details `detail`, field errors for 422s, a Settings hint for 401s).
  Failed mutations are toasted by the error interceptor; don't toast them again.

### Mutations (promote, retire, tick, ingest, backtest, ...)

Every mutating action asks first, then calls the service, then says what
happened with the same verb:

```ts
async runTick(asOf: string) {
  const ok = await this.confirm.confirm({
    title: `Run a tick for ${asOf}?`,
    message: 'Active strategies decide and place orders through the broker.',
    confirmLabel: 'Run tick',
    typedConfirmation: asOf,          // required for ticks
  });
  if (!ok) return;
  try {
    await this.ticksApi.start({ as_of: asOf });
    this.toasts.success(`Started the tick for ${asOf}.`);
  } catch {
    // The error interceptor already showed the API's message.
  }
}
```

Status changes (promote, retire, …) need a reason: see below.

Use `tone: 'danger'` for retire/delete and anything touching a live broker.
Disable the triggering button while the request runs.

A hold to confirm (`app-hold-button`) works by mouse, touch and a held
Enter or Space. A screen reader confirms with two presses, and "Can't
hold? Type instead" under every hold opens a field: type the action's name
(any case) and one tap confirms (WCAG 2.5.1, REQ-UX-SAFE-8).

### Page state in the address

A tab, a filter, a sort or a range that changes what a list shows lives
in the address, so Back returns to the same view and a copied link opens
it (REQ-UX-NAV-12). Use `queryState` from `core/router/url-state.ts`:

```ts
protected readonly range = queryState<HistoryRange>('range', 'all', ['all', '30', '90', '365']);
```

It is a writable signal: it reads `?range=`, falls back on an unknown
value, and setting it rewrites the address in place (no new history entry),
keeping the other parameters. The fallback leaves the address clean.
Approvals keeps its tab and History range this way (`?view=history&range=90`).

### Typed input and leaving a page

A page that holds typed input not saved or sent yet implements
`HasUnsavedChanges` (`core/router/unsaved-changes.ts`), adds
`canDeactivate: [confirmUnsavedChanges]` to its route and calls
`holdUnsavedWork(() => this.hasUnsavedChanges())` in its constructor
(`core/pwa/unsaved-work.service.ts`). Leaving then asks "Discard what you
typed?" with Keep editing (REQ-UX-PAGE-12), the browser asks before a reload
or close, and neither a new version nor a page refresh after a lost
connection drops the input. A store that keeps drafts calls it too. A link's
prefill (a ticker, a side) is not typed input. The New order ticket does
this, Studio drafts save first and ask only when that fails, and System
settings asks before dropping edits. When the session ends instead,
`FormKeeperService` keeps the typed text for after sign-in.

#### How long a reason is

`core/confirm/reason.ts` holds the one rule: 3 to 500 characters, as the API
asks. `confirmWithReason()` applies it by itself, and a form with its own
reason field uses `reasonLongEnough()` and `REASON_MAX`. An override asks for
20 characters.

#### Status changes need a reason (governance)

Promote, move to shadow, retire (Strategies) and enable, disable (Studio)
send a `StatusChangeRequest` body: `{ reason, override }`. The API records it
in the strategy's status history (`GET /api/strategies/{id}/history`, shown
as a timeline on the strategy page). Use `<app-status-change-dialog>` instead
of `ConfirmService` for these: host one in the page and call `open()`; it
resolves to the body, or `null` when cancelled.

```ts
private readonly dialog = viewChild.required(StatusChangeDialog);

const body = await this.dialog().open({
  title: `Retire ${id}?`, message: '…', confirmLabel: 'Retire', tone: 'danger', minReason: 1,
});
if (body) await this.strategiesApi.retire(id, body);
```

Promotions go through `promoteThroughGate()` (`shared/governance.ts`):

1. it loads the go-live report and shows its verdict and failing checks
   above the reason field (typed id to confirm);
2. it promotes silently; a **409** means the gate refused, so it opens the
   dialog again with the failing checks and offers **Override and promote**,
   which needs a reason of at least 20 characters and the typed word
   `override`;
3. it retries with `override: true`. Other errors are toasted.

Check labels, measures and value/limit formatting for all go-live checks
live in `shared/golive-checks.ts` (`checkRow`, `checklistItems`).

### Background jobs

Backtests, lab runs, ingest and ticks return a `Job`. Follow it with
`JobsService.track()`, which streams progress over SSE (short-lived stream
token in the URL, never the bearer token) and falls back to polling:

```ts
private readonly jobs = inject(JobsService);
private readonly destroyRef = inject(DestroyRef);
protected readonly run = signal<JobHandle | null>(null);

async start(request: BacktestRequest) {
  const job = await this.lab.startBacktest(request);
  const handle = this.jobs.track(job.id, this.destroyRef);
  this.run.set(handle);
  const last = await handle.finished;
  if (last?.status === 'succeeded') this.result.set(await this.lab.backtestResult(job.id));
}
```

Template: `handle.progress()` (0..1, show as `<progress>` with a label),
`handle.message()`, `handle.status()` in an `<app-status-pill>`,
`handle.error()`. Offer Cancel via `JobsApiService.cancel()` where the API
supports it (queued jobs, lab runs).

The top bar's running-jobs indicator (`shell/running-jobs.ts`) lists every
job the person may see that runs or waits, from one quiet poll in
`RunningJobsService`. Its rows link to `/lab?job={id}` for lab jobs and
`/ops/jobs?job={id}` for the rest: both pages follow or open the job named in
`?job=`. A new job kind needs no change there; give it words in
`jobKindLabel()` (`shared/progress-words.ts`).

### Tables

```ts
protected readonly columns: TableColumn<OrderView>[] = [
  { key: 'ticker', label: 'Ticker', mobile: 'title' },     // card heading on phones
  { key: 'side', label: 'Side' },
  { key: 'quantity', label: 'Qty', format: 'number' },
  { key: 'status', label: 'Status' },                      // custom cell below
  { key: 'created_at', label: 'Created', format: 'datetime', mobile: 'hide' },
];
```
```html
<app-data-table caption="Orders placed by ticks" [rows]="page.items" [columns]="columns"
                [rowKey]="orderKey" [total]="page.total" [pageSize]="50"
                (pageChange)="offset.set($event.offset)">
  <ng-template appCell="status" [appCellOf]="page.items" let-o>
    <app-status-pill [status]="o.status" />
  </ng-template>
</app-data-table>
```

- Formats: `text`, `number`, `money`, `signedMoney`, `percent`, `signedPercent`
  (fractions), `date`, `datetime`; `tone: true` colours numbers by sign.
- Client paging by default; pass `total` for server paging and refetch on
  `pageChange` (put `offset` in the resource `params`). Server mode has no
  sort buttons and keeps the API's row order.
- Keep the last page on screen while the next loads: build the page from
  `keepLatest(res)` (`shared/ui/data-table/keep-latest.ts`) and pass
  `[busy]="res.isLoading()"`, which dims the rows under a thin progress bar.
- Pages that should stay fresh call `autoRefresh(() => [resources])` from
  `shared/auto-refresh.ts`: a reload every minute while the tab is visible,
  paused when hidden. Show `<app-updated-ago [at]="auto.updatedAt()" />` in
  the page header. Wrap each resource in `keeping()`
  (`shared/keep-resource.ts`), so a failed refresh keeps what is on screen,
  and show `<app-refresh-note>` while `auto.stale()`.
  `TicksService.finished` changes when a trading run this
  tab followed ends, and the dashboard reloads then.
- Always give a `caption` (screen readers) and a `rowKey`.
- Links in rows: put an `<a routerLink>` in a custom cell of the title column.

### Charts

Use `<app-time-series-chart>` for lines and `<app-price-chart>` for candles (see [Trader workspace](#trader-workspace-phase-13)). Never import `lightweight-charts`
outside `shared/chart/lightweight-chart-engine.ts`.

```html
<app-time-series-chart ariaLabel="Backtest equity, with drawdown below"
  [summary]="summary()" [series]="series()" [height]="300" />
```

Series: `{ id, label, kind: 'line' | 'area', color: 'brass' | 'primary' | 'gain' | 'loss' | 'muted' | 'violet', pane?: 0 | 1, format?: 'money' | 'percent' | 'number', points: { time, value }[] }`.
`time` is `YYYY-MM-DD` for daily data or an ISO timestamp. Equity is a
`primary` line in pane 0 (`brass` only for a live portfolio); drawdown is a `loss` area in pane 1. Comparison lines (other strategies on the shadow chart) use `violet`, never amber or brass. Always pass a one or two
sentence `summary` with the key figures (the canvas is invisible to screen readers). The input is required. Tests use
`provideFakeChart()` from `src/testing/fake-chart.ts`.

With a benchmark, the strategy and the benchmark share pane 0, both rebased
to 100 (`rebase()` in `shared/lab-results/result-figures.ts`, `format: 'number'`);
the benchmark is a `muted` line and a small legend names it.

### Results and missing figures

The result views live in `shared/lab-results/`: `<app-backtest-result>`,
`<app-lab-run-result>` (with `<app-preflight-issues>`, the run's data
checks) and `<app-figure-grid>`. The Lab page and Studio's backtest and lab
panels both use them.

A rule strategy's result carries a `summary` from the server
(`stonks.app.flow_result`), and both views then show it with
`<app-flow-result>`. Use that component for every result of a rule strategy
or a flow. It has one order on every screen size:

1. One verdict sentence (`flow-words.ts` has the English and Greek for each
   code, and the API's own sentence stands in for a code it does not know).
2. One chart: the strategy, holding the same stocks, and the benchmark, all
   from 100.
3. Three figures: made, worst drop, finished trades. The first two name what
   holding did.
4. The newest trades, 5 at first.
5. How often it was checked, how many numbers can be tuned, the last day of
   data, each with a help tip, and the line that says it is simulated.
6. One next step with its reason. The page passes the steps it has a button
   for (`[actions]`) and gets the tapped one (`(act)`). A page with a step of
   its own projects it as `next-step` and sets `[ownNext]`, so there is never a
   second one.
7. More figures: each yearly figure beside both ways of holding, then what
   the page projects as `more`.

Under 30 finished trades or under a year the yearly return, the Sharpe and
the win rate read "Too few trades to judge". The server leaves them out of
every result, so an older page or a script never shows them either.

The API sends non-finite figures (a Sharpe with no variance, a payoff ratio
with no losing trades) as `null`. Show them as **n/a**, never 0 or a dash:
`formatMetric(key, value)` and `metricLabel(key)` in `shared/metrics.ts` do
this for robustness-test metrics, and `pctOrNa` / `numOrNa` for fixed
fields. Lab results group figures with `<app-figure-grid>`: risk (Sortino,
Calmar, Ulcer, VaR/ES, longest drawdown), trades (count, win rate,
expectancy, payoff, holding time, turnover, cost drag), trading costs
(`<app-backtest-costs>`: the fee rules by name, the total with its share of the
starting cash, fees, spread and price impact), the benchmark
(excess CAGR, alpha, beta, IR, capture ratios) and trial counts. Each
robustness test shows its deciding figures first (`KEY_METRICS`: DSR, PBO,
the Monte Carlo drawdown band, cost stress, walk-forward efficiency…) and
folds the rest into "All figures".

Two parts stand under a result when it has them. `<app-fill-sources>` shows an intraday test that filled from stored trades: the share of fills from trades, quotes and bars, and the result beside the same test on bars alone ([raw trades](raw-trades.md)). `<app-time-split-line>` names the part of the run that took longest, then the others. It says "of work", never how long you waited, because worker processes add up. The page of a stored lab run says it too, under Summary.

### Lab form

The Lab opens on a **simple test** (`pages/lab/simple-test-form.ts`):
three plain steps, then a strategy, what to trade (typed tickers or a saved
list) and two dates. **Test it** sends a lab run on the Standard suite with
every other setting at its default (`simpleTestRequest`): daily bars, never
on trial. The result shows the plain verdict (below). **Advanced** in the
panel head swaps to every setting: the Backtest and Lab run tabs. The
choice is kept in this browser only (`stonks.lab.view`). A saved strategy
(`?strategy=`), a suite (`?preset=`) or a prefilled re-run opens Advanced.

```mermaid
flowchart LR
  L[Lab] --> S[Simple: strategy, what to trade, dates]
  L --> A[Advanced: Backtest or Lab run, every setting]
  S -->|Standard suite| R[Result: plain verdict, then the tests]
  A --> R
```

### The lockbox in the lab forms

The lockbox (REQ-LAB-DATA-12) is the last 12 months before today. Lab runs
and sweeps never read it, so a final check sees data nobody tuned on. The
server refuses a window that reaches into it. The console keeps people
from sending one (REQ-LAB-DATA-17):

- Every form that starts a lab run, a sweep or a factor test starts on a
  window that ends the day before the lockbox: the simple test, the Lab run
  tab, Sweeps, a factor's lab run and Studio's Test tab. The start comes
  from `GET /api/lab/lockbox`. Until it answers, 12 months stand in.
- Studio's Test tab has one window for the backtest and the lab run. Both end
  at the strategy's practice end (REQ-FLOW-HONEST-7), and the setup says so.
  `<app-practice-note>` (`pages/studio/practice-note.ts`) shows that day, how
  often the strategy was checked, and moves the day forward. A draft in
  Python has no practice end: its backtest reads up to today and its lab run
  ends the day before the lockbox.
- A result of a rule strategy says where it stopped and how often the
  strategy was checked (`<app-flow-result>` in `shared/lab-results`).
- A window that reaches into the lockbox shows a note next to the window
  (`<app-lockbox-note>`, `pages/lab/lockbox-note.ts`) with an
  **End on** button that names the day before the lockbox. The run is held
  until the end is fixed.
- Admins also see an optional **Open the lockbox** reason. With a reason the
  run reads the lockbox and the server records who opened it and why
  (`open_lockbox_reason`). Others never see the field.
- A refusal that still comes back (the lockbox moved since the page loaded)
  shows in the same note, not as a toast. `LabLockboxState`
  (`pages/lab/lockbox-state.service.ts`) reads the lockbox again.
- A stalled run that is started again, whose window the lockbox has reached
  since, fills the Lab run tab instead, where the note says so.

```mermaid
flowchart LR
  F[Lab form] -->|end before the lockbox| S[Start]
  F -->|end in the lockbox| N[Note: End on date]
  N -->|one click| F
  N -->|admin gives a reason| S
  S -->|422 refusal| N
```

The strategy picker (`strategy-picker.ts`) never shows code. Each strategy
shows its plain name and one line on what it does, from the catalog's
`title` and `description` (the class `summary` in Python, else the first
sentence of its hypothesis, never a docstring). Groups follow the kind of
idea (`alpha_family`: Yardsticks, Trend following, Value and quality,
Patterns and models...), with add-ons that wrap another strategy last
(`is_wrapper`). Search matches the name and the description only.

The lab-run form sends a named suite (`preset`: quick, standard,
promotion) unless the trader picks custom tests (`survival_tests`). The
tests each suite runs come from `GET /api/lab/survival-presets`
(`suitesFromPresets` in `pages/lab/lab-requests.ts`); the console's own
lists stand in only while that loads. With stored universes, "Run on"
picks one instead of typed tickers (`universe_id`), and "Fetch missing
data first" sends `ensure_data`: the server fetches the missing prices in
a data job before tuning, and the result says so when `ensure_job_id` is
set.
The form shows only what a first run needs: strategy, tickers or
universe, window, suite, hypothesis ("Why it should work") and "Put it on
trial if it passes" (`register_if_passes`, with the Full suite and a
required hypothesis). Everything else (search space and method,
objective, trials, seed, tuning share, embargo, benchmark, walk-forward
and MCPT options, pass rules, premortem, and "Put it on trial whatever
the verdict", which sends `register_strategy`) sits in one closed
**Advanced** fold that opens itself when one of its fields is wrong. The
`promotion` preset is called the **Full** suite everywhere. `/lab?preset=`
picks a suite, with `?strategy=` and `?tickers=`, so a failing approval
check links straight to a prefilled run. `/lab?universe=` opens both forms
with that stored universe picked. A universe's page (Test in the lab) and a
screen saved as a universe link there. A backtest or plain lab run starts with
no confirm; a run that may put a strategy on trial asks once, plainly. A
finished run shows a next step: Put it on trial (the finished run itself, no
new run, when its hypothesis and premortem were written before it, else a
prefilled re-run),
what failed and "Change and run again", or Open strategy and Follow. Costs
use the shared `<app-cost-field>` (`pages/lab/cost-field.ts`), which sends
every preset the server offers by name, and
Studio's backtests default to the configured costs and run the same suites. Walk-forward,
MCPT and the per-test "advanced options" start blank, meaning "the test's
default", and only filled fields are sent, so presets keep their own
settings. The options come from `GET /api/lab/survival-tests`: each test's
options schema gives labels, defaults, bounds and choices
(`pages/lab/test-options.ts`), so a new backend option needs no console
change. Field errors show next to the field, and the advanced panel opens
when one of its fields is wrong.

### Robustness tests and the verdict

People read "robustness tests" (the code says survival tests). The console
names all 22 the engine runs in `shared/lab-results/survival-tests.ts`:
a plain label ("Higher costs", "Nearby settings", "Many splits (CPCV)") and
one line on what it guards against. The custom suite lists them all, slow
ones marked, and Signal ranking (IC) says it never fails a run.
`production/golive.py` names them the same way for the approval check.

A lab run's result opens with one plain line: **Held up** or **Did not
hold up**, then one sentence (`verdictSentence`) that does not repeat it:
"It passed all 7 robustness tests..." or "It failed 2 of 7 robustness
tests (Higher costs, Nearby settings)...". A second line says why a run can fail
with every trial done: trials are the settings the search tried, and a
trial only says a setting ran. The Lab history uses the same split:
trials read **Done** or **Error**, the run reads **Held up** or **Did not
hold up** (`shared/lab-results/robustness.ts`). Each test card repeats what it guards against, and
quant words (deflated Sharpe, PBO, CPCV, MCPT, IC, walk-forward, purged
folds) carry a tip from the glossary's Research words.

The search settings in the Advanced fold include the Optuna tuner. Pick it
and the form shows its sampler (TPE, NSGA-II or random) and "Stop weak
trials early" (`prune`). Objectives include Sortino, Calmar, Sharpe less
twice the drawdown, and a combined score. "Draw a parameter heatmap" sends
`heatmap: {x, y, grid_size, fast}`: pick two parameters or leave them on
Auto. The result then shows `<app-param-heatmap>`
(`shared/lab-results/param-heatmap.ts`): a real table of scores, green for
high and red for low. The tuned cell is outlined and the plateau
neighbourhood is bordered, with the plateau verdict above. On phones the
table scrolls inside its own labelled box.

The Lab's screens sit in one row of underline tabs (`pages/lab/lab-nav.ts`)
that scroll sideways in their own row on phones: Test a strategy (`/lab`) and Lab history
(`/lab/ledger`), then **More tools**: Sweep (`/lab/sweeps`), Signal check
(`/lab/signal-ic`), Factors (`/lab/factors`), Rankings (`/lab/rankings`) and Research sessions
(`/lab/research`). A sweep
runs every strategy, or the ones picked, on typed tickers or a saved
universe, and `<app-sweep-result>` ranks the rows best first. Signal check
shows how well a strategy's scores ranked the moves that followed, per
look-ahead (`<app-signal-ic-result>`). It needs at least 10 tickers, and the
field says so before anything is sent. Both follow the job with
`<app-job-progress>` and show a failed result load inline with Retry
(`pages/lab/job-follower.ts`). The Lab history lists and opens them too,
by the strategy's plain name.

A lab job that stopped on the server's side reads in plain words
(`jobErrorText()`, `shared/lab-results/job-error.ts`): "The test stopped
because of a problem on our side. Try again, or run it with the Quick
tests." The raw error (`error_detail`, sent to admins only) sits under a
Details fold. An error the server wrote for people, such as a missing
ticker, shows as it is.

The Lab history lists every recorded lab run from `GET /api/lab/ledger`
(server-paged, filtered by `?strategy=`): strategy, hypothesis, trials run
and errors, best score and robustness verdict. `/lab/ledger/:runId` shows
one run from `GET /api/lab/ledger/{run_id}`: the hypothesis and premortem,
the data, the search in words, every trial with its settings, and the
strategy's trial count across all runs, with one line on why it matters
(more trials make a good result more likely to be luck). A lab run's
result links to it.

`/lab/ledger/compare?a=&b=` puts two runs side by side: both curves and their
benchmarks rebased to 100, the figures on unseen data, each robustness test,
the settings picked and what was tested. Every Sharpe ratio shows its trial
count. The Studio's Test tab compares two backtests of one draft the same
way (`GET /api/studio/drafts/{draft_id}/backtests`). Both pages build rows for
the one shared component, `shared/lab-results/compare-results.ts`.

Factors (`pages/lab/factors/`, `api/factors.service.ts`):

- `/lab/factors` lists the library from `GET /api/factors`. Set, family
  and kind go to the server as `?set=`, `?family=` and `?kind=`. The search
  box filters the loaded list on the page.
- `/lab/factors/:id` shows one factor: what it measures, why it should
  work, direction, warm-up and its formula, with "Edit as a formula".
- `/lab/factors/bench` compares many factors on the same names
  (`bench/`). You pick sets of factors, formulas of your own, a universe
  and a window that ends before the lockbox. The form says how many tries
  it costs. The result is one table with three views (look-ahead, year by
  year, after costs), pills that filter by what happened, and the factors
  that make the same bet. `?job=` opens a comparison that ran before.
- `/lab/factors/formula?expression=` is the formula workbench.
  `<app-formula-editor>` checks the formula with `POST /api/factors/check`
  as you type (a short pause first, at most two checks a second, and only
  the last edit counts). It shows the canonical form and the warm-up, or
  why the formula is refused.
- Below either one sit three tools. Each picks its names with
  `<app-basket-picker>`: a stored universe, a watchlist or typed tickers.
  - Values on a date: `POST /api/factors/values`, best first. On 409
    `needs_job` the same request runs as a job with progress and Cancel.
  - Tear sheet: a job followed over SSE, then
    `<app-factor-tearsheet-result>`. It shows tiles, IC per horizon, a bar
    per bucket, the best minus worst bucket after costs, cumulative returns
    per bucket and top minus bottom (with a table of where each curve ended,
    its lowest and its highest point), IC by group with the sector known on
    each date, a monthly IC heatmap with the IC written in each cell, and
    alpha and beta.
  - Test as a strategy: a lab run of the `factor` strategy with
    `strategy.params.factor` set. The API keeps a class ref's params fixed
    for the whole search, so the tuner only moves the slice held. A
    library factor starts from its own hypothesis. A formula starts blank,
    and a hypothesis is required (P1).

Rankings (`pages/lab/rankings/`, `api/rankings.service.ts`):

- `/lab/rankings` lists your rankings. `/lab/rankings/new` and
  `/lab/rankings/:id` are one page, in the order a person works.
- Factors and weights: `<app-ranking-editor>` shows the tree as lines, each
  with its part of the score. A save that changes the tree is a new version.
  Leaving with unsaved edits asks first.
- Everything under the editor uses the saved version (`rks_x@3`) and one
  basket of tickers. It starts again when the version changes.
- Who comes first: the scores on a date, best first. A row opens
  `<app-score-parts>`, whose points add up to the score. On 409 `needs_job`
  the page starts the job by itself.
- Did it work before: a rank test in groups, with a sentence first, then the
  bars, then the same figures as a table.
- Test as a strategy: `<app-factor-lab-run>`, shared with the factor page.
  Its next step puts a passed run on trial, then links to follow it on paper.
- Versions: which strategies hold which version, and Bring back.
- A strategy, a trial or a run that holds a ranking shows its name and
  version (`shared/ranking-param.ts`), never the stored text.

Research sessions (`pages/lab/research/`, `api/research.service.ts`):

- `/lab/research` lists your sessions from `GET /api/assistant/research`.
  A start form sends a goal, a universe or tickers, and budgets only when
  you lower them. The page follows the job and links the new session.
  When research is off (no model endpoint or no model cutoff), it says so.
- `/lab/research/:id` shows the goal, model and cutoff, meters for trials,
  proposals and compute, and one card per proposal. A card shows its
  status, hypothesis and premortem, validation start, trials, best score,
  verdict, why it was rejected, and a link to its run in the Lab history.
  It reloads every minute while the session runs.

### Saved choices in the browser

A choice kept in the browser (theme, a table's sort, a draft) goes through
`core/storage/stored.ts`, never `localStorage` directly:

```ts
const VIEW = enumCodec<CalendarLayout>(['agenda', 'table']);
const view = readStored(CALENDAR_VIEW_KEY, VIEW, 'agenda');
writeStored(CALENDAR_VIEW_KEY, 'table', VIEW);
writeStored(KEY, mode, CODEC, 'local', { removeWhen: (m) => m === 'system' });
```

- A read never throws. It returns the fallback for a missing, invalid or blocked value.
- A write never throws. `null` or a `removeWhen` match removes the key.
- Codecs: `stringCodec`, `flagCodec(on, off?)`, `enumCodec`, `numberCodec`, and `jsonCodec(normalise)`, where `normalise` returns the clean value or `undefined`.
- Pass `'session'` as the area for values that last one tab.
- Keys and stored values are a contract with saved browsers. Do not rename them.

### Formatting and copy

- Numbers through `formatMoney/formatPercent/...` or the `money`, `pct`, `num`,
  `qty`, `day`, `dateTime`, `ago` pipes; percentages are fractions from the API.
  Money always takes its currency, prices use `formatPrice` and quantities
  `formatQuantity`. Currency, rounding and signs:
  [How figures are shown](design/figures.md).
  Numeric cells get `.num` (mono tabular figures). Never call `Intl` or
  `toLocaleString` yourself: the formatters follow the trader's region
  format, time zone and date style from Settings (`FormatService`) and
  re-render when they change. Signed in, the region format and the zone are
  kept on the account (`number_locale` and `timezone` in `GET
  /api/auth/me`, `PUT /api/auth/me/format` and `/me/timezone`), so
  `1.234,56 €` for de-DE follows the person to every browser
  (REQ-QUAL-I18N-4). Signed out, the choice stays in `localStorage`.
  Defaults: the browser's locale and zone, ISO dates (`2026-09-26`).
  Date-only values are never shifted by zone.
- Exports are for machines and never follow the region format: CSV files
  write a dot decimal with no grouping and times in ISO 8601 UTC
  (`2026-12-15T10:30:00Z`, `stonks.app.exports`).
- Sentence case, plain verbs, buttons name the action ("Run tick", not "OK").
  Errors say what failed and what to do; empty states say what will fill the
  space and how.

### Metric help

Every metric shows a "?" tip with one plain sentence and a link to the
in-app glossary (`/help/glossary#<key>`, account menu, Help). The text
lives in one file, `core/help/glossary.ts`, and the glossary page is built
from it. Tips close when the page scrolls.

Help also has task pages (REQ-UX-HELP-4) at `/help/tasks/<id>`: stop
trading, approve or reject a trade, test an idea, get signals without a
broker and trade with real money. Each is a short page of steps in the
console's own button names, the page that does it, and beside the steps the
words they use, each from the glossary with a link to its entry. They live in
`core/help/tasks.ts` (one entry per task) and `pages/help/help-task.page.ts`.
The How do I list on the Help page links each task to its page.

- `app-stat-tile` and `app-data-table` headers add the tip on their own when
  the label is in the glossary ("Sharpe", "Max drawdown", "CAGR"...). Pass
  `help="deflated_sharpe"` (tile) or `help: 'deflated_sharpe'` (column) when
  the label differs, or `false` to hide it.
- Anywhere else: `<dt>{{ m.label }} <app-help-tip [term]="m.key" /></dt>`;
  unknown terms render nothing.
- New metric: add a key to `METRIC_KEYS`, an entry (the compiler insists) and
  its labels or API keys as `aliases`, and add the label to `LABELS_SHOWN` in
  `glossary.spec.ts`. Keep `short` to one sentence a trader understands.
- Research words (backtest, lab run, robustness tests, verdict, Lab history,
  CPCV, factor, tear sheet, point in time, survivorship bias, EPS, the
  Greeks...) live in `core/help/research-glossary.ts` and show under their
  own heading on the glossary page.

### Command palette and shortcuts

Ctrl+K / Cmd+K (or `/`, or "Search or jump to" in the chrome bar)
opens the palette: pages, actions, strategies, tickers and recent jobs.
The shell registers pages and global actions in `shell/shell-commands.ts`.
A page can add its own while it is open:

```ts
inject(CommandRegistry).register(
  [{ id: 'lab.compare', label: 'Compare backtests', group: 'Actions', run: () => this.compare() }],
  inject(DestroyRef), // removed when the page goes
);
```

Actions that change something confirm first, exactly like buttons do.
Searches go through `api/search.service.ts` (silent: no error toasts).
Tickers open their chart (`/charts/<ticker>`). Pages below the top level
that people jump to (Trading runs, Fills, Notifications, Alert settings,
Journal) are palette entries too, and Notifications keeps `g n`.

## Operations pages

| Page | Route | What it does |
|---|---|---|
| Halts | `/ops/halts` | Active and past halts, Stop trading (the same sheet as the strip), Resume and Clear |
| Schedule and backups | `/ops/schedule` | Jobs with next and last run, recent runs and Run now. Every backup on disk with its size, Back up now, Verify and a staged Restore (admins) |
| Backfill | `/data/backfill` | The full data backfill run inside the app: state, Pause or Resume, calls today against the budget, and done, failed and left per phase. A tab next to Data and Data quality |
| Filing review | `/data/filing-review` | Admins only. A person reads five figures in each of 30 filings and types them as printed. The stored figure stays hidden until then, and the page shows the score and how much the data vendor changed since the first filing |
| Data quality | `/ops/data-quality` | For every role. Statement audit flags, filtered by ticker and severity. An admin marks one as reviewed with a reason, and it leaves the list until its figures change. Price checks by day: prices set aside and series warnings over the last 30 days. Prices set aside: prices that failed a check, filtered by ticker, reason and dates. Putting one back stays in the CLI and the API |
| Model versions | `/ops/models` | Candidates across strategies and Retrain all (see Model versions below) |
| Users | `/admin/users` | People, who needs attention, roles, sign-in app and password resets. Alone, the admin reads how to add the next person |
| Person | `/admin/users/:id` | What keeps Stonks from working for one person, each with its fix, then sign-ins, failed jobs, notifications, broker connections and the account ([people.md](people.md)) |
| Settings, System | `/settings?tab=system` | Broker, data sources and cost presets, read only, and the System settings form (`/api/settings/system`) |
| Universes | `/universes`, `/universes/:id` | List, create and edit each kind, index history import, members on a date, membership history, Refresh, Fetch missing data and Delete (see Universes below) |

- `<app-session-strip>` sits above every page: the next trading run with
  a live countdown (`GET /api/schedule`), the portfolio picker with its
  stamp, Stop trading, and the halt state. It turns red
  while a kill switch is on and amber for a breaker or operational halt.
  Stop trading shows once the person has something to stop
  (`StopTradingVisibility`, `shell/stop-visibility.ts`): a broker
  portfolio, or a follow on Paper, Approve each trade or Automatic. Admins
  always see it. A trader who only follows on Alerts only does not. Once
  shown it stays on that device.
  `HaltStateService` (`core/halts/`) reads active halts again when the
  console event stream says halts moved, right after any halt action, and
  every 8 s while that stream is down. A Stop trading turned on outside
  the console names where: "Trading stopped in Telegram".
- **One live connection per browser.** `ConsoleEventsService`
  (`core/live/`) reads `GET /api/console/events`, which names a topic
  (`halts`, `tickets`, `drafts`, `follows`) each time one moves, whoever
  moved it (another tab, Telegram, the CLI, a breaker). `follows` covers the
  signed-in person's own follows and the status of the strategies in them:
  nobody hears of another person's. A browser opens at most 6
  connections per host, so one tab holds the stream (a Web Lock picks it)
  and passes each change to the other tabs over a `BroadcastChannel`. When
  that tab closes, the next one takes over. The stream ends every minute
  and the console opens a new one, comparing versions so nothing moved in
  between is missed. A stream silent for 7 s counts as down. The halt state
  and the Approvals badge listen to it.
  A page that shows one of these topics calls `liveReads()`
  (`shared/live-reads.ts`): it reads again when the topic moves, every 20 s
  while the stream is down, and once when a hidden tab comes back. So a
  halt, an approval or a follow changed anywhere shows within 30 s on
  Today, Approvals, the strategy pages, Halts, Orders and Going live.
- **Today loads in one call.** A phone pays a round trip for each API call,
  and Today's shell and sections ask for about 25 small things. On a page
  load of `/`, `FirstScreenService` (`core/http/first-screen.ts`) opens
  `GET /api/console/first-screen`. The server runs those ordinary reads with
  the person's own credential and streams each answer as it is ready, and
  an interceptor hands each one to the read that asks for it, so services
  and pages do not know about it. A read the stream skips (an error, over
  4 s, or past 200 KB in all) goes to its own route as before. Answers are
  dropped 5 s after the stream ends, on any write, and when the event stream
  says something moved. What arrives on the stream counts as a sign that
  Stonks answers, a kept answer does not (REQ-QUAL-RES-12). To add a read to
  Today, add its path to `_READS` in `src/stonks/app/first_screen.py`. The
  paper records of the followed strategies load when that section comes near
  the window.
- **One Stop trading pattern (M7).** The kill switch is called "Stop
  trading" everywhere. The strip's button, the command palette and the
  Halts page's "Stop trading…" button all open the one `<app-kill-sheet>`
  through `StopTradingService`. The sheet starts on the portfolio on screen,
  fills in a reason you can edit, and is itself the ticket (scope, what
  stops, what still goes out, reason, PAPER or LIVE stamp). It says that
  approved tickets not yet sent are held and orders still working at the
  broker are cancelled, and how many suggested orders it holds until
  resume. Halts has no form of its own.
- Server-paged tables pass the API page's offset: `[total]="p.total"
  [offset]="p.offset"`. The table is re-created after each load, and the
  offset keeps the pager on the right page.
- Resume (`<app-resume-sheet>`, `pages/ops/resume-sheet.ts`) is a ticket
  with the scope, what starts again, since when and why it stopped. For
  real money it shows the checks before resuming (gateway, reconcile,
  account, equity cover), and needs a reason, the typed words
  `RESUME TRADING` and a fresh second factor. Paper resumes in one tap: the
  reason is filled in, there is no phrase, and a code is asked only when the
  server says the last one is too old. Its confirm button is red only when
  a covered portfolio trades real money. On paper it is the primary button.
  The page calls `StepUpService.ensure()` (`core/auth/step-up.service.ts`)
  for real money, and the session interceptor asks when the API answers 403
  `step_up_required`.
- Refresh, Fetch missing data, Update data, a trading run and Back up now
  return a job. Pages follow it with `JobsService.track()` and show
  `<app-job-progress [result]="r">` with a `jobActions` slot for Cancel.
  Every read after a job goes through `JobResult.load()`
  (`shared/ui/job-progress.ts`), which shows a failed read inline with Try
  again, never a silent "Finished".
- Run now on the trading run is the same order ticket as the runner
  (`tickTicket()`): broker, PAPER or LIVE stamp, and the broker label
  typed. The stamp is LIVE when `GET /api/brokers` answers
  `trades_real_money`: the system broker is live, or `real_money_books`
  counts portfolios at a real-money stage with an approve or automatic
  follow. An answer the server could not give also shows LIVE and says so.
  The approval ticket does the same with the go-live report's
  `real_money_books` for that strategy.
  Other jobs ask plainly, named by `jobLabel()`
  (`core/schedule/job-labels.ts`: Trading run, Price update, Broker sync,
  Health check, Broker check before the open, ...). Every default job has
  a name there, never its id. A real run cannot be dated before the last
  real run.
- **Status words.** Runs and checks use one vocabulary
  (`core/schedule/run-status.ts`, docs/design/vocabulary.md): `runWord()`
  turns `ok`, `succeeded`, `partial`, `error` into Done, Partly done and
  Failed, and `CHECK_WORDS` holds Passed, Failed and Not enough data yet.
  Pass the word as the pill's `label`.
- **Schedule.** A line says whether a scheduler runs (inside the server,
  on its own, or none, with the fix for admins). Recent runs lists
  scheduled runs, Run now and trading runs started by hand (`origin`),
  with Started by and a link to the trading run. Jobs whose feature is off
  (`off_reason`: intraday engine, live options, no broker gateway) fold
  into "Waiting on a feature that is off" with no Run now.
- **Health checks.** `CHECKS` in `pages/health/health-state.ts` gives each
  server check a name and a one-line meaning (Lab workers, Trading stops,
  Risk estimate accuracy, ...), `plainDetail()` rewrites the server's
  detail without ids, and `CHECK_ACTIONS` links admins to the page that
  fixes a failing check. A new server check needs an entry there. Admins
  never read "ask your admin": empty states name the fix.
- Schedule, Health, Data quality and Halts refresh on their own
  (`autoRefresh`, `<app-updated-ago>`). Schedule also reads again just
  after a job's time passes, so "due now" never sticks.
- Data says "Update data" (the action) and "Data updates" (the history),
  with labels for providers, kinds and outcomes from
  `pages/data/data-labels.ts`, never raw ids. Each universe kind asks for
  its own fields, JSON is behind "Edit as JSON", and members are a paged
  table with a search box.
- A trading run shows "Dry run" or its PAPER or LIVE stamp
  (`<app-tick-mode>`) when the summary carries `dry_run` and
  `broker_mode`.
- **Run checks now** on Health (admins, `operations.run`) calls
  `POST /api/health/run`. It asks first, because stale data or a stuck run
  opens the operational halt and passing checks clear it. Then it reloads
  the report and `HaltStateService`.
- The backup list comes from `GET /api/backups`: every backup on disk,
  also those made from the command line, with its size. Verify is
  `POST /api/backups/{id}/verify`. Restore is
  `POST /api/backups/{id}/restore` with `{"confirmation": "RESTORE <id>"}`
  and a fresh second factor (`StepUpService.ensure()` first, and the
  session interceptor asks again on 403 `step_up_required`). It returns a
  job. The restore is staged: the server restores into a new folder and
  never touches the live data. The job result
  (`GET /api/backups/restores/{job_id}/result`) says where the data went
  and how to switch to it, shown above the list with Verify's outcome.
  Only admins load the list (`operations.run`, and `backups.restore` for
  Restore).
- `GET /api/schedule` also returns `market`: the calendar, `is_open`, and
  `today` and `next` sessions, each with `pre_open` (30 minutes before the
  open), `open` and `close` in UTC. `today` is null on days the market is
  closed.

### System settings (admins)

`<app-system-settings>` (`pages/settings/system-settings.ts`) sits at the
top of Settings, System. It reads `GET /api/settings/system` through
`SystemService` (`api/system.service.ts`):

- Each item has `key` (never shown), `group` (`risk`, `trading`,
  `notifications`, `schedule`), `label`, `help`, `applies` (`next_run` or
  `restart`), `value`, `default`, `overridden`, who changed it, when and
  why, `problem` when a stored value no longer validates, and `choices`.
  The form groups items by `group`. It reads how to edit each from its
  value and default: a switch, a number (empty when the help says Empty),
  a list, pairs written like the default, or text. `choices` show as a
  select, `production.universe` too, with the current value kept when it
  is a ticker list.
- Save asks for the fresh second factor (`StepUpService.ensure()`), then
  sends one `PUT /api/settings/system/{key}` per changed key with
  `{ value, reason }`. A 422 says `<key>: <message>`, shown under that
  field. "Use the default" posts `.../{key}/reset` with the same reason.
- The reason (5 characters or more) goes to the audit log. Secrets never
  show.

## Trader screens added in 18.2

| Page | Route | What it does |
|---|---|---|
| Notifications | `/notifications` | The in-app feed, unread first marks, Mark read and Mark all read, deep links, and "Your devices" (push devices, Remove) |
| Broker connections | `/connections`, `/connections/:id`, `/connections/callback` | Provider cards (a crypto exchange names the company behind it, and its page lists the safety checks of the key and the EU register, `exchange-panel.ts`) (reads only, or reads and trades when you allow it), "When Stonks trades", connect by keys or the provider's sign-in page, accounts, Link to a portfolio, Sync now, Disconnect |
| Trade costs | `/trades`, `/trades/orders/:clientId` | A tab of the Trade workspace with its own title: a summary strip of totals, the breakdown by strategy, ticker or portfolio beside a How to read this callout, the trade journal, and each order as a ticket with notes |
| Journal | `/journal`, `/journal/trades/:tradeId` | A tab of the Trade workspace, its views as a tab row. Round trips from fills with excursions, R and exit efficiency, the P&L calendar, results by plan, tag, mistake, playbook, strategy or exit, playbooks, and a review per trade |
| Sweep, Signal check | `/lab/sweeps`, `/lab/signal-ic` | See Lab form above |
| Help | `/help/glossary` | How Stonks works in five short steps, then every term the help tips explain, with a Find a term box |

## Approvals (19.8, F9)

| Page | Route | What it does |
|---|---|---|
| Approvals | `/tickets` | The one inbox for orders that wait for you. **From strategies you follow**: the orders a book at a broker decided after the close, one inbox row each (side tag, order, price, about, stamp), grouped by portfolio and run, with Approve, Reject and Approve all. **Suggested orders**: orders the assistant proposed. Two tabs, Waiting for you and History. The old `/orders/drafts` redirects here |

- **Approve each trade** is the optional mode between Paper and
  Automatic in the follow control (Today and the strategy page). Turning it
  or Automatic on asks for a fresh code, then a ticket that names the
  strategy's author and links the risk notice. You give a reason and type
  the portfolio's name, and the server keeps both in the audit row
  (REQ-ACCT-SUB-7, REQ-QUAL-COMP-6). The Follow form on the strategy page
  also names the author and links the risk notice. While they are locked, both modes stay hidden
  behind one line that says what unlocks them (`lockedModesLine()`), such
  as "More modes unlock with a broker portfolio after 20 paper days."
- **A ticket** shows the side, ticker, quantity, the price (a limit, or at
  the open), the price the book decided at, the notional, the strategy and
  its signal score, the broker's commission estimate when it gave one, why
  it waits (approve mode, or a runaway run) and the rules that touched it.
  Brass and LIVE for a portfolio that trades real money.
- **Approving** calls `StepUpService.ensure()` first, so one code covers a
  single ticket or a whole run. Approve all shows one ticket for the run
  (orders, notional, send by) before the code. Reject opens a sheet that
  asks for a reason, kept in the audit log.
- **Shared with you** lists the tickets of portfolios other people share
  with you (REQ-EXEC-TKT-18), read only: no Approve or Reject, and none
  counts as waiting. The owner shares from Portfolios, Share approvals in
  the row's detail, by the email the person signs in with. The API is
  `GET /api/tickets?shared=true` and `/api/portfolios/{id}/shares`.
- The push that tickets wait is high urgency and names only the count and
  the portfolio. It opens `/tickets`. Approvals sits in the More group of
  the menu, for people who may trade. It has no `g` shortcut because every
  letter is taken.
- The Approvals item shows a badge with everything that waits: strategy
  tickets plus suggested orders (`TicketCountService` in `core/tickets/`,
  read quietly from `/api/tickets/summary` and
  `/api/orders/drafts?status=pending&limit=1` every minute while the tab is
  visible). The page updates it after each decision. The number is hidden
  from screen readers and the link's label says it, for example
  "Approvals, 3 tickets waiting".
- **Suggested orders** (`pages/tickets/suggested-orders.ts`) show each as a
  ticket with "Suggested by the assistant". **Approve** asks for a fresh
  code, shows the order ticket (the ticker typed for real money), then
  places it as a manual order through every halt and risk rule. A refused
  approval shows its reason on the card. **Reject** takes an optional note.

- **Notifications.** `NotificationFeedService` (`core/notify/`) keeps the
  unread count, read quietly every minute while the tab is visible and after
  any mark-read. `<app-notification-bell>` sits in the chrome bar.
  `<app-alerts-panel>` shows recent system alerts on Health. Alert settings
  (`/notifications/settings`) also take a webhook address under More
  channels (write-only, shown as scheme and host after saving).
- **Connections.** Each provider card says what Stonks may do there:
  "Reads only. It never places an order there." or "Reads, and places
  orders when you allow it." (`providerReach()`, from the provider's
  `can_trade`, which for eToro is true only when an admin turned its trading
  on). "When Stonks trades" spells it out: a broker that can trade
  (Interactive Brokers, eToro) gets orders only in the portfolio linked to it, and
  only for follows set to Approve each trade (after each ticket) or
  Automatic, for orders placed by hand there and for suggested orders you
  approve, at the portfolio's stage. Alerts only and Paper follows never
  place an order at the broker. A provider with paper accounts (Alpaca,
  eToro) adds the tick box "These are paper or demo account keys (no real
  money)", sent as `paper`. eToro asks for its API key and user key. Key fields are password inputs, cleared when the form
  closes and never shown again. Portal providers leave through the
  `BROWSER_REDIRECT` seam and come back to `/connections/callback`, which
  calls the callback route once. Link sends a new broker portfolio by
  default. Connect and disconnect need `connection.manage`, link and sync
  `portfolio.manage`.
- **Trade costs.** Shortfall is the gap between the price when the order was
  decided and the price paid, fees included. Positive figures are costs.
  The totals are a summary strip, and the breakdown sits beside a callout
  that explains shortfall and basis points.
  Orders and fills link to the order ticket. Notes need `portfolio.manage`.
- **Journal.** A trade runs from the fill that opened it to the fill that
  closed it, and a partial exit is its own line. Views: Trades, Calendar,
  Results and Playbooks. The calendar is a month grid of radius 4 squares,
  Monday first, tinted up soft or down soft by the day's realised P&L, with
  the week's total at the end of each row and the months listed beside it.
  A day opens its closed trades in a sheet (`journal-day-sheet.ts`). On a
  phone the week column goes, so each day is at least 44px, and the week
  totals are a list under the grid.
  Results group by filter pills, and playbooks show as chips. A review (tags, mistakes, playbook,
  followed or broke the plan, a note) needs `portfolio.manage`. Tags and
  mistakes used before are pills to tap (`label-picks.ts`), the review field
  grows with its text (`appGrowText`), and on a phone Save stays above the
  bottom nav or the keyboard. With no trade yet, every view shows
  `<app-first-trade>` with the next step. See
  [the journal](journal.md).
- **Order tickets.** `ConfirmService.confirm({ ticket: { lines, side, live } })`
  shows a confirmation as an order ticket: `<app-side-tag>` (solid B, outlined
  S), mono figures and `<app-mode-stamp>` (grey PAPER, brass LIVE). A real
  trading run confirms this way. Brass means real money only.
- **Viewers on the books pages.** Someone without `portfolio.manage` reads
  every books page and its exports. Controls that write are left out, not
  switched off: the day note, the review, the tax settings
  (`tax-settings-view.ts`) and the lot picks show as text, and
  `/connections/import` says why it is closed (`import-gate.page.ts`).
- **Hidden money on the books pages.** Hide money amounts masks the calendar's
  short figures, the axis of money and candle charts, the first stop on a
  chart, amounts in the books history and amounts written in notes and
  reviews. Percentages and R stay.
- **Small tables on a phone.** A hand-built table uses `cards.stack`
  (`styles/_money-cards.scss`): the name and the `.card-money` cell on the
  first line, the rest below with their labels.
- **Stamps on money pages.** Every books page (Journal, Insights, Risk, Cash
  flows, Behaviour, Tax) puts `<app-book-stamp stamp />` in its page header,
  beside the H1. It shows the shown portfolio's PAPER, BROKER PAPER, LIVE or
  READ ONLY stamp. The approval ticket lists each of your portfolios that
  will trade the strategy with its own stamp and follow mode.
- **Research, never money.** Lab and backtest results, the forecast fan and
  generated option chains carry one muted line from `<app-research-only>`.
  A result with returns uses `kind="hypothetical"`: nothing trades, the
  figures come from past prices with estimated costs, and they do not promise
  future returns. A signal check uses `kind="simulated"`. They never carry a
  PAPER or LIVE stamp and never use brass.
- **Scores carry their count.** A lab Sharpe or score always shows how many
  settings were tried for that strategy (`scoreWithTries`, or a "Settings
  tried" column or tile beside it). Every figure shows its unit or period
  under it, and a missing one shows why (`figureNote`), never 0.
- **Stopped runs.** A cancelled or timed-out lab run shows
  `<app-lab-partial-result>`: "Stopped before the verdict", the stages that
  finished and the settings it tried. A cancelled sweep keeps its finished
  rows and marks the rest Cancelled.
- **Buttons a role cannot use.** In the lab, `<app-permission-note instead>`
  takes the button's place. It names the role and how to get it.
- **Not advice, and simulated.** `<app-disclaimer>` reads one copy deck,
  `shared/ui/disclaimer-copy.ts`. The shell shows its `advice` line under
  every page (not advice, past results, you can lose money, backtest and
  paper results are simulated). It is on by default: only a page that never
  shows a strategy, signal, backtest or result says
  `data: { disclaimer: false }` in `app.routes.ts`. A strategy's trial
  results carry the `paper` line beside them, also under a LIVE stamp. The
  downloadable reports end with the same `advice` line
  (`src/stonks/reporting/html.py`), and a test holds the two together.
- **Strategy status.** One vocabulary in `shared/governance-labels.ts`
  (`docs/design/vocabulary.md`): Put on trial, Approve, Back on trial,
  Retire, and the ladder Draft, On trial, Approved, Retired. One approved
  without a passing check reads Approved by override (`strategyStatusWord`).
  What a follow does while on trial is one sentence, `ON_TRIAL_RULE`. A strategy is
  never "live". Studio and the strategy page both use it. An approval the
  go-live check allows needs a reason and a one-second hold
  (`app-hold-button`); an override still needs the typed word. The approval
  ticket's words follow its PAPER or LIVE stamp, and only real money makes
  its button red. Retire is a quiet button on the Review tab, never red and
  never next to the kill switch.
- **Dialogs** are built on `app-sheet` (`shared/ui/sheet.ts`) with
  `app-typed-confirm`.
- **Settings** shows one section at a time (M14), picked with
  `<app-page-tabs>` and kept in the address (`/settings?tab=risk`):
  Display (theme, numbers and dates, keyboard), Risk limits, and System for
  admins (broker, data sources, cost models, and how to turn the assistant
  on while it is off). Sign-in and security live on Profile, and every
  alert setting lives on Alert settings (`/notifications/settings`). Alert settings have
  **Send a test notification** (`POST /api/notifications/test`): it goes to
  every channel you turned on, skips quiet hours, and the toast says how
  many deliveries went out and on which channels.
- **Alert settings.** The table has a row per kind of alert and a column
  per channel: Signals, Price alerts, Upcoming events, Orders and fills,
  Risk alerts and System. Price alerts and upcoming events have their own
  rows, so turning them off keeps strategy signals. Below it, "Upcoming
  events" has one switch per kind: Earnings coming up, Ex-dividend dates
  coming up and Economic releases coming up. All are on until you turn one
  off. Off means none of that kind, not even in the app. The feed labels
  them "Price alert" and "Upcoming event".
- **Economic releases.** Below the switches, "Economic releases" picks the
  importance (High importance only by default, Medium and high, or All
  releases) and the countries, one checkbox each. Until you pick, the
  countries follow the base currencies of your portfolios (US when you have
  none), and the hint says so. Each change saves at once. The last country
  cannot be unticked: turn the kind off instead. "Follow my portfolio
  currencies" goes back to the default. The alert links to
  `/calendar?country=&date=`, which opens the Economic tab for that country.
- **Toasts.** Success and info leave after a few seconds and pause while
  hovered or focused. Errors stay until dismissed. The toast layer is a
  manual popover in the top layer, so toasts over a modal stay usable.

## Model versions (22.6)

| Page | Route | What it does |
|---|---|---|
| Model versions tab | `/strategies/:id?tab=versions` | Every fit of the strategy's model, the candidate's test book against the model in use, the swap check, the forecast calibration of the model in use and the candidate, Swap in and Reject, a retrain of this strategy, and the version log |
| Model versions | `/ops/models` | Admins: every candidate across strategies, each linking to its tab, and Retrain all |

- **The tab** is the last tab of the strategy page, shown to people who may
  run the Lab. The choice goes into the address, so a link opens it.
- **The candidate** shows its training window, the two test books over
  the same days as bars (return, the difference, the candidate's
  drawdown), and each swap check with its value and limit.
- **Swap in** opens a Model swap ticket that asks for a reason, then a
  fresh code (`StepUpService.ensure()`). A failing check turns the button
  into Override and swap in, which needs a reason of at least 20
  characters. Reject asks for a reason only. Both are for the
  strategy's author and admins. Everyone else sees the check with the buttons
  off and a note.
- **Retrain** (`<app-retrain-job>`, `lab.run`) starts the job, follows it
  with `<app-job-progress>` and lists what each strategy got: a new
  candidate, skipped, or a failed fit. "Refit even when fitted in the last
  few days" sends `force`.

## Strategy Studio

The menu and the page title call it Strategy Studio. Typing build in the
search finds it too. The code is in `pages/studio/`.

| Page | Route | What it does |
|---|---|---|
| Strategy Studio | `/studio` | New draft: pick a starting point (Blank rules or a template such as SMA trend following or RSI mean reversion), a draft name, then Create draft. Your drafts are listed below |
| Draft | `/studio/:id` | Three tabs: Build (each candle is, asset classes, indicators said in words, Buy when and Sell when, Check on sample data), Test (tickers, dates, More options with the cost model, Run backtest, and the lab run) and Ship |

```mermaid
flowchart LR
  N[New draft: starting point, name] --> B[Build: rules]
  B --> T[Test: backtest, lab run]
  T --> S[Ship: Put on trial]
  S --> F[Follow it on Alerts only]
  S --> R[See its trial results]
```

- **Saves on its own.** Edits to a draft save about a second after you stop,
  and before a test, a check or leaving the page. The header button reads
  Saving or Saved. A save that fails keeps your edits on the page, says why
  and offers Retry. It also tries again at the next edit. Rename changes the
  name.
- **Two places at once.** Each save names the revision it started from
  (`base_revision`). When the draft was changed somewhere else since, nothing
  is saved (409 `draft_moved`), your edits stay on the page, and you pick
  **Keep mine as a copy** (a new draft that keeps the count of checks) or
  **Open the newer one**.
- **No figures while editing.** An edit never starts a test. A result on the
  Test tab that ran on older rules says so above it.
- **Why it should work.** The first lab run of a draft asks for a hypothesis
  of at least 20 characters (P1, `#t-hypothesis` on the Test tab). It is
  saved with the rules (`RuleSpec.hypothesis`), recorded with each lab run and
  shown on the strategy's card. A code draft says it in its class
  (`hypothesis = "..."`). The server refuses a lab run without one.
- **Runs survive a reload.** The Test tab reads the draft's newest backtest
  and lab run (`GET /api/studio/drafts/{id}/jobs`) and follows them, so a
  reload or another device shows the same state. A failed or cancelled run
  offers Try again with the same request. Retrain jobs do the same.
- **Viewers.** Studio and Lab links need `lab.run`, so a viewer does not get
  them on the Strategies pages. An old link to `/studio` says where to look.
  Someone with no portfolio reads the strategy page without its orders and
  decisions being asked for.
- **Keyboard.** An edit that swaps or removes the control in use moves focus
  to the nearest one. Dialogs give focus back to the button that opened them,
  also when it was switched off while the go-live check loaded.
- **No trades.** A backtest whose buy rule was never true says why, and
  its next step is to loosen the strictest buy rule.
- **Versions.** Each saved change of a draft is kept as a version, a block
  change as well as a rename or a code save, and changes by one person
  within 10 minutes join one version (Versions, below the steps). Moving a
  block alone is not a version. Go back puts an earlier version's name,
  rules and blocks into the draft as a new version, so nothing is lost
  (`GET /api/studio/drafts/{id}/revisions`).
- **Copies.** Duplicate copies a draft as "Copy of ...", on the list and on
  the draft, with its blocks. A copy of your own draft counts as the same
  strategy for the checks count. A strategy built from Studio rules offers
  Copy into a new draft on its page.
- **Tunable values.** Version 1 rules can mark up to 3 numbers as tunable
  (`RuleSpec.tunables`, STRAT6), and a lab run of the draft tunes them and
  counts every try (P2). Blocks have no tunable mark yet, so a draft opened
  as blocks lists its tunables as left out.
- **Market filter.** The Hold step can buy only while the market (`SPY.US`
  by default) is above its average, or while the VIX is at or below a
  level. The filter holds back new buys and never sells (`RuleSpec.regime`,
  conditions from `features/regime_conditions.py`). A sign without data
  keeps it open.
- **Two yardsticks.** A backtest result against a ticker benchmark (a code
  draft, the Lab page) also shows the equal-weight universe, bought on the
  first day and held (P15). A rule draft's result shows both already.
- **Ship.** The owner of a draft puts it on trial (`strategy.trial`, paper
  only), after a confirm that says three things: later edits do not change the
  strategy, everyone on this install will see its name, rules and results, and
  approval will need a lab run with the Full tests (the promotion suite),
  because it starts with no robustness reports. Before that the tab names up
  to 5 stocks the daily trading run does not trade
  (`GET /api/studio/drafts/{id}/trial-check`). On trial it says when the next
  trading run is, where its trades show and how to get its signals as alerts.
  What the newest test of the draft says stands above the button
  (`studio/last-test.ts`): the verdict, what to do first and a button that
  leads there. Until the test speaks for a trial, that button is the primary
  one. Put on trial stays allowed and repeats the verdict in its dialog.
- **Test tab.** The quick test is the main one for a rule draft. Own stocks
  and dates, the comparison and the lab run fold under "More ways to test",
  which opens when one of them ran or a next step leads there.
- **Follow.** One default everywhere (`shared/follow/follow-start.ts`): the
  way you followed last time, else Paper when you have or may open a paper
  portfolio, else Alerts only. The first follow on Paper opens a paper
  portfolio. Viewers may do both (`core/auth/paper-access.ts`).
  The follow panel says when the picked portfolio ignores the
  strategy's own stops and sizing, and when its score is not on one scale with
  the other strategies there (`GET /api/subscriptions/notes`).
  The tab then says it is on trial and offers Approve, Open the strategy and
  See its trial results. The owner approves it and steps it back there, as on
  the strategy page (a reason, the go-live check, a hold to confirm).

## Research pages: the layout

The research pages follow the page pattern: a title with a standfirst built
from the data, a summary strip, then sections on ink rules.

- **Strategies** (`/strategies`). Actions: New strategy, Test a strategy,
  Ranked. A standfirst with the counts (no best return, no leader), filter
  pills with a count each (All, Approved, On trial, Retired, filtered in the
  browser) and a labelled search.
  Each row: the name and kind, a status chip, the trial return, a 60-day
  trend line of its test book, the worst drop, days on trial beside a ring
  (filling toward the 63 days the go-live check asks for by default), how
  you follow it (Alerts only, Paper with a PAPER stamp, Approve each trade
  or Automatic with LIVE only at a real-money portfolio), the date added and
  a chevron. The whole row opens the strategy. Tablets drop the trend line,
  date and chevron. Phones show list items: name and kind with the status
  and the follow under it, the return and trend line on the right.
- **Strategy page** (`/strategies/:id`). A back link to Strategies, the
  status chip and the PAPER or LIVE stamp under the name, Test again and
  Leaderboard beside the forward step. A summary strip (Trial return, Worst
  drop, Days on trial, Go-live check), the status ladder as a stepper, then
  the underline tabs. The verdict is the one callout, with each go-live check
  as a row with a pass or fail glyph and its value. A strategy made of rules
  has a Rules tab: the Studio's map, steps and words, to read only.
- **Strategy Studio** (`/studio/:id`). Two panes from 1100px: the rules on
  the left as field groups (indicators as numbered rows, condition groups as
  an accent rule, no boxes) and a sticky Check column on the right (the
  check on sample data, problems, and Show JSON for admins).
- **Lab** (`/lab`). The form in a 440px column, the result and the jobs on
  the right. Field groups on ink rules, starting points and test suites as
  radio rows. On phones the run button stays at the bottom of the screen
  above the bottom nav. Wide tables (Recent lab jobs, Lab history) have a
  Columns menu instead of scrolling sideways, remembered in this browser.
  Robustness tests are rows with a chip. The parameter heatmap mixes up and
  down into the page colour.
- **Trial results** (`/strategies?view=on-trial`). The comparison chart (the
  six strategies longest on trial, never the best returns), and the strategies
  with a trial-day meter (20 ticks toward the go-live days).
- **Strategy review** (`/go-live`, traders and admins). A summary strip (Ready to approve, On
  trial, Approved), the queue with the go-live check as a pass, fail or
  warning chip, days on trial with a ring, and the broker in a side column.
  Approving happens on the strategy's Review tab with a reason. An old
  `/go-live?strategy=<id>` link opens that Review tab for anyone, before
  the admin check.
- **Going live** (`/going-live`). The stage path as a horizontal stepper
  (Simulated, Broker read-only, Broker paper or Practice, Real money small,
  Real money full), read from the API's `path`: the current
  stage in accent, the real-money stages in brass. The steps are rows on an
  ink rule.

## Judging a strategy (release polish)

One strategy page judges a strategy, and the Leaderboard compares them.
Every other page links there.

### The library

The Library view (`views/library-view.ts`, `GET /api/strategies/library`)
lists every strategy ever put on trial, retired ones included, and the
built-in ideas. The server gives each one evidence level: the highest rung
whose check and all lower checks pass (`production/evidence_level.py`).

| Level | What the server checked |
|---|---|
| Held up on paper | Its test book covers the days the approval check asks for and reads On track, by the one rule of `insights/track.py` |
| Held up in its lockbox | A lab run that an admin let into the lockbox found the kept back months about the same as the practice months. The first clear answer for the same rules counts (`lab_lockbox_answers`) |
| Passed the robustness tests | The whole promotion suite is on record, every test passed and the backtest paid costs |
| Tested on past years | It has a robustness test on record, or its maker saw a Studio test of these rules over at least a year |
| Idea only | None of these |

- **One order.** Level, then days on paper, then name. No route offers a sort
  by return or Sharpe ratio, and an entry carries no return.
- **Fell short of its test.** When the test book, or the sleeve of an approved
  strategy, reads below its test, the entry loses Held up on paper at the next
  trading run and shows the first day of that stretch. It stays listed.
- **Strategies are ranked, never people.** The author is You, Another member
  or Stonks. Nothing says who follows a strategy, in which portfolio or with
  what money.
- **Almost the same.** A strategy with the same rules as an earlier entry, or
  with test returns that moved together, folds under it (`almost_same_as`).
- **How often a test told the truth.** The line above the list counts the
  strategies that finished their paper period and did as well as their test
  suggested, stopped ones included, and shows no share below ten.
- **Copying.** A strategy made of Studio rules copies into a private draft.
  The copy starts at Idea only, and its practice note keeps how often the
  maker had checked it. The luck bar of its next test counts those tries.
  The maker is not told. A code strategy says Its code is private.

### How a strategy return is shown

Every strategy return goes through `<app-strategy-return>` or sits above
`<app-figures-note>` (`shared/ui/figures-note.ts`), fed by the `figures` the
API sends with it (`src/stonks/app/strategy_figures.py`). So each one says the
same things on every page:

| What is true | What the page shows |
|---|---|
| Always | Backtest, Paper or Live, and the first and last day: "Paper, 2026-08-01 to 2026-09-25" |
| Fewer days than the approval check needs, whatever the status | "Day 12 of at least 63" in place of the return and the Sharpe ratio |
| A whole trading day passed with no new value | A Stale tag, with the reason when it is known |
| The figures cannot be worked out | "Figures unavailable", with the reason for admins. Other rows are not affected |

A page keeps what it shows when a refresh fails: wrap the resource in
`keeping()` where it is made, or read it through `keepLoaded(res, of)`, and put
`<app-refresh-note>` above it. A list with
filters uses `keepRows(res, filter)`: the old rows stay while the next page or
filter loads, and never show under a filter they were not read with.
`[at]="readAt()"` from `loadedAt(res)` adds how old the data is. Every panel of
the Data pages works this way: a skeleton while it loads, a sentence when it is
empty, an amber note with the age when it is old, and an error with Try again
only when there is nothing to show.

How fresh a price series is comes from the server (`freshness`,
`missed_sessions`). The console never counts days itself.

| Page | Route | What it does |
|---|---|---|
| Strategy page | `/strategies/:id?tab=` | Tabs: Overview (verdict, follow, trial results, orders in this portfolio), Results (the tear sheet's figures), Review (the go-live check, Change its status, status history), Details (why it should work, parameters, robustness tests, technical details), Model versions |
| Ranked | `/strategies?view=ranked` | Every strategy side by side, by verdict: approved and passing, ready to approve, needs more data, approved by override, failed tests, then by evidence level. Also by smallest drop or trades, never by a return or a Sharpe ratio |
| Library | `/strategies?view=library` | Every strategy put on trial here and the built-in ideas, by evidence level. See [the library](#the-library) |
| Trial results | `/paper` (`/shadow` redirects) | Each test book against your portfolio over the same days, with a Review link |
| Strategy review | `/go-live` | Admins: strategies on trial, the ready ones first, each linking to its Review tab, and the broker an approval sends orders to. `?strategy=<id>` opens that Review tab |

```mermaid
flowchart LR
  L[Leaderboard] --> S[Strategy page]
  Y[Library] --> S
  T[Trial results] --> S
  R[Strategy review] --> S
  S --> O[Overview: verdict, follow]
  S --> Re[Results]
  S --> Rv[Review: approve, retire]
  S --> D[Details]
  S --> P[Tear sheet to print]
```

- **One verdict.** `strategyVerdict()` (`shared/strategy-verdict.ts`) turns
  the go-live check, the trial result and the robustness tests into Worth
  following, Promising, needs more data, or Not good enough yet, with the
  reasons in plain sentences. A deep drop, drift from the backtest or a
  failed robustness test gives Not good enough yet. Too few days or trades
  give Promising. `<app-strategy-verdict>` shows it, with the figures under
  a Details fold, and `compact` shows the pill alone in tables.
- **Never empty.** The page reads the tear sheet
  (`GET /api/strategies/{id}/tearsheet`) for every status, so an approved
  strategy shows the record it earned on trial. Without one, it says so and
  suggests following it on Paper.
- **One follow control.** `<app-follow-control>` (`shared/follow/`) is the
  Following or Paused switch and the follow modes in one row, with the
  current mode's line ("You get its signals. Nothing trades.") and your paper
  days. While Approve each trade and Automatic are locked, only Alerts only
  and Paper show, with one line on what unlocks the rest. A help tip next
  to each mode explains it. The strategy page's Follow panel uses it once you
  follow, and Today uses it for each row. Automatic asks you to type the
  strategy's display name, never its id, and the ticket's words and button
  follow the portfolio's PAPER or LIVE stamp.
- **Header actions.** The header offers one forward step: Put on trial,
  Approve (once the check passed) or Override, for any trader. Back on trial and
  Retire sit on the Review tab as quiet buttons, for its author and admins.

## Insights and risk

| Page | Route | What it does |
|---|---|---|
| Insights | `/insights` | The picked portfolio's value, beta, exposure and largest holding, why the value changed over a period, where the money sits (asset class, sector, currency or holding), returns over periods, a monthly returns heatmap, risk, which strategies agree with each holding, and the snapshot history |
| Behaviour | `/insights/behaviour` | How you trade by hand: manual and synced broker trades as round trips, P&L by holding time and weekday, win rate, the disposition effect, busy days, revenge trades after a loss, and what trading against the active strategies cost. It says how many trades it is based on, and a group of fewer than 5 trades shows no win rate |
| What moves together | `/insights/together` | Which holdings move alike and which carry the risk: share of the money against share of the risk, how many independent bets that is, how alike each two are, the companies inside funds, and a basket to try before you buy it. For a portfolio, a watchlist or typed names ([moves-together](moves-together.md)) |
| Risk | `/insights/risk` | Each measure against the limit it trades under (your own limits where they are stricter), today's VaR and ES with how often the model missed, each strategy's part with its alpha-decay check, and the daily history as a chart and a table |

```mermaid
flowchart LR
  I[Insights: GET /api/insights] --> R[Risk screen]
  P[GET /api/risk/policy] --> R
  L[GET /api/risk/live] --> R
  S[GET /api/risk/snapshots] --> R
```

- Both screens read the portfolio picked in the session rail (a synced
  broker account too) through `api/insights.service.ts` and
  `api/risk.service.ts`. `<app-insights-nav>` links them and the Cash flows, Tax and
  Behaviour screens (Overview, Risk, Cash flows, Tax, Behaviour), as
  underline tabs like the Notifications tabs (sections of one page).
- **Every number is explained where it shows.** Beta, gross exposure,
  net exposure and the largest holding have help tips, and "What these
  figures mean" under the tiles says each in one line with an example.
  The Returns panel works one example through change, the time-weighted
  and the money-weighted return. Asset classes read as words ("Equity").
  Strategies are named with `strategyDisplayName()`.
- **Why the value changed** (`value-change.ts`, `GET /api/insights/value-change`)
  reads as a statement: the value at the start, one line per cause with a bar
  that starts where the line above ended, the gain or loss, then deposits and
  withdrawals on their own neutral line, and the value at the end. What is
  left over always has a line, and a list under it says where it was found.
  The table under it has the same causes per holding and adds up to the gain.
- **Portfolio history** leads with the trading day a snapshot is for
  (`SnapshotView.as_of`) and links it to its trading run. When it was
  saved is a second column, hidden on phones.
- **Insights** reads `GET /api/insights`, `GET /api/insights/agreement` and
  `GET /api/portfolio/snapshots` (server paged). Each stance is a word and a
  mark (agrees, disagrees, has no view), never colour alone. Admins
  (`portfolio.totals`) also get "All portfolios" from
  `GET /api/insights/totals`: sums only, never holdings. While the sums are
  held back (fewer than three people with real money) it is one quiet line.
  The headline value is brass only for a live portfolio.
- **Partial, stale and failed figures look the same on every books page**
  (`shared/ui/figure-notes.ts`). `<app-left-out-note>` is a "Partial" tag with
  how many items are left out and why. `<app-stale-note>` says "As of" and
  the day in the warning tone. The server decides when an input is old
  (`stale_day`, `fx_stale_day`): a run, sync or price over one trading day, or
  an exchange rate over 5 business days older than the day it converts.
  `<app-write-error>` shows the server's sentence beside the button of a write
  that failed. What was typed stays, and no toast repeats it. One exception: a
  write that moves money passes `MONEY_WRITE_HEADERS`, and when nobody knows
  whether it went through, a toast says so too, because the page may be out of
  sight by then. A panel that fails to load has its own Retry and leaves the
  others alone.
- **Risk** puts each reading next to its limit in `limitRows()`
  (`pages/insights/limit-rows.ts`): largest holding, open positions,
  largest sector, asset-class weights, gross and net exposure, volatility
  and drawdown from `GET /api/insights`, against `GET /api/risk/policy`,
  and the VaR violation ratio from `GET /api/risk/live` against its 0.5 to
  1.5 band. At 80% of a limit a row reads "Near the limit". The status is
  always written out next to the meter. A holding the readings leave out, for
  want of a price or an exchange rate, is named under the list, and an old
  exchange rate is dated there. A limit whose
  measure could not be read says "No reading", never "Within limit", and the
  page lead counts it.
- **Your own limits.** The rows use `GET /api/risk/limits` `effective`:
  the system policy tightened by your own limits (largest holding, open
  positions, cash to keep). A row your own limit sets carries a "Your
  limit" tag, the smallest order size is said under the list, and "Change
  your risk limits" links to Settings. When your limits fail to load the
  system limits still show, and the page says so.
- The risk figures (VaR, ES at 95% and 99%, the VaR misses) each have a
  tip and a one-line reading ("on 19 days out of 20 the loss should be
  smaller"). "Strategy sleeves" is now "Each strategy's part".
- The chart draws the last 200 readings (`GET /api/risk/snapshots`, 95%
  VaR and ES in pane 0, the day's loss in pane 1). The table below it is
  server paged.
- New glossary terms: violation ratio, alpha decay and concentration.
  The money pages add a group of their own, "Your money and alerts":
  gross and net exposure, beta coverage, a strategy's part, base
  currency, lot, FIFO, specific lots, cost basis, wash sale, long term,
  cash flow, price alert and quiet hours. An entry may carry an `example`
  in numbers, shown on the glossary page (TWR, MWR and exposure do).
- **Inside your funds** (23.14, `pages/insights/look-through.ts`) reads
  `GET /api/insights/look-through` and shows single names, sectors or
  countries with each held fund split into what it owns. Each row says how
  much is direct and how much comes through which funds. See
  [look-through](look-through.md).
- **Market breadth** on Today (23.14, `pages/home/breadth-card.ts`) reads
  `GET /api/market/breadth`: up and down, the share above the 50 and 200
  day averages, new highs and lows and distribution days, each with a plain
  sentence and a dot whose colour is never the only signal. Display only.
  See [breadth](breadth.md).

## Live trading screens (Phase 19 wave 1)

| Page | Route | What it does |
|---|---|---|
| Going live | `/going-live?portfolio=` | One list of every step from paper to real money for one portfolio, in order, with one count and one next step (F52, U-15) |
| Real-money settings | `/profile/live/:id` | A broker portfolio's stage, allocation and account profile, which safeguards and account rules act on it, the dry-run preview, and its options state ("Real-money options: off" by default) with the options approval level, the options strategy that runs there and the key information documents |
| Broker gateways | `/health` (a panel) | Each IB Gateway: connected or down, the last good check, the fault, today's order messages per filled order against the broker's limit, and the auto strategies it paused |

```mermaid
flowchart LR
  G[Going live checklist] --> S1[Paper days, a clean replay, approved strategies]
  S1 --> S2[Broker connected and linked to the server]
  S2 --> S3[Your account checks]
  S3 --> S4[Read-only and broker paper stages, sessions, tests by the admin]
  S4 --> S5[Allocation, account profile, safeguards, preview]
  S5 --> S6[Real money stage]
  S6 --> S7[Switch a follow to Approve each trade or Automatic]
  P[Portfolios: your portfolios] -->|broker portfolios| L[Real-money settings]
  L --> A[Allocation: set by hand, reason, fresh code]
  L --> C[Account profile: US, EU or UK, cash or margin, retail or professional]
  L --> R[Safeguards and account rules, read only]
```

- **Going live checklist** (`pages/going-live/`). One page walks the whole
  path for the portfolio on screen, or `?portfolio=`, with a picker when
  there are several. It is one list with one count: the server's gates
  (`GET /api/portfolios/{id}/live/path`) and, before the last gate, what the
  console knows (Account profile, Safeguards, Preview the next orders), then
  Switch a follow to Approve each trade or Automatic. Broker connected is
  done only when the connection can trade and, for a provider with
  `needs_gateway`, the server's link to it is up too. The first step that is
  yours reads Next step and has the only primary button. Finished steps fold
  behind their count and keep their number. Before a broker is linked, the
  steps that need one read Needs a broker. A CSV portfolio such as DEGIRO
  stays read only. The steps only the broker sees are the person's own notes,
  folded under the list. The record, the real-money settings and your own
  limits fold below. A step's link, or a `#fragment` in the address, opens
  the right fold and goes there. The closed settings say the stage and the
  allocation in one line. Brass and LIVE show only at a Real money stage. The logic is `goingLiveSteps()` in
  `going-live-steps.ts`, the words of the gates are in `path-words.ts`, and
  the preview date is kept in the browser (`preview-memory.ts`).
  Real-money settings and Broker connections link to it.
- **What your broker offers** (`live-capabilities-card.ts`,
  `GET /api/portfolios/{id}/live/capabilities`). The real-money settings
  list each broker capability the portfolio needs by its account profile:
  account balances, the what-if margin preview (margin accounts), live
  quotes, borrow (books that may short) and executions. One the broker
  lacks reads "Not available at this broker" with what happens to opening
  orders (REQ-EXEC-BRK-18).
- **Stage words** (`shared/live-stages.ts`, docs/design/vocabulary.md):
  Simulated, Broker read-only, Broker paper, Practice, Real money, small,
  Real money, full. Practice takes the place of Broker paper at an exchange
  with no paper account. There the Stage card has "Ask the exchange", which
  checks each order type and places nothing (REQ-LEAD-COIN-18). The typed
  confirmation to move up is the next stage's name ("Broker paper"). Server
  sentences with stage ids go through `stageText()`.
- **Getting there.** Portfolios (`/portfolios`) lists "Real-money settings" next to each broker
  portfolio at any stage (`atBroker()` in `shared/live-stages.ts`). A paper
  portfolio has none, and the page says so and links the checklist.
- **Brass only for real money.** The page reads the stage from the stage
  card (`(stageChange)`). The header stamp, the brass allocation frame and
  red buttons show only at Real money, small or Real money, full. At
  Simulated, Broker paper or Practice the stamp is PAPER and the tickets are PAPER.
- **Stage everywhere.** `GET /api/portfolios` and `.../trading-modes` send
  `live_stage`, and a broker portfolio's `trading` is `live` only at
  `live_small` or `live_scale`. So the portfolio picker, Portfolios, ticket
  cards and linked accounts show brass and LIVE only for real money. Pass
  the stage to the stamp (`<app-mode-stamp [live]="..." [stage]="p.live_stage">`)
  and Broker paper reads BROKER PAPER in the paper style; the picker writes
  "(broker paper)" after the name (`portfolioModeNote()`). A broker
  portfolio Stonks only reads (a read-only connection or CSV imports, such
  as DEGIRO) gets a grey READ ONLY stamp (`[readOnly]`, `isReadOnly()` in
  `shared/ui/portfolio-picker.ts`) and "(read only)" in the picker. A
  manual order on an imported portfolio is refused in plain words: it is
  read only and has no trading account at a broker.
- **Allocation.** The page's one brass figure at a Real money stage, in a
  `.live-frame` panel. Unset reads "Not set" and "Nothing opens". A note says there are no
  automatic steps: Stonks never raises or lowers the amount, and a bad week
  only alerts. Set allocation needs an amount, a currency and a reason, then
  the order ticket and a fresh code (`StepUpService.ensure()`, and
  the interceptor on 403 `step_up_required`). `PUT
  /api/portfolios/{id}/live/allocation`, permission `live.manage`.
- **Account profile.** Three `<app-segmented>` choices, with one line each
  on what the choice means (settlement days, day trades, fund documents).
  Save profile keeps the stored currency, currency policy and wash sale
  mode, and turns shorts off on a cash account. A missing profile is a 404
  from the API, which the page reads as "Not set".
- **Safeguards and account rules, read only.** `GET /api/portfolios/{id}/live/rules` lists
  each safeguard with On or Off from the policy the book follows, and
  each account rule with whether it applies to the profile. Words for every
  rule live in `shared/live-rules.ts`.
- **Options** (roadmap 17.8, `live-options-card.ts`). A lamp reads
  "Real-money options: off" until the portfolio's own trader has set an
  approval level and it is at `live_small` or higher, and the card lists
  what is missing. While an admin has turned options off for the whole
  server the card shows one line, "An admin has turned off new option
  positions on this server", with the rest folded under "Why, and the
  approval level" (F58). The owner
  picks the level (None, Covered, Spreads, Naked) with a reason, then the
  order ticket (LIVE) and a fresh code. `GET` and `PUT
  /api/portfolios/{id}/live/options[/approval]`, permission `live.manage`
  for the change.
- **Options strategy** (`live-option-strategy.ts`, REQ-LEAD-OPT-2 and -4).
  Under the options card: the strategy that runs with real money, or the
  paper runs with complete evidence to pick from, or one line on what is
  missing with a link to the Options page. Starting one asks for a live
  ticket, a reason and a fresh code. **Key information documents** lists
  what the trader found per underlying and what the broker refused, with
  a form to record an answer. It opens by itself when the account needs
  documents.
- **Trading run detail.** A risk adjustment tagged `account_rules.<rule>`
  reads "Account rule: Settled cash only", a live safeguard its own name
  (`liveAdjustmentLabel()`).
- **Fine order state.** `<app-order-status>` takes `state` besides
  `status`, and the state wins when the order has one: Pending, Sent,
  Working, Partially filled, Filled, Cancelling, Cancelled, Expired,
  Rejected and Outcome unknown. Sent, Working, Cancelling, Expired and
  Outcome unknown carry a line on what they mean. The orders list, the
  trading run detail and the strategy page show it. The status filter keeps
  the coarse statuses.
- **Broker gateways.** `<app-gateway-panel>` on Health reads `GET
  /api/brokers/gateways` every minute. Each gateway is a card with its
  PAPER or LIVE stamp and Connected, Down or Not checked yet. A down
  gateway shows the fault and detail. Paused auto strategies link to their
  page, where auto is turned on again with a fresh code. Other people's
  paused books show as a count only. The `broker:<gateway>` health checks
  still count toward the overall state, but leave the Runs list.

## Intraday engine (Phase 21.3.4)

"Live" only means real money, so the page is Intraday engine (it can
drive paper portfolios too).

| Page | Route | What it does |
|---|---|---|
| Intraday engine | `/live` | Each intraday engine: running or not and a standfirst built from the data, its status as a summary strip (market, last bar closed, bars closed, started, silent for), speed (latency in mono) beside the price stream, and steps that failed |

- **Getting there.** System group, admins. The page reads `GET
  /api/stream/status` (`data.read`) every 15 seconds and on Refresh.
- **Engine card.** One card per engine, headed by its id, with a status
  pill in words: Running, Market closed, Reconnecting, Silent, Not
  reporting or Stopped. A line under it says what that means for trading.
  A silent engine shows how long it has been silent, and a banner counts
  the engines that need a look.
- **Price stream.** Connected or not, the source, the age of the last
  price, bars built, late prices dropped, connection drops, gaps, and the
  last problem in plain words. An admin also gets the raw error (scrubbed
  of keys by the API) behind Details for admins.
- **Speed.** Median and 95% upper estimates from the histograms, the
  slowest order and how many orders were measured. Nothing measured yet
  reads so.
- **Intraday P&L.** A section for P&L per portfolio: today's P&L as bars either side of zero (`role="img"` with a summary), then each portfolio's figures. Until live marks exist
  (21.3.3) it shows the API's note.
- **No engine.** An empty state in an Engines panel says intraday
  trading is off (the default, and what turns it on), or that minute
  prices are on and the engine has not reported yet, with a link to
  Schedule.
- Words avoid system names: "late prices", not ticks. `live-state.ts`
  holds them, with tests.

## Assistant, cash flows and tax (Phase 20)

| Page | Route | What it does |
|---|---|---|
| Assistant | `/assistant`, `/assistant/<id>`, `/assistant/<id>?m=<message>` | Chat with the AI assistant: your chats with search, the chat, header chips for what it can do, skills, attachments and settings |
| Assistant tasks | `/assistant/tasks` | Questions the assistant asks for you on a schedule: when each runs next, how the last run ended, its history, one switch that pauses all, and your briefings |
| Assistant quality | `/assistant/admin` | Admins only: speed and use by model and prompt version, next to the thumbs-down rate and the unverified share |
| Cash flows | `/insights/cash-flows` | Returns with deposits and withdrawals left out, the list of flows, a form to record one, and "Correct" on an entry recorded by mistake: a linked entry of today takes it back and the first one stays |
| Period report | `/insights/report` | One month, quarter or year: TWR and MWR beside the benchmark, net deposits, realised and unrealised P&L, fees, dividends and the largest drawdown, each with the days it covers, as CSV or a page to print |
| Books history | `/insights/history` | Every deposit, withdrawal, correction, tax setting change, lot pick, statement import and undo of the portfolio, with who, when and the values before and after |
| Tax | `/insights/tax` | Base currency, where you file, the lot method, US wash sales, specific lot picks, the yearly gains and dividends CSVs, and the open lots on a day as CSV |

```mermaid
flowchart LR
  L[Chat list] --> P[assistant.page]
  P --> V[chat view: transcript and composer]
  P --> H[header chips and sheets]
  P --> K[skills, attachments, settings]
  V -. ports .-> P
```

- **The page and the chat view.** `pages/assistant/assistant.page.ts` holds
  the list, the header chips, the sheets, skills and attachments. The
  transcript and the composer are the chat view (`pages/assistant/chat/`).
  They talk through the ports in `pages/assistant/contracts.ts`: status,
  attachments, skills, sign in again, the sheet stack and the announcer.
- **Chats.** The list (`shell/chat-list.ts`) groups chats by Today,
  Yesterday, Previous 7 days and Older, with pinned ones on top. Search
  filters titles; with no title match, Search message text finds the
  message and opens the chat at it. A row marks Answering and Suggested
  order waiting. More has Rename, Pin, Archive, Export and Delete. Delete
  shows Undo for 10 seconds; Recently deleted keeps chats for 7 days. A
  chat with a suggested order waiting asks first whether to discard it.
- **Header chips.** What the assistant can do now (Research only, Can
  suggest orders, Paused until), the skill, the portfolio with its PAPER or
  LIVE stamp, the model, Thinking and Context. Each opens its sheet. The
  envelope sheet links to Stop trading.
- **Skills.** "/" in an empty box or the Skill chip opens the menu:
  Built-in, then My skills. The editor checks fields as you leave them,
  saves a version, and offers Load version or Save as a copy when another
  tab saved first. Built-in skills are read only.
- **Attachments.** The + button: Camera, Photos, Files and Tools on
  phones, Files and Tools on desktops. Images, text files and videos up to
  60 seconds; a video becomes up to 8 frames in the browser. Each file is
  checked before upload and says why when it is refused.
- **States.** Not set up (admins see the steps), checking, model offline
  (Send waits with a countdown; the list, search and skills still work),
  offline, a model on another machine (admins accept it), signed out (a
  sign-in sheet keeps your message), and halted (one line by the message
  box).
- **Keys.** Ctrl+K searches chats, Alt+N starts a new chat, Ctrl+/ lists
  every key, F6 moves between regions, and "/" outside a field goes to the
  message box unless single-key shortcuts are off in settings.
- **Phones.** The list is its own screen behind the list button. The
  composer stays above the keyboard, and the bottom nav steps aside while
  you type.
- **Trace.** "How the assistant got there" in the More sheet lists each
  turn's model, prompt version and the tools it ran. Metadata only.
- **Approvals.** A suggested order from the assistant quotes your message
  and its time and links back to the chat, or says Conversation deleted.
- **Cash flows.** Recording a deposit or withdrawal moves the paper book's
  cash, so it confirms as a ticket (`portfolio.manage`). A broker book gets
  its flows from the sync, so the form is replaced by a note. The page
  works one example through both returns, says before you type that a
  withdrawal can take at most the cash (and refuses more), and that
  nothing can be recorded while a trading run is running.
- **Returns.** Insights shows each period's change (deposits count) and its
  time-weighted return (they do not), the money-weighted return (per
  year over a year or more, else since the start)
  and net deposits. Today's portfolio card adds a one-line summary. Both
  show the value in the base currency when it differs, or which exchange
  rate is missing (`shared/base-currency.ts`). Glossary terms: time-weighted
  return and money-weighted return.
- **Monthly returns.** `InsightsView.monthly_returns` is the time-weighted
  return of each month from the daily values, so a deposit is never a
  gain. `<app-monthly-returns>` (`shared/ui/monthly-returns.ts`) draws it:
  a row per year, a cell per month shaded by sign and size (three steps),
  the signed percent in every cell and the year compounded at the end,
  headed "Year total" (the first column is "Year"). Where the grid does
  not fit (a container under about 46rem: phones, narrow panels) it
  stacks by year instead: the year and its total, then only the months
  from the first to the last with a return, so the latest month is never
  off screen. A container query decides, so the tear sheet, which uses
  the same component, gets the same behaviour.
- **Tax.** Save stays off until something changed. While the portfolio
  trades real money (`TaxSettingsView.locked`, a Real money stage) base
  currency and where you file are locked: the page says so above the
  form, why (they are the broker account's profile too, and the account
  rules and tax files rely on them) and how to change them (back to
  Broker paper on the live settings page). The base currency field is
  disabled and where you file shows as text. The lot method and wash
  sales still change. Lots, FIFO, specific lots, cost basis, wash sale
  and long term have help tips. Specific lots
  (`<app-lot-picks>`) lists your sales, then the earlier buys of that ticker
  with a number field each. Picks may not add up to more than the sale.
  "Use oldest first" clears them. The yearly CSVs download through
  `TaxService.download()` and `saveFile()`. "Open lots on" (a day, today by
  default) downloads every lot still held with its cost basis, days held,
  short or long term, the day it turns long term and the gain at the latest
  close (`TaxService.openLots()`, `GET /api/tax/exports/lots`).

## Trader workspace (Phase 13)

| Page | Route | What it does |
|---|---|---|
| Get set up | `/welcome` | The first-run guide: protect your account, follow a strategy, turn on alerts, then two optional steps (a paper portfolio, a watchlist). Each can be skipped, kept per user on the server. Admins also see the install checklist |
| Watchlists | `/watchlists` | Your own ticker lists: create, edit, delete, open in the lab, chart a ticker |
| Charts (the instrument page) | `/charts`, `/charts/:ticker?vs=` | Daily candles, volume, moving averages, your fills (B and S) and strategy signals; About the ticker (profile, next earnings and ex-dividend dates, recent filings and news, its universes and your screens); a forecast fan for traders; other tickers compared on one scale, the rolling Sharpe and drawdown, with the fills and signals listed below |
| Leaderboard | `/leaderboard` | The comparison view: every strategy ranked by its verdict, with its status and verdict, each linking to its strategy page |
| Tear sheet | `/strategies/:id/tearsheet` | The printable version of the strategy page: verdict, trial figures and curve, monthly returns, test book trades, robustness tests, go-live check, status history, Download PDF |

```mermaid
flowchart LR
  T[Today: setup card] --> W[/welcome]
  W --> F[Follow] & A[Alerts] & P[Portfolio, optional] & L[Watchlist, optional]
  L --> C[/charts/:ticker]
  L --> Lab[/lab?tickers=...]
  B[/leaderboard] --> S[/strategies/:id] --> TS[/strategies/:id/tearsheet]
```

- **First-run guide.** `GET /api/onboarding` returns each step as `done`,
  `skipped` or `todo`, and `derived` when the data shows it done (a second
  factor, a portfolio, a watchlist, a subscription, a push device).
  `PUT /api/onboarding/steps/{step}` stores a skip or a done mark
  (`todo` clears it), `PUT /api/onboarding` closes or reopens the guide.
  A step the role cannot do is left out: a viewer gets no watchlist step
  (`STEP_PERMISSIONS` in `app/onboarding.py`).
  The first sign-in ends on this page. Follow a strategy lists the
  strategies with one Follow button each, on a new paper portfolio.
  The portfolio and watchlist steps are optional: `complete` and the
  progress ("2 of 3 done") count only the other three (FR-01).
  `<app-setup-card>` shows on Today while `show` is true, except on a first
  visit (no portfolio, no follow, nothing waiting): then `<app-first-use>`
  takes the place of every card with one sentence and one action, and an
  admin of an install with no prices is sent to load them first. Admins read
  `GET /api/onboarding/system` (`operations.run`): data source key, first
  data load, a backup on disk, a running scheduler, each with a link to fix it.
  Profile links back to the guide. The page is a checklist of big step
  rows on hairlines: a state glyph (a check when done, the number when to
  do, dashed when skipped, accent when open), the title, one sentence and
  the state pill with a chevron. The open step shows its form in a sheet
  under the row. The standfirst says "1 of 3 done. Next: follow a
  strategy." There is no hero.
- **Watchlists.** `WatchlistContextService` (`core/watchlists/`) holds your
  lists and the one picked as a filter, remembered per browser.
  `<app-watchlist-filter>` ("Show") sits in the Today and chart headers;
  Today keeps fills and signals of the picked list's tickers (a signal's
  ticker is read from its title). "Open in the lab" goes to
  `/lab?tickers=A,B`, and both lab forms start from those tickers.
- **Charts.** `GET /api/charts/{ticker}` returns the bars, your fills in the
  picked portfolio (none without one) and every strategy's signal events.
  `<app-price-chart>` (`shared/chart/price-chart.ts`) draws them through
  `ChartEngine.createPrice`: candles in gain and loss colours, volume in grey
  along the bottom, overlays, markers (B below, S above, dots for signals).
  Moving averages are computed in the page (`pages/charts/chart-data.ts`)
  over 199 extra bars so the 200-day line starts at the left edge. The wheel
  scrolls the page; zoom with the range buttons, a pinch or the price axis.
- **Compare, rolling Sharpe and drawdown.** Under the candles,
  `GET /api/charts/compare?tickers=&limit=&window=` returns each ticker's
  adjusted close rebased to 100 on the first day they all have a price, its
  drawdown from the running peak and its rolling Sharpe (the window's bars
  before the range feed the first points; 365 days a year for crypto).
  Compare adds up to five tickers next to the chart's own, kept in `?vs=`
  so a link reopens the same view, each a categorical line
  (`pages/charts/compare-data.ts`), with a table of change, worst drawdown
  and Sharpe. The second panel draws the ticker's rolling Sharpe (3M, 6M or
  1Y window) with its drawdown below. Both go through
  `<app-time-series-chart>`, so the `ChartEngine` seam stays the only door
  to the charting library.
- **Leaderboard and tear sheets.** `GET /api/strategies/leaderboard?sort=`
  (`verdict`, `drawdown`, `trades`) and
  `GET /api/strategies/{id}/tearsheet`. The test book value is a `primary`
  line, never brass. The status words come from `shared/governance-labels.ts`
  and the verdict from `shared/strategy-verdict.ts`.
- **Download PDF.** The tear sheet's Download PDF opens the browser's print
  dialog, where you pick Save as PDF (`PrintService`, `shared/print.service.ts`).
  No PDF library runs on the server: WeasyPrint needs GTK libraries that do
  not install cleanly on Windows, and a headless browser would grow the
  Docker image a lot. The print stylesheet at the end of `styles.scss` keeps
  only the content, on white, without the chrome bar, the session rail, toasts
  or buttons, and keeps panels and table rows whole. A dark theme switches
  to light for the print and back, so charts print in ink colours. Add
  `.print-only` or `.print-hide` to show or hide a block on paper. The
  backtest tear sheet file (`stonks report --backtest`) carries its own
  print rules, so it saves to an A4 PDF the same way.
- **Risk limits.** `<app-risk-limits-panel>` in Settings reads
  `GET /api/risk/limits` (system, yours, what you follow, ignored) and saves
  with `PUT /api/risk/limits` (`portfolio.manage`). Percents are typed 0 to
  100 and sent as fractions. A limit looser than the system one is kept but
  changes nothing, and the panel says so.
- **CSV downloads.** `<app-export-button kind="...">` calls
  `ExportsService.download()`, which asks the generated client for a blob
  (`responseType: 'blob'`) over the session, then saves it through a
  temporary link. Orders and fills (Orders page), the journal (Trade costs),
  P&L and snapshots (Insights) and lab trials (Lab history, and one run).
  A failure toasts the API's reason. A file holds the newest 100,000 rows
  at most. When the cap cuts one, the server's file name ends
  `-cut-<first day>-to-<last day>` and the button toasts File cut short
  with the rows kept and the days they span (`X-Export-Cut`,
  `X-Export-Range`).

## Trader screens added in Phase 20

| Page | Route | What it does |
|---|---|---|
| New order | `/orders/new` | The order ticket: Review order, place it, and change or cancel your working orders by hand |
| Suggested orders | `/tickets` (the old `/orders/drafts` redirects) | Orders the assistant proposed, in the Approvals inbox, each a ticket to approve (fresh code) or reject |
| Price alerts | `/notifications/price-alerts` | Make, switch off, change and delete price alerts, and see when they fired |
| Alert settings | `/notifications/settings` | Every alert setting in one place: what reaches you and when, and where it reaches you |
| Telegram | Alert settings, Where alerts reach you | Link status, a one-time link code, and Unlink |

```mermaid
flowchart LR
  F[Fill the ticket] --> L{Real money?}
  L -->|yes| S[Fresh code] --> C
  L -->|no| C[Review order: preview]
  C -->|409 order_refused| R[Plain refusal, accept a smaller order]
  R --> C
  C --> T[Ticket: side, PAPER or LIVE]
  T --> P[Place order] --> W[Your orders by hand: Change, Cancel]
```

- **Order ticket.** `pages/orders/manual-ticket.page.ts`. A side sheet on the right of your orders by hand (a bottom sheet first on phones), with the PAPER or LIVE stamp on top and a brass edge for real money. Side, ticker, quantity, market or limit, the trade plan and a reason (kept with the order). Side is a two-segment control: Buy turns green and Sell red when picked, and a line under it says "You are buying" or "You are selling" with the side tag (M13). Preview rows in mono say the order so far, and the confirm is brass (`btn-live`) on a LIVE portfolio, the primary otherwise. **Review order** is the one step (PO-08): it calls `POST /api/orders/manual/preview`, where every halt and risk rule runs and nothing is placed, then opens the order ticket (`ConfirmService`, `ticket`) with any cut by the risk limits or a halt note. At a broker the ticket also shows the latest quote next to the last close, the commission, the margin and the buying power (`broker-preview.ts`), and with market depth in the broker login the spread and the cost of filling the order through the book. A check past 2 s (5 s for real money) says it is still running. **Place order** on the ticket places it, **Cancel** sends nothing. A paper limit the last close does not meet stops here: the reason shows at the limit field and nothing is placed. A refusal reads in plain words (`order-refusal.ts`). A real-money book asks for a fresh code first (`StepUpService.ensure()`) and the ticker typed on the ticket. `?ticker=&side=` prefill it.
- **Refusals.** A 409 `order_refused` carries `risk_adjustments`. `refusalOf()` (`pages/orders/order-refusal.ts`) reads them from `ApiError.problem`, the whole problem body. `<app-order-refusal>` lists each rule with what it did ("Cuts 100 to 40", "Drops the order") and, when the rules allow a smaller order, offers **Accept a smaller order**, which sends `allow_reduce` and checks again. Preview, place and change are silent: the ticket shows the failure, so no toast repeats it.
- **Idempotency.** The ticket sends its own `client_id`. A new key is made when the order changes and after it is placed, so a retry of the same order never places it twice.
- **Change and cancel.** "Your orders by hand" lists `GET /api/orders?origin=manual`. A working order (pending, submitted, partly filled) has **Change** (`<app-order-change-sheet>`: new quantity or limit and a reason, the same refusal panel) and **Cancel** (a reason, `<app-status-change-dialog>`).
- **Suggested orders.** The Approvals page reads `GET /api/orders/drafts` once: pending ones under Waiting for you, the rest under History. `pages/tickets/suggested-orders.ts` shows them. **Approve** asks for a fresh code, shows the order ticket (the ticker typed for real money), then calls `.../approve`. A refused approval shows its reason on the card, and the order turns rejected. **Reject** takes an optional note.
- **Notifications.** `<app-notifications-tabs>` is an underline tab row: Inbox, Price alerts and Settings (the Alert settings page). The standfirst counts the unread items. Each inbox row has its category's glyph in a sunk squircle, the title and message, and the time with Mark read and Open on the right. Unread rows carry a 3px accent edge and the word Unread.
- **Price alerts.** Alerts check each day's closing price after the evening data update. Those of people who may see real-time prices are also checked on them while the market is open, when the data plan has them. Each alert's detail says when it is checked ("On daily closes, 40 min after the session close", or "While the market is open, and on the close 40 min after it"). The editor watches one ticker or a watchlist and fires when the price rises above or falls below a level, or moves by a percent either way over some days (`pct` is in percent, 8 means 8%). Changing an alert keeps its target and condition and starts it fresh. Firings are a server-paged table filtered by alert, with the ticker linking to its chart.
- **Latest prices.** `<app-live-price>` (`shared/ui/live-price.ts`) shows a ticker's newest price with its age and source on Holdings, watchlists, the instrument page and the order ticket: "Real time, Cboe only, 3 s ago" for up to 60 seconds in market hours, then "Price from 15:31", then "Close of" its day. `LivePricesService` (`core/live/`) asks `GET /api/live-prices` for the whole page at once and takes `prices` events from the shared console stream. Never call such a price Live: that word means real money. Settings, System names who sees them (`pages/settings/live-price-access.ts`).
- **Telegram.** `<app-telegram-link>` (`pages/notifications/telegram-link.ts`) reads `GET /api/telegram/link`. **Get a link code** shows `/link CODE` once in `<app-one-time-secret>`, with **Open Telegram** (the bot's `t.me` link with the code in it, so Start links the chat) and the time it runs out. The panel reads the status again when the person comes back to the page. **Check the link** does it by hand. **Unlink** asks first. Without a bot on the server the panel says so and offers nothing, and an admin also gets the next step (the operations guide's Telegram section).
- **Alert settings** (`pages/notifications/alert-settings.page.ts`) is its own page and the one home of every alert setting, the third tab of Notifications. Two groups, in this order: "Where alerts reach you" (`<app-telegram-link>` first, the main channel without a broker, then `<app-notification-settings>` (Push on this device), `<app-push-devices>` (Your devices), and More channels: Email and the webhook through `[only]="['webhook']"`), then "What reaches you, and when" (`<app-notification-prefs [only]="['channels', 'events', 'quiet']">`: Which alerts go where with a one-line hint per alert on wider screens and Send a test notification, upcoming events and economic releases with the countries folded, quiet hours, Hide money amounts in Telegram answers too, Briefings while the server has them on, and a Price alerts panel that links to the tab). The grid shows a column only for a channel that is set up: Push, Telegram once linked, Email and Webhook once added under More channels. The server's own `log` channel is never offered. Two columns on a desktop, one on a phone. Settings has no alerts section, and the Inbox no longer carries the devices list.
- **Daily summary** (`pages/notifications/daily-summary.ts`) lists every category with its count of the last 7 days and a switch to get it once a day, plus the time. **Not delivered** (`failed-deliveries.ts`) lists messages no retry could deliver, with Send again. It shows only while there are some.
- **Opened from outside.** Links in push, email and Telegram messages carry `?notice=<feed row>`. `OpenedNoticeService` (`core/notify/`) marks that row read after the navigation and takes the parameter off the address.
- `<app-notification-prefs>` shows one titled panel per part (`[only]` picks some; all by default). The alert settings table scrolls inside its own box on phones.

## Calendar, news and the screener (20.7, 20.8)

| Page | Route | What it does |
|---|---|---|
| Calendar | `/calendar` | Earnings, ex-dividend dates, economic releases, SEC filings and news for your holdings, a watchlist, some tickers or everything |
| Screener | `/screener` | Filter instruments on price and fundamentals, keep screens, and save one as a universe for the lab |

```mermaid
flowchart LR
  S[Whose events: holdings, watchlist, tickers, everything] --> C[GET /api/calendars]
  S --> N[GET /api/calendars/news]
  C --> T[Show: All, Earnings, Ex-dividend, Economic, Filings, grouped by day]
  N --> P[News tab: mood per ticker, newest articles]
  F[Screener form] --> R[POST /api/screener/run] --> M[Matches table]
  F --> V[Save screen] & U[Save as a universe: rule or snapshot]
```

- **Needs a data plan.** Calendars, news, fundamentals and option chains come with a paid data plan. `GET /api/market/data-coverage` says which kinds the lake holds at all, and `<app-data-plan-note kind="...">` (`shared/ui/data-plan-note.ts`) says plainly when one is missing, instead of an empty page that looks broken. Traders read who can fix it; admins read what to do and get a link (Data, or the schedule for the calendar update). It renders nothing while the data is stored or unknown. The Calendar, the News tab, the screener's filters, the factor library and Options research show it. `provideFakeDataCoverage()` (`src/testing/fake-data-coverage.ts`) keeps specs free of the call.
- **Calendar.** `pages/calendar/calendar.page.ts`. "Whose events" picks the scope. Watchlists offers one list or all of them, and Tickers waits until you name some. From and To span at most 120 days, checked before any call. Show picks All (the default: earnings, ex-dividend dates and economic releases together), one kind, Filings or News, and counts each. One kind (Earnings, Ex-dividend, Economic, Filings) can also show as a sortable table, 50 rows a page, through the View switch (Agenda or Table, remembered on the device). Events read as an agenda grouped by day (`groupByDay()` in `calendar-view.ts`): a sticky mono date row (Today, Tomorrow or Yesterday beside it), then one row per event with its time, a type chip (Earnings, Ex-dividend, Economic, Filing), the ticker or release, a meta line and its figures on the right. The filters sit in a 380px column on the right (first on phones and tablets). Countries shows on the All and Economic views. A cut read says so. `?ticker=&date=` opens one ticker from that day, which is where the event alerts link. `?country=&date=` opens the Economic tab for one country, where the economic release alerts link. The Economic tab shows each release's importance. The Filings tab lists the SEC current reports (8-K) in `CalendarView.filings`: when filed, the ticker, the form, what it announces in words (`filingItemsLabel()`, "Item 5.02" when the name is unknown) and "Open on SEC" in a new tab, over http or https only. The link is 44px tall on phones. Filings are past events and follow named companies, so the empty state says to pick an earlier From date, or a narrower scope than Everything. Pure helpers live in `calendar-view.ts`.
- **News.** `<app-news-panel>` (`pages/calendar/news-panel.ts`) takes the scope as `query`. Everything has no news, so the panel asks for a narrower scope and calls nothing. Each ticker gets a cell in a hairline strip (the 30-day score weighted by articles, in words, a shape and a signed number). Articles are rows: the age in mono on the left, the title, then the ticker tag, source and mood. They link out only over http or https, in a new tab.
- **Ticket warning.** `<app-earnings-warning>` (`pages/orders/earnings-warning.ts`) sits under the ticker on the order ticket. For a full ticker it calls `GET /api/calendars/earnings-warnings` silently and shows one warning line when the report falls before the next open, with a link to the calendar. A failed check shows nothing and never blocks the ticket.
- **Event alerts.** Alert settings has an Upcoming events row in the channel grid (where they reach you) and an Upcoming events panel with one switch per kind (earnings, dividends, economic releases) plus the economic release importance and countries. A kind switched off sends nothing, not even to the Inbox.
- **Screener.** `pages/screener/`. Where to look (a universe, a date, asset classes, sectors, exchanges, lowest price and dollar volume), metric filters from `GET /api/screener/metrics` grouped by price and fundamentals, then sort, rows and extra columns. Percent metrics are typed in percent (8 means 8%) and sent as fractions. `screen-form.ts` turns the form into a spec and back, and says what is wrong in words before anything is sent. Results link each ticker to its chart and format each column by the metric's unit.
- **Layout.** The builder is a 320px column on the left with the matches and screen alerts on the right (stacked on phones, the builder first). Screen alerts are rows: the screen and its state on the left, the When select on the right, and the new names found as ticker tags.
- **Saved screens.** Your screens are filter pills above the builder, the open one filled with ink. A pill opens the screen ("Open <name>") and its small cross deletes it ("Delete <name>"). Open reads the screen by id and fills the form. Save changes stays off until something changed. Delete asks first.
- **Save as a universe.** `<app-save-universe-sheet>` asks for a name and a short name (the universe id), then the members: Re-run the screen (rule mode, from a start date, weekly, monthly or quarterly) or Today's matches (snapshot mode, with the survivorship warning). An unchanged saved screen goes by its id, so the universe follows it. The call is silent and a refusal shows in the sheet. The page then shows the saved universe and the server's warnings.
- `TableColumn.display` gives a column its own text (a unit per column) while sorting still uses `value`.
- `provideFakeCalendars()` (`src/testing/fake-calendars.ts`) keeps specs of pages that embed a calendar piece free of calendar calls.

## Smaller comforts (23.17)

| Page | Route | What it does |
|---|---|---|
| Demo portfolio | `/demo` | Open, look around in and remove a sample book of made-up holdings and prices |
| Import a CSV statement | `/connections/import` | Map a broker's CSV onto trades, dividends and cash flows, or read a DEGIRO export with its preset, preview, import and undo |

- **Privacy mode.** `PrivacyService` (`core/privacy/`) holds one switch per device (localStorage). While on, `formatMoney` returns a mask, so the money pipe, tables, tiles and chart axes hide amounts. Percentages, counts and dates stay. `html[data-privacy="on"]` is there for a figure a page formats itself. Text written elsewhere (toasts, the Inbox) goes through the `privateText` pipe, which masks every number with a currency beside it, and `PrivateTitle` does the same for the tab title. In the background `html[data-covered]` empties the page, so a phone's app switcher shows no figures. Hide money amounts in the account menu (and the More sheet on phones), the palette, `h` and Alt+Shift+H (always on) toggle it, and Settings has a check box.
- **Demo portfolio.** `pages/demo/demo.page.ts`. A band with the PAPER stamp says Sample data above the value, the curve and the facts. The instruments end in `.DEMO`. Get set up (Open the demo portfolio) and the setup card on Today (See a demo) link to it.
- **Screen alerts.** `<app-screen-alerts>` (`pages/screener/screen-alerts.ts`) sits under Your screens. A When select per screen turns an alert on (Daily, or Weekly on a weekday), Remove asks first, and the newest finds list below. The Screen alerts row in the notification settings decides where alerts reach you.
- **CSV import.** `pages/connections/statement-import.page.ts`, linked from Broker connections. The first Preview sends no mapping and fills the column selects from the server's guess. Preview and import are silent calls, and a refusal shows under the buttons. Save this mapping as keeps the columns under a name for the next file with the same headers, and Saved mappings at the bottom lists and deletes them. Undo asks the server what else it changes first, and the dialog names each effect. Pure helpers live in `statement-mapping.ts`.
- **Broker exports (DEGIRO).** What file is it? on the import page picks a broker export (`GET /api/statement-imports/presets`), Find out from the headers (the default), or Another broker: I map the columns (`preset: none`). A preset reads the columns itself, so the mapping panel stays hidden, and the preview says Read as DEGIRO Transactions, Dutch, with notes on what it left out. A holdings export (DEGIRO Portfolio) asks the day of the export. `?preset=degiro_transactions` opens the page with that export chosen (router input binding). Broker connections shows `<app-broker-exports-panel>` (`broker-exports-panel.ts`): each broker read from its exports, marked Reads only, with a link per export and where to find it. DEGIRO is never offered as a connection. See [DEGIRO](design/degiro.md).

## Options research (17.6)

| Page | Route | What it does |
|---|---|---|
| Options | `/options` | Read a stored chain with IV and Greeks, draw a structure's payoff, list the options strategies, backtest one and run one on paper each day |

```mermaid
flowchart LR
  U[GET /api/options/underlyings] --> P[Underlying and date]
  P --> C["GET /api/options/chains/{underlying}"] --> T[Chain table]
  P --> Y[POST /api/options/payoff] --> D[Payoff diagram]
  B[Backtest form] --> J[POST /api/options/backtests] --> R[Equity, figures, checks]
```

- **Note.** The page opens with "What you start on this page trades on paper." With no chains stored it shows the data-plan note.
- **Strategies that run each day.** `<app-option-runs>` (`option-runs.ts`) lists each run (`option-run.ts`): the PAPER stamp, the paper tape (one cell per trading day it needs, printed for each day that counted), its last day in one sentence, the three checks before real money and its orders with the worst loss in euro. Stop asks for a reason. The start form picks a strategy, underlyings, settings and paper money, and is open until there is a first run. Words come from the codes the API sends, so they are in Greek too (`option-runs-view.ts`).
- **Plain names.** Options strategies show their names in words (`optionsStrategyName`), pricing models by name ("Barone-Adesi Whaley (American)", `pricingModelName`), and chain columns keep short forms in capitals ("Call IV"). IV, delta, gamma, theta, vega and open interest carry glossary tips.
- **Chain.** `pages/options/options.page.ts`. Underlying, date (empty means the latest stored day), expiry and a Show switch for both sides, calls or puts. A dense table with calls and puts mirrored around the strike column (calls read outward from the strike), in-the-money cells shaded in accent soft and the underlying's price marked between two strikes. Phones keep bid, ask and delta each side. A hint names the units: theta per share per day, vega per share per vol point. Generated chains carry a tag, "Generated chains, not market quotes".
- **Payoff.** Pick a structure from `GET /api/options/structures`. Its fields follow the parameters it reads (days to expiry, delta, long leg, short leg or wing delta). `<app-payoff-diagram>` (`payoff-diagram.ts`) draws the profit at expiry in SVG: the line, gain and loss shaded on either side of zero, today's price dashed. The cost, max loss, max gain ("Unlimited" when there is no bound) and breakevens sit above it and the legs below. The SVG has `role="img"` and a one sentence summary. A payoff the chain cannot supply shows inline with Retry.
- **Strategies.** Each options strategy with its structures and hypothesis.
- **Backtest.** `<app-options-backtest>` (`options-backtest.ts`) fills the underlying and window from the first stored underlying. Strategy parameters use `<app-param-form>`. It needs `lab.run` (a permission note otherwise), runs as a job followed with `JobFollower`, and shows return, Sharpe, drawdown, fills, the equity chart and each validation check with the verdict. On generated chains it says the result is never evidence.
- Pure helpers (chain columns, payoff scaling, leg text, the backtest form) live in `options-view.ts`.

## Universes (20.10)

The Data page and Halts lead with **Held back by our data** when stale or
disputed prices stop trading or left a buy out: the tickers, the reason and
each of your portfolios with its PAPER or LIVE stamp (`GET /api/data/holds`,
`pages/data/data-holds-panel.ts`). Coverage stamps LIVE on a ticker one of
your live portfolios holds. An empty page names one step, by role
(`pages/data/empty-data.ts`): an admin adds a key and loads prices, anyone
else asks an admin. Raw errors sit in `<app-admin-detail>`, which shows only
when the API sent `error_detail` and the person is an admin. It is closed
at first and has a Copy button. Never print a raw error another way.

Admins find Universes in the System group of the menu. The Data page links
to it, and so do the screener and the lab forms. Anyone signed in can open
and read it from those links. Creating,
editing, refreshing and fetching data need `lab.run`. Delete is for
admins.

```mermaid
flowchart LR
  L[List: kind, members, last refresh] --> N[New universe]
  L --> D[Universe page]
  N --> E[app-universe-editor]
  D --> E
  E -->|POST or PUT /api/universes| D
  D --> M[Members on a date]
  D --> H[Membership history]
  D --> R[Refresh job] --> M
  D --> F[Fetch missing data job]
  D --> X[Delete: type the id]
```

- **List.** `pages/universes/universes.page.ts`. Each row has its kind,
  member count and last refresh. "Changed since" marks a universe whose
  definition changed after its last refresh, so its members are behind.
- **The form.** `<app-universe-editor>` (`universe-editor.ts`) serves both
  New universe and Edit. Each kind has its own fields:
  - list: tickers, or a CSV with optional dated spans,
  - exchange: a code with suggestions from `GET /api/universes/exchanges`
    (the exchanges our instruments name, with counts), a source and
    "Include delisted names",
  - rule: the window, how often the screen runs, a universe to start
    from, where to look, the screener's filter builder
    (`<app-screen-filters>`, shared with the screener) and an optional
    top N,
  - index: the index id, where its history comes from, and an optional
    history file that is imported before the save.
  "Edit as JSON" shows every setting. An edit opens in JSON when the
  fields cannot hold the stored definition (dated spans, security types),
  so a save never drops a setting. The id cannot change on an edit.
  `universe-form.ts` turns the form into a spec and back.
- **Universe page.** `universe-detail.page.ts`. Facts, a notice when the
  definition changed after the last refresh, members on a date (a paged
  table with a finder), and the membership history from
  `GET /api/universes/{id}/history`: one row per stretch of membership,
  latest change first, "From the start" and "Still a member" for open
  ends, a ticker search on Enter and Show more for the next page.
- **Jobs.** Refresh and Fetch missing data queue jobs and follow them with
  `<app-job-progress>` to their typed results. Refresh reloads the facts,
  members and history. After a refresh that failed, a callout says when,
  why in plain words, and from which good refresh the members are. The
  list marks the universe "Last refresh failed".
- **Delete** asks for the universe id typed (`typedConfirmation`), then
  goes back to the list. When something still uses the universe the delete
  is refused, and the page lists each user of it.
- **Links.** The screener's saved universe panel has Open the universe and
  a link to the list beside Start from. The lab run form links a picked
  universe to its page, and offers Make a universe when none is stored.

## Shared pieces from the usability pass (18.6)

| Piece | Where | Use it for |
|---|---|---|
| `jobLabel()`, `nextTradingRun()` | `core/schedule/job-labels.ts` | Naming a scheduled job, finding the run that trades |
| `TradingDayService.runsPassed`, `loaded`, `hasTradingRun` | `core/schedule/` | Reloading after a trading run, telling "nothing scheduled" from "not read yet" |
| `<app-kill-sheet>`, `StopTradingService`, `killTicket()` | `shared/ui/`, `core/halts/` | Stop trading from anywhere |
| `haltScopeText()` | `core/halts/halt-view.ts` | "Every portfolio", "Your portfolios", a portfolio's name, never an id |
| `<app-account-menu>` | `shell/` | Profile, Settings, Broker connections, Get set up, Help, Sign out |
| `<app-page-tabs>` | `shared/ui/page-tabs.ts` | The one tab style (M4): links when each view has its address, a tablist when sections share a page; underline, 44px on phones, a fading edge when the tabs scroll |
| `<app-follow-control>` | `shared/follow/follow-control.ts` | How you follow a strategy: the switch, the four modes, why the gated ones are closed, the same on Today and the strategy page |
| `dayChangeLine()`, `sessionLabel()` | `core/format/day-change.ts` | The day's change, the same on Today, Dashboard and Insights |
| `RUN_WORDS`, `runWords()` | `shared/status-words.ts` | Done, Partly done, Failed for a trading run |
| `FeatureFlagsService` | `core/features/` | Hide a page whose feature is off (the assistant) |
| `<app-segmented>` | `shared/ui/segmented.ts` | One choice out of a few: a radio group with arrow keys, 44px on phones |
| `<app-as-of>` | `shared/ui/states.ts` | The date a figure is as of. Orange with the reason once it is older than the last session (`isStaleDay()`, the server's `stale_as_of` rule) or the server says stale. The stale mark for dates |
| `<app-partial-note>` | `shared/ui/states.ts` | "2 of 5 did not load: AAA.US, BBB.US." with Try again: a short result is never silent |
| `<app-halt-note>`, `HaltStateService.holding()`, `haltBlockedText()` | `shared/ui/halt-note.ts`, `core/halts/` | The halt at the top of a page that can act on the portfolio, and the same words beside an action it turns off |
| `firstRunText()` | `core/schedule/first-run.ts` | When a portfolio with no P&L gets its first figures |
| `<app-no-book>`, `bookState()` | `shared/ui/no-book.ts` | A money page for someone with no portfolio. `importCsv` adds Import a CSV, as the books pages do |
| `<app-first-trade>` | `shared/ui/first-trade.ts` | A page that fills in with the first trade: follow a strategy, place an order or import a CSV |
| `<app-orders-tabs>` | `pages/orders/orders-tabs.ts` | Three tabs that fit a phone: Orders, New order and Fills. Rebalance is a header button, See trading runs a link above the list, status filters are pills, and Trade costs and Journal are tabs of the Trade workspace |
| `<app-segmented>` | `shared/ui/segmented.ts` | One choice out of a few. `emphasis="strong"` fills the picked option solid, for Buy or Sell and the order type on the manual ticket |
| `<app-copy-button>`, `copyText()`, `downloadText()` | `shared/ui/copy-button.ts` | Copy with a visible message when the clipboard is blocked |
| `JobResult`, `<app-job-progress [result]>` | `shared/ui/job-progress.ts` | A job's result read with an inline error and Try again |
| `<app-tick-mode>` | `pages/orders/tick-mode.ts` | "Dry run" or the PAPER or LIVE stamp for a trading run |
| `<app-cost-field>` | `pages/lab/cost-field.ts` | Backtest costs in the Lab and Studio |
| `strategyDisplayName()`, `strategyKindName()` | `shared/strategy-names.ts` | Names, not ids |
| `goLiveTicket()`, `demoteOptions()`, `checkFix()` | `shared/governance.ts`, `shared/golive-checks.ts` | Approve, Back on trial, Retire, and the fix for a failing check |
| `<app-stage-bar compact>` | `pages/strategies/stage-bar.ts` | The lifecycle steps, framed on the strategy page, bare in Studio |
| Trading words | `core/help/glossary.ts` (`PRODUCT_KEYS`, `TRADING_KEYS`, `GLOSSARY_GROUPS`) | Help tips for the product words and ladders (On trial, Test book, Portfolio stage, ...), the modes, Kill switch, Dry run, Trading run, ... |

## Permissions

The console hides or disables what the signed-in user may not do, so nobody
fills in a form that ends in a 403. The server still decides.

- `scripts/gen-permissions.mjs` writes `core/auth/route-permissions.gen.ts`
  from each route's `x-permission` in `openapi.json` (run by
  `npm run api:generate`, checked by `npm run api:check`).
- `core/auth/permissions.ts` mirrors the server policy (roles, token scopes,
  browser-session-only). Step-up is not checked: the interceptor asks for a
  code when the API wants one.
- `SessionService.can('strategy.go_live')` and `whyNot(...)`. Put
  `<app-permission-note permission="...">` after a disabled action: it
  prints "Admins only." and renders nothing when allowed. When the action is
  hidden instead, name it: `[action]="exportAction"` prints "Full history as
  a file: Admins only.".
- A viewer gets "Request trader access" in the note when a trader may do the
  action (`core/auth/trader-access.service.ts`). Once asked, the note links to
  Trader access in the profile (`/profile#access`), which shows the state:
  Sent, Granted, or Declined with the admin's reason. People lists who waits
  on top, with Make trader and Decline. See [people.md](people.md).
- `tests/unit/test_console_permission_notes.py` fails when a component gates
  by role and has no note, unless it is on the list there with a reason.
  `route-permissions.gen.ts` supplies the permission names, and
  `permissions.spec.ts` fails if a route's permission has no rule.
- The account menu behind the avatar shows the user's name and role.

## Open sign-up

Anyone can create an account (docs/design/open-signup.md). The public pages
sit outside the app frame on one ticket, `app-public-sheet`:

| Page | Address | What it does |
| --- | --- | --- |
| Create account | `/signup` | One form: email, name, password, one box for the terms and the risk. Closed mode shows "Ask an admin". |
| Check your email | `/signup/sent` | Says where the link went, with Send it again after 60 s. |
| Confirm your email | `/signup/verify#t=...` | Reads the token from the fragment, removes it from the address, spends it on a button press. Then the sign-in page says the email is confirmed. |
| Waiting for approval | `/signup/waiting` | Approval mode, after the email is confirmed. |
| Forgot, reset password | `/password/forgot`, `/password/reset#t=...` | Reset by email link. No email on the server: ask an admin. |
| Terms, Privacy, Risk | `/legal/:kind` | The notices, also opened in a sheet from the forms. |
| Contact | `/legal/contact` | The contact address from System settings, or a line that says none is set. Linked from the landing page and every notice. |

- All words come from one copy deck, `pages/signup/signup-copy.ts`.
- Sign-in has a consent step (`/login?step=consent`): `consentGuard` sends a
  signed-in person there while a notice is due, and the session interceptor
  does the same on a 403 `consent_required`. Orders, Approvals and Stop
  trading open without it, because closing and stopping never wait.
- Profile, Your data: limits, Download my data and Delete my account.
- People, New sign-ups (`/admin/users?view=signups`): waiting accounts on
  top, Approve, Disable, Delete. The nav shows the waiting count.
- System settings, Sign-up and quotas: the mode, the new role, limits.
- A viewer opens paper portfolios and follows on paper (`paper.manage`).
  Live trading needs the Trader role.
- Names and addresses in any script (REQ-QUAL-I18N-8): the form checks an
  address with `core/auth/email.ts` (`anyEmail`, which takes
  `zoë@example.com` and `χρήστης@παράδειγμα.ελ`, where Angular's own check
  takes ASCII only), and the server keeps names and addresses in Unicode NFC.
  A name with hidden characters (a direction override, a zero-width space) is
  refused. Mail to a domain outside ASCII goes to its ASCII form, and a
  mailbox name outside ASCII goes out as UTF-8 mail.

## State inventory

Every page and section is to list its states, each with a test
(REQ-UX-STATE-1). The shared states are `shared/ui/states.ts` (loading,
slow, failed with retry, empty, stale with its as-of time, partial).
[states.md](states.md) lists every page with the test for each state. A new
page adds its row there, or `tests/unit/test_state_inventory.py` fails. The
pages below have a longer row. A state that cannot happen on a page says so.

| Page | First use | Empty | Loading, slow | Partial, stale | Error | No access | Offline | Success |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Help (`/help/glossary`) | Same as success: the page is built in, no data to load | "No term matches" (`glossary.page.spec.ts`) | None: no request | None | None | Open to every signed-in role (`help.routes.ts`) | Works: no request | Tasks, five steps, glossary (`glossary.page.spec.ts`) |
| Help task (`/help/tasks/<id>`) | Same as success | An unknown task says so and lists the others (`help-task.page.spec.ts`) | None: no request | None | None | Open to every signed-in role | Works: no request | Steps, action, words (`help-task.page.spec.ts`) |
| Create account (`/signup`) | The form (`signup.page.spec.ts`) | None | The form shows while the config loads | Closed while open keeps the typed values (`signup.page.spec.ts`) | Field and form errors, rate limit (`signup.page.spec.ts`) | Closed sign-up replaces the form (`signup.page.spec.ts`) | The send fails with a plain error and keeps the values (`signup.page.spec.ts`) | Goes to Check your email or Waiting (`signup.page.spec.ts`) |

## Tickers and tables

- A ticker column shows the instrument's name under the ticker and a Watch
  button beside it (`shared/ticker/`). Names are asked for together, once
  per page, and nothing shows until one is known. In a short list outside a
  table, put `<app-ticker-name inline [ticker]="..." />` after the ticker.
- Give every `<app-data-table>` a `urlKey`. Its sort, page, search and
  filters then live in the address (`?orders-sort=price.desc`), so Back and
  a copied link open the same view.
- A delete that touches no money offers Undo (`core/notify/undo.ts`) through
  a restore route on the server.
- `/plans/new` is the short way to a regular investing plan: four screens,
  the step in the address, at most 12 taps on a phone.

## Portfolio picker

`core/portfolio/portfolio-context.service.ts` holds which portfolio the
money pages show. It reads `GET /api/portfolios` (a 404 keeps the
picker hidden and nothing changes), remembers the pick per browser, and
never sends an id that is no longer listed. The pick is stored per user
(`stonks.portfolio.<user_id>`). A failed read retries on its own (2 s, 4
s, ... up to a minute), and `load(true)` always starts a new read, so a
network blip never hides the LIVE stamp for the session. `PortfolioService`,
`OrdersService` and `TcaService` add `portfolio_id` from it. Pages put
`portfolioCtx.selectedId()` in their resource params so a new pick reloads
them, and `npm run lint` fails on a portfolio read that does not
(`scripts/check-portfolio-scope.mjs`). A table that keeps its rows while the
next page loads passes the pick to `keepLatest(res, ctx.selectedId)`, so rows
of one portfolio never stay under another one's name. `<app-portfolio-picker>` starts the session rail: the portfolio's
PAPER or LIVE stamp and its name, with a native select over it when there
are two or more portfolios (one option per portfolio).

A money page puts `bookState(ctx) === 'ready' ? {...} : undefined` in its
resource params and renders `<app-no-book>` (`shared/ui/no-book.ts`) when
the state is `none`: one action, "Open a paper portfolio", to
`/welcome?step=portfolio`. It never reads a portfolio without one, and
never says "ask your admin".

## Copy rule

No CLI commands, config keys, environment variables, raw ids or system
words in trader copy, "live" only for real money, sentence case, no em dash
and no "order(s)". `npm run lint` runs `scripts/check-copy.mjs`, which
fails on `stonks <command>`, `STONKS_*`, `[section]` config keys and
"command line" anywhere, and on the system words tick, ingest, shadow,
promote, register, `class_path`, `python -m`, model book, kill switch,
incubating, go live and "paper trading strategies" in prose
(template text, shown attributes, string literals with a space, and
capitalised labels). Routes, API paths, snake ids, styles and bindings are
skipped. The glossary is allowlisted, since it explains the system names on
purpose, and so are the nav and command search keywords, where people may
still type "kill switch".

The pages of a first session (landing, sign-up, welcome, Today, the demo,
the strategy list and page with its Follow panel, and alerts, listed in
`FIRST_SESSION`) also fail on a word a newcomer must not meet bare
(REQ-UX-COPY-12): shadow, tick, survival suite, deflated Sharpe, PBO,
notify, auto, approve mode and stage gate. Say the glossary word instead
(robustness tests, Alerts only, Automatic, stage checks), or put
`<app-help-tip term="...">` for that word in the same file.
`node scripts/check-copy.mjs src/app/pages/lab`
checks one folder. The rule's own specs are `scripts/check-copy.test.mjs`.
The words are in `scripts/copy-words.json`, shared with
`tools/copy_check.py`, which reads the CLI help, alerts, Telegram, the
assistant, the MCP tools and the guides for traders.

`scripts/check-tokens.mjs` runs in the same lint. It fails on a raw colour,
a pixel font size, a shadow or a layer number outside
`src/styles/_tokens.scss`, and on text under 11 px.

Names, not ids: `strategyDisplayName()` (`shared/strategy-names.ts`)
turns `stocks_on_the_move_3fa9c21b` into "Stocks on the move 3fa9" (a
starter's title, then a draft's own name, wins), with the id under
"Technical details". Views that carry a strategy id also carry
`strategy_name`, the starter's title (`winner_strategy_name` on a trading
run, `sleeve_name` on a journal trade). Pages pass it as the `name` hint,
or call `rowStrategyName(row)`, so orders, the journal, trading runs,
tickets, the leaderboard and Trial results never show `starter_trend` or
`bah_aaa` where a name belongs.
`<app-status-pill>` writes strategy statuses as On trial, Approved and
Retired and outcomes as Passed and Failed on its own. One `MODES` list
(`shared/governance-labels.ts`) names Alerts only, Paper, Approve each trade and
Automatic, and `toTraderWords()` rewrites the server's gate details.

### Words across surfaces

The console uses trader words. The API, CLI and MCP keep the system's
names. This is the mapping, so a trader, an operator and an agent can talk
about the same thing.

| Console word | API | CLI | MCP |
|---|---|---|---|
| Trading run | `/api/ticks` | `stonks tick` | `run_tick`, `list_ticks`, `get_tick` |
| On trial, test book (page Trial results at `/paper`, `/shadow` redirects) | status `shadow`, `/api/shadow/...` | `registry shadow` | `shadow_strategy`, `list_shadow_pnl` |
| Approve, Approved | status `active`, `.../promote` | `registry promote` | `promote_strategy` |
| Back on trial | `.../shadow` | `registry shadow` | `shadow_strategy` |
| Retire, Retired (a strategy) | status `retired`, `.../retire` | `registry retire` | `retire_strategy` |
| Strategies | `/api/strategies` | `stonks registry` | `*_strategy`, `list_strategies` |
| Follow a strategy | `POST /api/subscriptions` | none | `subscribe` |
| Trade costs | `/api/tca` | `stonks tca` | `get_tca_summary`, `get_execution_quality`, `list_trade_journal`, `get_order_tca` |
| Journal | `/api/journal` | `stonks journal` | `list_round_trips`, `get_round_trip`, `get_pnl_calendar`, `get_journal_breakdown`, `list_playbooks` |
| Stop trading (the kill switch), "Stop new buys only" | `POST /api/halts/kill`, `buys_only` | `halts kill --buys-only` | `engage_kill_switch` (`buys_only`) |
| Update data, Data updates | `/api/ingest/*`, `ingest_runs` | `stonks ingest` | `run_ingest` |
| Full robustness tests (Go-live suite) | preset `promotion` | `--preset promotion` | `run_lab` (`preset`) |
| Alerts only, Paper, Approve each trade, Automatic (follow modes) | `notify`, `paper`, `approve`, `auto` | none | `subscribe` (`mode`) |
| Approvals, order tickets | `/api/tickets` | `stonks tickets` | `list_tickets`, `get_ticket` |
| Model versions, candidate, Swap in, Retrain | `/api/strategies/{id}/versions`, `/api/model-versions` | `registry versions`, `swap`, `reject`, `retrain` | `list_model_versions`, `swap_model_version`, `retrain_models` |
| Signal check | `/api/lab/signal-ic` | `stonks lab ic` | `run_signal_ic` |
| Lab history | `/api/lab/ledger` | none | `list_ledger_runs`, `get_ledger_run` |
| Notifications (feed) | `/api/notifications` | `python -m stonks.notify` | `list_notifications` |
| Alerts (Health page) | `/api/alerts` | none | `list_alerts` |
| Get set up (first-run guide) | `/api/onboarding` | none | none |
| What's new | `/api/whats-new` | none | none |
| Watchlists | `/api/watchlists` | none | `list_watchlists`, `get_watchlist`, `create_watchlist`, `update_watchlist` |
| Charts | `/api/charts/{ticker}` | none | `get_chart` |
| Compare tickers, rolling Sharpe and drawdown | `/api/charts/compare` | none | `compare_tickers` |
| Leaderboard, tear sheet | `/api/strategies/leaderboard`, `.../tearsheet` | none | `get_leaderboard`, `get_tear_sheet` |
| Your risk limits | `/api/risk/limits` | none | `get_my_risk_limits` |
| Real-money settings (allocation, account profile, safeguards, account rules) | `/api/portfolios/{id}/live/*` | none | none |
| Going live checklist | the reads above, `/api/portfolios/{id}/live/path`, `/api/brokers/gateways`, `/api/connections`, `/api/subscriptions` | none | none |
| Broker gateways (Health) | `/api/brokers/gateways` | none | none |
| Intraday engine | `/api/stream/status` | none | `get_stream_status` |
| Download CSV | `/api/exports/*` | none | none |
| Tax files: gains, dividends, open lots | `/api/tax/exports/*` | `stonks tax gains`, `dividends`, `lots` | none |
| Download PDF (tear sheet) | browser print, no route | `stonks report --backtest` (HTML) | none |
| New order, orders by hand | `/api/orders/manual`, `origin=manual` | `stonks orders` | `place_order`, `change_order`, `cancel_order` |
| Suggested orders (to approve in Approvals) | `/api/orders/drafts` | none | `draft_order`, `list_order_drafts` |
| Price alerts | `/api/price-alerts` | `stonks price-alerts` | `list_price_alerts`, `create_price_alert`, `update_price_alert`, `delete_price_alert`, `list_price_alert_events` |
| Telegram link | `/api/telegram/link` | `stonks telegram` | none |
| Calendar, News | `/api/calendars`, `/api/calendars/news` | `stonks calendars` | `get_calendar`, `get_news`, `get_earnings_warnings`, `list_event_alert_kinds` |
| Screener, Your screens, Save as a universe | `/api/screener/*` | `stonks screener` | `run_screen`, `list_screens`, `create_screen`, `save_screen_as_universe`, ... |
| Options (chain, payoff, strategies, backtest) | `/api/options/*` | `stonks options` | `get_option_chain`, `get_option_payoff`, `list_option_strategies`, `run_options_backtest`, ... |
| Universes (create, edit, history, refresh, fetch data) | `/api/universes/*` | `stonks universe` | `list_universes`, `update_universe`, `get_universe_history`, `list_universe_exchanges`, ... |

"Buys only" was called `flatten` before 1.0. It never closed a position,
so the old name was misleading. The API, the CLI (`--flatten`) and MCP
still accept `flatten` as a deprecated alias. No kill switch closes
positions: exits go through the strategies that hold them.

Notifications and alerts are two feeds on purpose: notifications are
yours (signals, fills, halts on your books, pushed to your devices), and
alerts are system events for the Health page (failed runs, stale data),
which admins also see without a single recipient.

## Install and notifications (PWA)

- `public/manifest.webmanifest` and `public/icons/` make the console
  installable (desktop and phone home screen).
- Angular's service worker (`ngsw-config.json`, production builds only)
  caches the app shell (HTML, JS, CSS, fonts and icons) and, of the API, only
  the chat list and the chats read (data group `assistant-chats`), for a day,
  so chats can be read offline. What hangs below a chat, like the status of a
  suggested order, is never kept. A kept chat answers only when the network
  fails, never because Stonks is slow, and a read that corrects an open chat
  (`fresh` in `api/assistant-chat.service.ts`) always asks the server. The kept chats are
  emptied when a person signs out, when a session ends and when a chat is
  deleted forever (`core/pwa/private-caches.service.ts`). `/api/**` is excluded
  from navigation handling.
- Offline, the shell shows `app-offline-page` and keeps the routed page out
  of sight (`KeptPage` in `shared/ui/kept-page.ts`), so nothing stale is shown
  and nothing typed is lost. When the connection returns, a page someone
  typed, picked or pressed something on comes back as it was, with a line
  that its figures may be old and Reload. Any other page is freshly loaded.
  An open `Sheet` steps aside meanwhile, so Stop trading and the menu work.
- New versions: `AppUpdateService` asks the service worker for one on start,
  on window focus and every 5 minutes. When it is ready a toast says so and
  the console reloads 10 seconds later (or at once from the toast), but
  never while something is in use (`UnsavedWorkService.inUse()`): a page that
  holds unsaved input (`holdUnsavedWork()`), a dirty form, an open dialog or a
  field with the focus. Then it retries every 30 seconds and when the tab is
  hidden. A
  broken app cache (`SwUpdate.unrecoverable`) reloads the same way. The
  server sends `index.html`, `ngsw.json` and `ngsw-worker.js` with
  `Cache-Control: no-cache`, so no load reuses an old `index.html`.
- Notifications are opt-in from **Notifications, Alert settings, Push on this device** (and the setup guide); the browser
  prompt appears only after the button is pressed. On iPhone and iPad the
  panel explains Add to Home Screen first (iOS delivers Web Push only to
  installed apps). `NotificationPermissionService` subscribes with `SwPush`
  and the server's VAPID key through `PUSH_SUBSCRIPTION_API`, whose
  `HttpPushSubscriptionApi` calls `GET /api/push/vapid-key` and `POST`/`DELETE
  /api/push/subscriptions` (via `api/notifications.service.ts`). These routes
  act for the signed-in user, so they need the API token; when the server has
  no VAPID key the panel stops after permission ("waiting for the server").
- Push payloads must use Angular's format so a tap opens the deep link:
  `{"notification": {"title": "...", "body": "...", "icon": "icons/icon-192.png",
  "data": {"onActionClick": {"default": {"operation": "navigateLastFocusedOrOpen",
  "url": "/strategies/momentum-v3"}}}}}`.
- A link names its item. A price alert, a screen alert and a signal open
  `/charts/{ticker}?alert=<kind>.<id>`: `pages/charts/alert-callout.ts` shows
  what was sent, the rule that fired and the price then and now
  (`GET /api/alert-triggers/{ref}`), and Place order opens a ticket with no
  side and no quantity. Any other link carries `?notice=<id>`, and
  `shell/opened-notice-strip.ts` keeps the notification's words above the page
  until it is closed.
- A linked item that is missing or someone else's says "No access" in the same
  words: give `app-error-state` the `item` attribute.
- `app-change-history` lists what changed on a portfolio, who, when and why,
  from the audit log. `shared/actor-name.ts` turns an actor into "You", a name
  or "Stonks".
- Every deep link a notification carries must open a console page.
  `tests/unit/test_notify_deep_links.py` reads the links the backend writes
  and checks them against `app.routes.ts`. Old links (`/alerts`,
  `/approvals`, `/subscriptions`, `/signals`) redirect to the page that
  replaced them: Price alerts, Approvals and Today.
- `stonks serve` sends `ngsw-worker.js` and `ngsw.json` with
  `Cache-Control: no-cache` so updates are picked up, and
  `manifest.webmanifest` as `application/manifest+json`.
- The worker registers after the page's `load`, 4 s more and an idle
  moment (`core/pwa/sw-registration.ts`). Its first install fetches every
  chunk; registered earlier it held the landing page's own requests back by
  about 1.5 s.
- `npm run build` writes a Brotli copy (`.br`) next to each text file
  (`scripts/pack-brotli.mjs`). `stonks serve` sends that to a browser that
  takes it, else gzip (packed once per file version, in memory), else the
  plain file, each with its own `ETag` (`api/static.py`). The hashed bundles
  (`main-<hash>.js`, `chunk-<hash>.js`, `styles-<hash>.css`) and the fonts
  are cached for one year as `immutable`. A font's name holds no hash, so **a
  changed font gets a new file name**; `tests/unit/test_console_public_files.py`
  fails when one changes under its old name.
- `public/robots.txt` blocks nothing. Without the file the server would
  answer with the console page, which is no robots.txt.

### Tests

- Each service and component ships a `*.spec.ts` next to it.
- HTTP: `...provideApi(), provideHttpClientTesting()` and `HttpTestingController`.
  SDK calls go out a few microtasks late, so wait with
  `await nextRequest(controller, '/api/path', 'POST')` (from `src/testing/http.ts`)
  instead of `expectOne`. `match()` consumes every hit; flush them all.
- Components with resources: don't `await fixture.whenStable()` while requests
  are pending (it waits for them); flush, then `await tick()` and
  `fixture.detectChanges()` (see `dashboard.page.spec.ts`).

## Identity

The console is a daily trading tool with a calm pro look: an ink chrome bar
across the top, flat surfaces, one cobalt accent, Archivo for the interface
(Expanded for headlines) and Martian Mono for every figure. No cards: a section is a title on a 2px
ink rule, with 1px hairlines between its rows.

```mermaid
flowchart TB
  C[Chrome bar: brand, workspace, tabs, search, bell, theme, avatar] --> R[Session rail: portfolio and stamp, session, day spine, next run, Stop trading]
  R --> H{Trading halted?}
  H -->|yes| B[Rail turns red, halt band with Resume]
  H -->|no| P[Page: title, standfirst, sections on ink rules]
```

**What stays from before (the anchors).**

1. **PAPER or LIVE stamp** wherever money mode matters (`<app-mode-stamp>`):
   a dashed PAPER, a solid brass LIVE, a muted READ ONLY. `size="sm"` in rows.
2. **Brass means real money**, nothing else: the LIVE stamp, live equity
   figures (`<app-stat-tile live>`, `.brass`), the live confirm button
   (`.btn-live`) and the ring on Stop trading for a live book. Warnings are
   orange (`--warn`), never brass. Use `PortfolioContextService.live()`.
3. **Mono tabular figures** for every price, quantity, percent, time and
   countdown (`.num`).
4. **B and S side tags** (`<app-side-tag>`): a green B, a red S.
5. **The session state is always in the rail.** While trading is halted the
   rail turns red, a halt band says why with Resume, and the session chip
   reads Halted beside the market's own state (Market open).

### The shell

- **Chrome bar** (56px, ink in both themes, sticky): the brand, the
  workspace switcher, the workspace's page tabs (the current one with a 3px
  accent underline that slides), "Search or jump to" (Ctrl K, an icon below
  1440px), the bell, the theme button and the avatar.
- **Workspaces** (`workspace` on each `NavItem` in `shell/nav-items.ts`):
  Trade (your day, orders and positions), Research (find, build and test
  strategies), Portfolio (your money, risk and the road to live), System
  (admins) and Account (the avatar menu). The active workspace is the one
  that holds the page on screen. The switcher (`app-workspace-menu`) opens a
  2x2 sheet with every workspace and links to its pages. `NavState`
  (`shell/nav.ts`) holds the visible pages, the active item and the badges.
- **Session rail** (`<app-session-strip>`, 48px): the portfolio switcher
  with its stamp, the session chip (Market closed, Pre-market, Market open,
  After hours, Halted), the day spine over the local 24 hours (desktop only,
  `<app-day-spine>`: pre and post market hatched, regular hours green, Now,
  the next run as a diamond), the next trading run with its countdown, and
  Stop trading. It reads `GET /api/schedule` through `TradingDayService`.
  The rail is one row that always holds Stop trading in full. When there is
  less room, the scheduler chip says its short words (below 1440px), the
  phase drops its next event and Stop its second word (below 1100px), then
  the chips cut with an ellipsis and last the portfolio's name. What is cut
  stays whole in the title. The spine shows only labels that fit: the next
  run first, then the open, then the close (`placeLabels`).
- **Account menu** (`app-account-menu`, the avatar): Profile, Settings,
  Broker connections, What's new, Get set up, Help, the theme (System, Light,
  Dark), Hide money amounts and Sign out.
- **What's new** (`/whats-new`): what changed, in plain words, by day and
  newest first. The notes are files in `src/stonks/whats_new/notes/` that ship
  with the build, read through `GET /api/whats-new` in both languages. A dot on
  the avatar, on the phone's More and beside the menu item shows while there
  are unseen notes (`WhatsNewDot`). Opening the page sends the notes it showed
  to `POST /api/whats-new/seen`, which keeps them on the account, so the dot
  clears on every device. A note links only to a page this person may open.
  How to write one: CONTRIBUTING.md, Tell people what changed.
- **Phones** (under 768px): the chrome bar keeps the brand mark, the
  workspace button, search, the bell, the theme and the avatar. Only the bar
  stays pinned: the rail scrolls away with the page, and while trading is
  halted the bar keeps a red edge. The rail wraps: the portfolio and a red
  Stop, then the session and run chips. Halted, the session chip still says
  the market's state beside the red Halted. A
  bottom nav (`app-bottom-nav`: Today, Strategies, Orders, Charts, More)
  replaces the tabs, and More opens a full-height sheet with every page, the
  account pages, the theme and Sign out.

**Stop trading** (UX-01) is one tap from any page once the person has
something that trades. It opens `<app-kill-sheet>`, its own ticket: scope
preset to the portfolio on screen, All new orders or Stop new buys only, a
reason and the stamp. The palette's "Stop trading" and the Halts page open
the same sheet (`StopTradingService`). Viewers never see it.

**When something is down**, the shell says so and the page stays
(REQ-UX-RESIL-3, REQ-UX-RESIL-8, REQ-QUAL-RES-12):

| What | Where | How |
|---|---|---|
| No network | The offline page over the kept page, or the assistant with its own line | `ConnectivityService.online` |
| Stonks does not answer, or is too busy | One line under the chrome, "No answer since 14:02, so every figure on this page is from before then" | After 3 s without an API answer the console asks `GET /api/health`. Two bad answers set `ConnectivityService.api`, at most 10 s after the loss. When Stonks is back the page is built anew. A page someone worked on stays, with Reload |
| The scheduler, the assistant model, the broker, the market data vendor or the data store | One line each, with "Down since 14:02" | `GET /api/status/outages` each minute (`core/status/outages.service.ts`). The broker line shows only to people with a broker portfolio |
| A page or section breaks | Its own place, with Try again | `@boundary` in `shell.html`, `*appSection` on the page |
| An error nothing caught | One toast with Reload, and the browser's console | `core/errors/console-error-handler.ts` |

**Every action answers at once** (REQ-UX-PERF-4). Anything that can be
tapped has a pressed state (`styles/_controls.scss`). The tapped button gets
`data-working`, a moving bar, while its request runs, and opening a page
shows a thin bar at the top. After 1 s a line names the action ("Working on
it: Save changes"). Pages write no code for it
(`core/feedback/action-feedback.service.ts`). Background calls pass
`SILENT_HEADERS` and never count.

**Every real-money moment is a ticket** (`.ticket`, `.ticket-lines`, with a
stamp): approving a strategy, turning auto on, a trading run, Stop trading
and Resume, disconnecting a broker.

### Page pattern

Some pages put it together like this. Insights has a summary strip, the money as a split bar plus a table, returns and risk as mono fact rows in a 380px side column, look-through as a table and the behaviour report as a summary strip, a What stands out callout and rows. Charts open on the last close as a headline figure, then one toolbar row (ticker search, range, what to draw) and the chart at full width with no box. Watchlists are an underline tab row, each list a table of last close, day change and a 60-day sparkline (`shared/chart/sparkline.ts`, shared with Today and Strategies) with the new-list form in a side column. Universes have a summary strip and kind pills over the table, and a detail page with a facts strip and membership history first. Data opens on a summary of the last update and a warning band when updates had failed tickers, with Update data, Refresh and Universes in the header.


- **Header** (`app-page-header`): the H1 (34px, 26 on phones), actions on
  the right (one primary, then secondary, then ghost), and one standfirst
  sentence under it (`description`, 15px), built from data when it can be.
  No eyebrow, no breadcrumbs. A sub-page passes `backPath` and `backLabel`
  for a small back link above the H1.
- **Summary strip** (`.summary-strip` holding `app-stat-tile` cells): 3 to 4
  cells under a 2px ink rule, 1px rules between, no boxes. A 2x2 grid on
  phones.
- **Sections** (`.page-section` or `.panel`): `.section-head` (or
  `.panel-head`) with an h2 (17px), an optional `.count` and a
  `.text-link` action, on a 2px ink rule. Rows below carry 1px rules.
  Stack them in `.section-stack` (40px apart). Two-column bodies: `.cols`
  (content plus 380px) or `.cols-facts` (content plus 320px), one column
  below 1100px.
- **The only three boxes:** the sheet (`.sheet-box`, dialogs, menus, the
  ticket), the callout (`.callout`, a plain-English note on `--sunk`) and the
  band (`.band`, a one-time prompt in accent soft). `.callout` with
  `data-tone="warn"` or `"loss"` (or `.band-warn`, `.band-error`) is the
  warning or error band with a 3px edge. Never nest boxes.
- **Tables** (`app-data-table`): a 36px header in 12px muted text, 52px
  rows, hover in `--sunk`, figures right-aligned in mono. On phones each row
  is a list item of at most three lines: `mobile: 'title'` for the name,
  `'figure'` for the key figure on the right (a second one muted under it),
  `'inline'` for meta under the name, `'hide'` to drop. Every other column
  joins one muted meta line, its label inline before the value.
  `.table` styles a plain table the same way, `.row-list` a list of rows and
  `dl.fact-list` label and value pairs.
- **Controls:** `.btn` (secondary), `.btn-primary`, `.btn-ghost`
  (`.btn-tertiary` is the older name), `.btn-link`, `.btn-danger` (outlined,
  filled inside a dialog or with `.btn-danger-fill`), `.btn-live` (brass,
  real money only), `.btn-compact` (32px in rows), `.btn-icon`. Fields:
  `.field` (label above, `.hint`, `.error`), `.input`, `.check`,
  `fieldset.group` (a 2px ink rule and a 15px title), `.form-grid`
  (`.form-grid-2` from 1024px). `app-segmented` (a sunk track, the picked
  option raised in accent; `emphasis="strong"` fills it with ink),
  `.switch-control`, `.filter-pills` with `.filter-pill` (`aria-pressed`
  picks it), `.count-badge`, `.ticker-tag`, `kbd`.
- **Status** (`app-status-pill`): a 22px pill with a glyph. Approved and
  passed in green with a check, on trial in accent with a clock, retired
  muted with a dash, warnings orange, failures red with a cross, work in
  progress with a turning ring, a halt solid red.
- **States** (`states.ts`): empty is left-aligned: board rows of faint
  dashes led by the rising line, a title in Archivo Expanded 800, one
  sentence and one action. Loading is skeleton rows in the
  final shape. An error is the error band with the plain sentence and Try
  again.
- **Tickers:** `.ticker` (Martian Mono, semibold, one line) on every ticker.
  The data table sets it on `ticker` columns itself (`ticker: true` for
  another key); a cell template puts it on its own ticker element. Words
  stay in Archivo: headers over figure columns use `.end`, not `.num`.
- **Figures:** `.num` everywhere, `.stat-figure` (22px), `.headline-figure`
  (52px, 40 on phones), `.figure` (older, mono, no size). The headline
  figure itself is `<app-flap-figure [value] [minor] [label]>`: split-flap
  board cells sized from the font size, `ink` for dark cells on the chrome.
  Only for headline figures, never in tables or lists.
- **Charts:** the equity area is a 2px accent line over a 16% to 0 fill with
  dotted gridlines and mono axes. Live portfolios draw in brass.

**System and account pages.** These follow the pattern with a few shapes of
their own:

- **Settings and Profile:** a sticky 220px list of sections on the left from
  1024px, an underline tab row (Settings) or a row of jump links (Profile)
  on smaller screens. Settings shows one section at a time
  (`/settings?tab=risk`). Profile keeps every section on the page and marks
  the one in view. Security and new tokens are rows: what it is on the
  left, the control on the right. A one-time secret sits in a callout.
  System settings fold into groups on a 2px ink rule, fields in two
  columns from 1024px, and the save bar is a sheet pinned to the foot.
- **Users:** a table with a squircle avatar, role chips (admin in ink,
  trader in accent, viewer quiet) and a "⋯" button per row that opens the
  role select and the row actions (reset password, reset authenticator,
  disable). Escape closes it. On phones each person is a list item.
- **Broker connections:** your connections are link rows with a chevron,
  the brokers are rows with a letter mark, what they give and Connect on the
  right. API keys are typed in a side sheet from the right edge (full screen
  on phones). The detail page shows its state as a summary strip.
- **Halts:** each active halt is a row on a red edge with its way out
  (Resume trading through the existing typed confirm, or Clear). Past
  halts stay a table.
- **Schedule:** a summary strip (scheduler, jobs, next run, failed of the
  last runs) above the jobs, recent runs and backups.
- **Health:** the verdict band, a summary strip, then the system checks as a
  strip of cells with state chips, then one section per area.
- **Help:** search on top, the five sentences as a numbered strip, then a
  two-column glossary (the term left, what it means right), one column on
  phones.
- **Assistant:** the conversations on the left, a chat column of 760px at
  most. Your turns sit right on a sunk bubble, answers are flat on the page,
  tool steps are callouts and a write it wants to run is a sheet. A drafted
  order says it is approved on Approvals with a fresh code.

**Motion.** Short and purposeful: hover and press 150ms, menus 160ms (scale
and fade), a page enters in 320ms (fade and a 6px rise), the tab underline
slides (transform only), the headline figure flips its changed digits
(90ms fold, 90ms land, 25ms stagger; a 120ms crossfade under reduced
motion), countdowns tick.
Everything stops under `prefers-reduced-motion`.

**Empty states.** `<app-empty-state>` draws board rows waiting for the
first print (each cell a faint dash in the hair colour), led by the Ticket's
rising line, never an icon. `compact` keeps
one row. `tone="good"` is for all-clear news ("Trading is not halted", "No
failed trading runs") and turns the line green.

**Tab rows.** The workspace tabs and `<app-page-tabs>` fade an edge only
while tabs hide past it. The workspace row also shows a small arrow on that
edge to scroll it, and centres the current tab. On an account page
(Profile, Settings, Notifications, Get set up, Help) the row shows those
pages and the switcher reads Account.

### Tokens

Tokens live in `styles/_tokens.scss`, always used via `var(--…)`. Light
and dark each define every colour. The older `--color-*` names are gone.
A few `--radius-*` and type aliases remain, and new code uses the new names.

| Group | Tokens |
|---|---|
| Surfaces | `--bg` (page), `--sunk` (wells, hover rows, segmented track, callouts), `--raise` (inputs, sheets, menus), `--rule` (hairlines), `--rule-strong` (2px section rules), `--rule-control` (3:1 field edges) |
| Ink | `--ink`, `--ink-2`, `--muted` |
| Accent | `--accent` (you or Stonks acting: primary buttons, current tab, picked option, the portfolio curve), `--accent-soft`, `--accent-line`, `--on-accent` |
| Meaning | `--up`, `--down`, `--warn` (orange), each with `-soft`. `--on-down`. `--brass` (text) and `--brass-fill` with `--on-brass`, `--brass-soft`: real money only. `--halt`, `--halt-band`, `--halt-rule`, `--on-halt`, `--on-halt-muted` |
| Chrome | `--chrome`, `--chrome-2`, `--chrome-rule`, `--chrome-ink`, `--chrome-muted`, `--chrome-accent`, `--chrome-stop`, `--chrome-stop-line` |
| Type | `--font-sans` (Archivo), `--font-display` (Archivo Expanded, with `--stretch-display`), `--font-figure` (Archivo Condensed), `--font-mono` (Martian Mono, `--mono-scale` 0.92em for inline figures). `--text-2xs` 11 (stamps), `xs` 12, `sm` 12.5, `md` 13.5 (cells), `body` 14, `lead` 15 (standfirst), `section` 17, `stat` 22, `title` 34 (26 on phones), `figure` 52 (40 on phones). `--weight-regular` 400, `medium` 500, `label` 550, `semibold` 600, `bold` 650, `title` 800, `display` 800, `figure` 700. `--tracking-title`, `-section`, `-figure`, `-stamp` |
| Space | `--space-1`…`--space-10` = 4, 8, 12, 16, 20, 24, 32, 40, 48, 64. `--gutter` 32 (24 tablet, 16 phone), `--section-gap` 40 (28 phone), `--column-gap` 56 |
| Radius | `--r-stamp` 3, `--r-tag` 4 (side and ticker tags, checkboxes), `--r-ctl` 6 (buttons, inputs, segmented), `--r-sheet` 10 (sheets, menus, dialogs, bands, callouts, palette), `--r-avatar` 10, `--r-pill` (chips, pills, switch, badges). Sections and tables are square |
| Size | `--control-h` 36, `--control-h-compact` 32, `--input-h` 40 (44 on phones), `--touch-min` 44, `--row-h` 52, `--row-h-2` 60, `--chrome-h` 56, `--rail-h` 48, `--bottom-nav-h` 64, `--content-max` 1440 |
| Elevation | Flat. `--shadow-overlay` on overlays only |
| Layers | `--z-sticky` 20, `--z-menu` 40, `--z-sheet` 60, `--z-palette` 70, `--z-toast` 80, `--z-skip` 90 |
| Motion | `--ease-out`, `--dur-fast` 150ms, `--dur-menu` 160ms, `--dur-page` 320ms, `--dur-count` 700ms, `--dur-flap` 90ms. All 0 under reduced motion (the flap figure keeps a 120ms crossfade) |

Fonts are self-hosted woff2 files in `web/public/fonts/`: four cuts of the
official Archivo and Martian Mono variable fonts (Archivo text, Expanded and
Condensed, Martian Mono), Latin and Latin Extended, built by
`web/scripts/brand-fonts.py`, OFL in `ARCHIVO-OFL.txt` and
`MARTIAN-MONO-OFL.txt`. They are declared in `styles.scss` with
size-adjusted local fallbacks so the swap moves nothing, and they work
offline and under the content policy.

Global styles are partials under `web/src/styles/`: `_base.scss` (type,
figures, global states), `_controls.scss` (buttons, fields, pills),
`_tables.scss`, `_sections.scss` (sections, strips, the three boxes,
tickets) and `_chrome.scss` (the chrome bar, the rail, the bottom nav).
Shared looks go there, so component styles stay small.

## Mobile and responsive rules

The console must work on phones (360–430px) as well as tablets and desktops.

| Breakpoint | Width | Layout |
|---|---|---|
| phone | < 768px | Chrome bar without tabs, the wrapped session rail and a bottom nav with a More sheet; one column; 16px gutter; table rows become list items; dialogs are full-screen sheets |
| tablet | 768–1099px | Chrome bar with tabs and a search icon; no day spine; one-column bodies |
| desktop | ≥ 1100px | The day spine; two-column bodies (`.cols`) and the 12-column `.page-grid`. From 1440px the full search field |

Use the mixins (`@use 'breakpoints' as bp;` then `@include bp.phone { … }`,
`bp.from-tablet`, `bp.below-desktop`, `bp.from-desktop`, `bp.below-wide`,
`bp.below-xwide`, `bp.from-wide`, `bp.coarse`) and write phone styles first.

- **No horizontal page scroll.** Wide content scrolls inside its own box
  (the data table does this on tablets). Use `min-width: 0` on grid and flex
  children that hold tables or charts.
- **Tables:** under 768px each row is a list item. Mark the key column
  `mobile: 'title'`, the key figure `mobile: 'figure'`, meta `mobile: 'inline'`,
  and secondary columns `mobile: 'hide'`. Sorting headers are hidden on phones,
  so set a sensible `initialSort`.
- **Charts** size to their container (plot height is 80% on phones); the legend
  shows values at the crosshair (tap and hold), and vertical swipes scroll the
  page, not the chart. Under the plot, Earlier, Later, Zoom in, Zoom out and Show
  all do what a drag or a pinch does (`shared/chart/chart-view.ts`).
- **Touch:** every control is at least 44×44px on phones and coarse pointers
  (`.btn`, `.input`, `.check` do this already; custom controls use
  `--touch-min`). No hover-only information: anything in a hover state must
  also be visible or reachable by tap and keyboard. `scripts/check-pointer.mjs`
  in the lint lists every drag and hover with its other way, and fails a new
  one that is not listed.
- **Dialogs** (confirm) become full-screen sheets with the actions at the
  bottom. A sheet with one short question (`docked`, such as the reason for a
  reject) is a bottom sheet as tall as its content; the More sheet is a modal `<dialog>`. Content clears the bottom nav
  (`--bottom-nav-h` plus the safe area).
- **Safe areas:** the chrome bar, main padding, bottom nav, sheets and toasts add
  `env(safe-area-inset-*)`; do the same for anything fixed to a screen edge.
- **Tiles and headers wrap:** stat tiles size their figure to the tile width
  (container queries); page header actions wrap under the title.
- **Forms:** one column on phones (`.form-grid`); `.form-grid-2` from tablet up.

Checked by hand in Chromium (Playwright) at 375×812, 390×844, 820×1000 and
1440×900 in both themes, with `scrollWidth === clientWidth` (no sideways
scroll) and every visible button and link at least 44px tall on phones:


The browser tests measure this on every page ([testing](testing.md)).

## Accessibility

### Idle sign-out

A browser session ends after `[auth] session_idle_hours` (12) without
activity. The console polls, so the console counts keys, taps and the
wheel itself, shared across tabs (`core/auth/idle.service.ts`). Two
minutes before the limit a sheet asks "Still there?" with Stay signed in
(focused) and Sign out (WCAG 2.2.1). With no answer it signs out, and the
sign-in page says why. API tokens never idle out.

When a session ends for any reason but an own Sign out, sign-in leads back to
the same page, and a half-filled form is not lost (REQ-ACCT-SESS-13). What
was typed is kept in this tab (`core/forms/form-keeper.service.ts`), the
sign-in page says it was not saved or sent, and it is typed back into the
same fields for the same person. Passwords, codes, keys and files are never
kept. Put `data-no-keep` on anything else that must not be. Ticker chips and
segmented buttons are picked again.

### Times

Every time shows in the person's zone (Profile, Display). Market times
(open, close, the trading run, a ticket's send-by) carry a tooltip with the
same moment at the exchange: "Exchange time: 09:30 New York".

- Semantic landmarks: skip link, `nav aria-label="Main"`, `main`, sections
  labelled by their `h2`. One `h1` per page (from the page header).
- Keyboard: everything reachable by Tab with the blue focus ring.
  Ctrl+K / Cmd+K opens the command palette (ARIA combobox: the input keeps
  focus, arrows move `aria-activedescendant`, Enter runs, Escape closes and
  returns focus); `?` lists every shortcut; `g` then a key jumps between
  pages (`g m` Today, `g o` Orders, `g t` Journal, `g z` Charts,
  `g x` Watchlists, `g f` Screener, `g s` Strategies, `g b` Ranked strategies,
  `g w` On trial, `g g` To review, `g u` Strategy
  Studio, `g l` Lab, `g v` Universes, `g y` Assistant, `g e` Overview, `g k` Stop and resume, `g c` Broker
  connections, `g n` Notifications, `g p` Profile, `g i` Help, and for admins
  `g h` Dashboard, `g j` Schedule, `g a` Data, `g q` Data quality, `g r`
  People, `g ,` Settings), and `n b` new
  backtest, `n t` a dry-run trading run. The menu shows each page's key
  next to its name. Pages and actions a user may not
  use are hidden from the palette, the shortcuts and the cheat sheet. Single-key shortcuts can
  be switched off in the cheat sheet (WCAG 2.1.4); Ctrl+K always works.
  Escape closes dialogs, the workspace menu, the account menu and the More sheet.
- Status is text plus shape (`app-status-pill`), never colour alone; signed
  numbers carry `+`/`-`.
- Loading regions use `role="status"`, errors `role="alert"`. Each toast is
  its own live region (alert for errors, status otherwise). The table
  announces sort changes.
- Colour pairs meet WCAG AA (4.5:1 text, 3:1 focus and UI) in both themes.
  Checked for every text token on `bg`, `raise`, `sunk` and `rule`
  and each `-soft` background: all at least 4.5:1. Brass (`--brass`)
  is at least 4.5:1 on surfaces in both themes, so the LIVE stamp and a
  live headline figure can be text. Text fields use `--rule-control` (at least 3:1); buttons are
  identified by their label, so they keep `--rule-control` too.
- Targets: 44px on phones and coarse pointers, at least 24px elsewhere (WCAG
  2.2, 2.5.8), including the help tip, whose button itself grows to 44px
  there (negative margins keep the line height). The sticky chrome bar and rail never
  hide the focused element (`scroll-padding-top`, 2.4.11): the shell measures
  the pinned header (the halt band included) into `--header-h`, which
  `scroll-padding-top` and every sticky `top` use. Fields use
  16px text so iOS does not zoom.
- Motion is limited to hover and press, menus and sheets opening, the page
  rise, the tab underline, toast rise, the loading shimmer, the
  headline figure's flip, the countdowns and the fills tape, all off under
  `prefers-reduced-motion` (a global rule also stops any stray
  animation or transition).
- Forced colours (a Windows contrast theme) drop every fill, so
  `styles/_forced-colors.scss` marks what is chosen in one place, with the
  theme's Highlight: `aria-current`, `aria-selected`, `aria-pressed` and
  `aria-checked`. Use those attributes and a new control is covered. The focus
  ring stays, and the wordmark takes the theme's text colour.
- `TicketCountService` says "2 orders wait for you." through the live region
  when the number grows, never on the first load and at most once in 30 s.
- Help tips open on click or tap, never on hover alone.

### Lighthouse budget

Lighthouse 12, mobile (Moto G Power, simulated 4G and 4x CPU), signed in as
the seeded trader on the e2e stack (`uv run python -m tests.e2e.stack`),
production build. The stack sits behind an HTTPS, HTTP/2 proxy with gzip
and brotli, as Caddy serves it in production (`deploy/Caddyfile`). The
target is 95 or more for performance, accessibility and best practices on
every main page. Dropping below a line is a bug.

| Page | Performance | Accessibility | Best practices | LCP | CLS | TBT |
|---|---|---|---|---|---|---|
| Today `/` | 98 | 100 | 100 | 2.1 s | 0.064 | 80 ms |
| Strategies | 99 | 100 | 100 | 1.8 s | 0.002 | 70 ms |
| Insights | 98 | 100 | 100 | 2.1 s | 0.047 | 70 ms |
| Orders | 98 | 100 | 100 | 2.1 s | 0.018 | 70 ms |
| Trade costs | 98 | 100 | 100 | 2.1 s | 0.055 | 70 ms |
| Chart `/charts/AAA.US` | 99 | 100 | 100 | 2.0 s | 0.002 | 60 ms |

Measured 2026-09-27. Over plain HTTP/1.1 (six connections, so the chunks
queue) the same pages score 91 to 96, with LCP near 3 s.

Measured again 2026-12-31 (Lighthouse 12.8, phone, median of 3, the same test
stack with its scheduler stopped), before and after the first download was
made smaller:

| | Before | After |
|---|---|---|
| Initial JS and CSS, raw | 886 kB | 732 kB |
| Initial JS and CSS, on the wire | 245 kB (gzip) | 180 kB (Brotli) |
| Landing | 94, LCP 2.6 s | 97, LCP 2.4 s |
| Orders | 91, LCP 2.9 s | 93, LCP 2.6 s |
| Today | 73, LCP 3.1 s | 77, LCP 2.8 s |
| Best practices, landing | 96 | 100 |
| SEO, these three pages | 91 | 100 |

Today is held back by a layout shift (CLS 0.34), not by the download. Work
merged later the same day brought the download to 739 kB raw, 182 kB sent.
The build warns over 740 kB raw and fails over 750 kB (`angular.json`), and
fails when the service worker's install passes 230 kB gzipped
(`scripts/sw-prefetch.mjs`). Raise a limit only for something the frame itself
needs.

CI checks it whenever every journey runs (each push to main, each night and
pull requests that touch shared code). The `perf` job in
`.github/workflows/e2e.yml` runs `tests/e2e/perf_check.py` over the seeded
stack. Every budget it misses is a warning in the job summary. It never
fails the build. The stack in CI is plain HTTP, so its LCP reads higher than
the table above.

| What | How | Budget |
|---|---|---|
| Lighthouse on Today, Portfolio and Strategies | Fast 4G, 4x CPU, median of 3 | LCP 2.5 s, CLS 0.1, TBT 200 ms, best practices and SEO 100 |
| The same pages at 320 px wide | scroll width | no sideways scroll |
| Today, Portfolio, Strategies, Orders, Insights | 5 cold loads, p75 (Today also the median) | LCP 2.5 s, CLS 0.1 |
| Options and the intraday engine | 5 cold loads, p75 | first content 2.5 s |
| Data | 5 cold loads over Fast 4G, p75 | freshness sentence, coverage and last update shown in 2 s |
| Health, Schedule, Halts | 5 cold loads over a 4G link with a 120 ms round trip, p75 | first content 2 s |
| Opening a sheet, switching portfolio, typing in a filter | 4x CPU, 5 times, p75 | next paint 200 ms |

First content is the page's own heading, not the frame around it. Layout
shift, the number of API calls and the loading state do not depend on how
fast the runner is, so `tests/e2e/test_web_vitals.py` fails the build on
them: no main page shifts by 0.1 or more on a throttled phone, Today needs
at most 3 API calls and 200 KB, and the operator pages show a loading state
while the API is slow.

What keeps it there:

- `index.html` paints the rail and the drawing brand mark before any
  script runs, so first paint does not wait for Angular.
- `npm run build` runs `scripts/preload-routes.mjs`: `modulepreload` for
  the chunks `main.js` imports, and a route table (JSON data) that a small
  inline script in `index.html` reads to preload the current URL's lazy
  page chunks, so they download with `main.js` instead of one round trip
  after another. It keeps `ngsw.json`'s index hash right. The script never
  changes between builds, so the Content-Security-Policy allows it by hash
  ([security.md](security.md#content-security-policy)). Critical CSS
  inlining is off: its loader is an inline script the policy would block.
- The command palette, shortcut sheet and step-up prompt are `@defer`red
  until first use. The Stop trading sheet is not: it is part of the first
  download on purpose, so it opens even when the connection drops right after
  the page loads (REQ-UX-RESIL-2). Never defer it to save bytes.
- The words of the API's error codes load after the first screen
  (`core/http/error-codes.ts`). A failure before that, or offline, still says
  what to do, from its status.
- What the frame needs from a page's words sits in its own small file
  (`shared/version-text.ts`, `shared/source-label.ts`, `shared/humanize.ts`),
  and the menu asks which features are on through `api/features.service.ts`.
  One import of a page file from the frame pulls that whole page file, and all
  it imports, into the first download.
- Archivo text (30 kB) and Martian Mono (16 kB) are preloaded as Latin
  files; Archivo Expanded (22 kB) and Condensed (14 kB) load when a page
  shows a headline or a headline figure, and the Latin Extended files only
  for pages that need them (`unicode-range`).
- The frame has its final size from the first paint. The session rail holds
  its full height (two lines on phones: the portfolio, then the status)
  before anyone is known to be signed in, and `main` is as tall as the window,
  so the footer stays put while a page loads.
- A new page is filled in before it is painted. `Shell.renderPage` runs change
  detection right after the router builds a page, so no frame shows an empty
  heading with the page jumping down after it.
- A section that loads late asks `HomeStore` for its own read only. A
  standfirst that grows as its facts load holds its lines on phones
  (`phoneLines` on `app-page-header`).
- Nothing jumps as data arrives: the strip holds its phase and trading run
  slots until the schedule is read (`TradingDayService.settled`), Today's
  blotter waits for it too, the setup card holds its place while the guide
  loads when it showed last time, and Insights keeps a fixed header line.
- Preloading the fonts was tried and dropped: it slowed first paint and did
  not reduce shifts.

Layout shift: `app-loading-state`, `app-empty-state` and `app-error-state`
all reserve at least 9.5rem (an error with a one-line message and a 44px
retry button), so a failed load no longer pushes the page down when it
replaces its skeleton. Still pass `rows` sized like the content it stands
for.

## Sign-in and the trader home

```mermaid
flowchart LR
  L[Email + password] -->|first login| E[Scan QR, enter code] --> R[Recovery codes, shown once] --> P[Alerts on this device?] --> H[Home]
  L -->|later logins| V[App code or recovery code] --> H
```

- **Routes.** `app.config.ts` wraps `app.routes.ts` with `protectRoutes()`, so
  every page gets `authGuard` unless it has `data: { public: true }`.
  `data: { bare: true }` shows a page without the app frame (sign-in).
  `/admin/users`, `/dashboard`, `/health`, `/live` and `/go-live` (Strategy
  review) also have `adminGuard`: anyone else sees
  the one **No access** page at the address they asked for (`/no-access`,
  kept out of the address bar). Home is `/`.
- **Nav** (M1, `shell/nav-items.ts`): seven pages on top, the rest in
  folding groups. Each group is a disclosure that remembers whether it is
  open (`localStorage`, `stonks.nav.groups`), and the group that holds the
  current page opens by itself. On day one a trader sees only the main
  pages: More and Advanced start folded. Admins start with System open
  (`defaultOpenGroups()`), so the rail fits a laptop screen.

  | Group | Pages | Who |
  |---|---|---|
  | (top) | Today, Strategies, Strategy Studio (`/studio`), Lab, Orders, Insights, Charts | everyone signed in (Strategy Studio and Lab need `lab.run`) |
  | More | Approvals (`/tickets`), Going live (`/going-live`), Watchlists, Calendar, Screener, Trial results (`/paper`), Leaderboard, Assistant | everyone. Approvals needs `portfolio.trade`, the Assistant shows only while it is on |
  | Advanced | Strategy review (`/go-live`), Options, Trade costs (`/trades`), Halts (traders: their own halts) | Strategy review admins only, Options once option chains are stored, Halts `killswitch.user` |
  | System | Dashboard (`/dashboard`), Health, Intraday engine (`/live`), Schedule, Data, Data quality, Universes, Model versions, Halts, Users | admins. Intraday engine once the engine streams or has run, Model versions while a new version waits |
  | Account menu (pinned below the nav) | Profile, Settings, Broker connections, Get set up, Help, Sign out | everyone signed in |

  Notifications has no menu item: the bell next to the Stonks name (and in
  the phone top bar) opens it, with the unread count. Journal, Trading runs,
  Fills and Alert settings are found with Search too.

  The nav scrolls between the search box and the account menu, with a
  shadow at an edge while there is more to scroll to, so the account menu
  never falls below the fold. A trader never gets a link to an admin-only
  page: the session rail's next run opens Today (admins: the schedule), and a
  trader resumes their own kill switch or clears their own breaker from the
  strip (`<app-strip-halt-actions>`), with the same ticket, typed words and
  code as the Halts page. A halt only an admin may end says so. The palette
  opens a ticker on its chart. Features that are off leave the nav
  (`FeatureFlagsService`, `core/features/`: the assistant while it is off,
  Options with no stored chains, the intraday engine before it ever ran,
  Model versions with no new version waiting). Settings, System tells
  admins how to turn the assistant on. With open reads and nobody signed in (dev)
  everything shows.
- **Signing out** (and a different user signing in on the same tab) loads
  `/login` afresh through `HARD_NAVIGATE` (`core/auth/hard-navigate.ts`),
  so no store keeps the last user's portfolios, stamp or halts. Only a 401
  from `/me` clears the user: a network blip or a 5xx keeps them. A 401 on
  the tab's own API token clears it and goes to sign-in. A reload in the
  middle of signing in shows "Signing in" until the next step is known.
- **Session.** `SessionService` asks `GET /api/auth/me` once (with the tab's
  API token when there is one, as the server prefers it). With no API token
  and no `stonks_csrf` cookie nobody can be signed in, so it reads the public
  `GET /api/auth/signup` instead: its `reads_open` tells `open` from
  `signed-out`, and the browser logs no refused request. Statuses:
  `signed-in`, `mfa-pending`, `open` (no one signed in but reads work: dev
  profile, pages behave as before), `signed-out`, `unreachable`.
- **Session interceptor** (`core/auth/session.interceptor.ts`, after the
  error interceptor): adds `X-CSRF-Token` (from the sign-in response, else the
  `__Host-stonks_csrf` cookie, or `stonks_csrf` without secure cookies) to
  unsafe same-origin calls that ride on the cookie;
  401 `mfa_required` goes to the code screen; a 401 after being signed in
  goes to sign-in with `?next=`; 403 `step_up_required` opens the step-up
  prompt and retries once. `ApiError.code` holds the auth code. Every
  problem response now has a machine `code` field (`not_found`,
  `step_up_required`, `mfa_required`, `auto_blocked`, ...), so read it
  instead of parsing `detail`. A 401 `mfa_required` also has `next_step`:
  `enrol` or `verify`.
- **Step-up.** Any action that needs a fresh code just calls the API: the
  interceptor asks when needed. The prompt is an `<app-sheet>` (Escape
  closes it, full screen on phones) with focus in the code field, and a
  cancelled prompt fails quietly (`quietError()`), with no toast. A page that knows beforehand (turning on auto)
  calls `await inject(StepUpService).ensure('Turn on auto for X.')` first.
  API tokens cannot step up; the prompt says to sign in instead.
- **QR codes** are drawn in the browser by `uqr` (pinned), behind
  `core/auth/qr.ts`. The secret never leaves the page. On a phone, "Add to
  authenticator app" (the `otpauth_uri` link) comes first, and the key has
  a Copy button (`<app-copy-button>`, which says so when the clipboard is
  blocked). Recovery codes also offer "Download .txt". The alerts step
  moves on only once push is really on, and says why otherwise.
- **Today** (`pages/home/`), the reference layout of the console. The H1
  greets the trader ("Hello, Ann", or "Today" with no name), and the
  standfirst opens with the long date, then a sentence built from data
  ("Monday 12 October. Your paper portfolio rose 0.37% today. The next run
  is at 22:45.", `standfirst()` in `home.page.ts`). Then, in this order:
  1. The setup band (`setup-card.ts`) while first-run steps are left: "Get
     set up", "2 of 3 done" in mono, the next step, a three-segment progress
     line, Continue setup, See a demo and Hide.
  2. The overview (`portfolio-card.ts`): My portfolio with its stamp and
     Details, the value as the one 52px mono figure (cents muted), the last
     session's change as a pill and a percent, the return since the start,
     a range picker (1W, 1M, 3M, 1Y, All) and the value curve
     (`equity-area.ts`, brass for a live portfolio). Beside it, a 320px facts
     column: Cash, Invested, Open orders, Worst drop, and the paper-days
     meter (one tick per day, accent when done) for the furthest follow.
     Admins get the totals across traders under it, never holdings, or one
     quiet line while there are too few traders with real money to sum.
  3. What moved (`moves-section.ts`), see "The markets on Today" below.
  4. The day's tape (`signals-card.ts`): one clock-ordered list of the price
     check, signals, runs, waiting tickets, fills, halts, Now and the next
     run.
  5. The markets: exchanges (`exchanges-section.ts`), index charts
     (`index-charts.ts`), headlines (`headlines-section.ts`) and Market
     breadth (`breadth-card.ts`).
  6. Holdings (`holdings-section.ts`) and Strategies I follow
     (`strategies-card.ts`).
  From 1280 px 3, 4 and 6 stand on the left and 5 is the 380 px side column.
  The last row takes up the difference in height, so no gap opens. From
  768 px to there it is one column with the markets two by two.
  The sections share their reads through `HomeStore` (`home-store.ts`,
  provided by the page), so the portfolio, orders and follows are each asked
  for once. A strategy row shows the name, its paper return and the last 30
  days as a sparkline (from the strategy's model book, `/api/shadow/pnl`),
  then `<app-follow-control>` (the modes and the Following switch on the same
  row from desktop). A run line counts only the orders and fills in the
  reader's own portfolios, as the API scopes them (`ownRunCounts()`). Runs
  that traded nothing in your portfolios fold into one line, such as "8
  trading runs finished, nothing for you". Status words read Done, Partly
  done or Failed (`shared/status-words.ts`). The unlock rule is said once
  under the list. Approve each trade and Automatic stay hidden until the
  broker portfolio, the paper days and the server's other checks pass, then
  ask for the step-up and a ticket. Automatic asks for the strategy's name as
  shown, never its id. On a phone the order is setup, portfolio, what
  moved, the tape, exchanges, indices, headlines, breadth, holdings,
  strategies.
- **The markets on Today** (REQ-UX-TODAY-12 to 15) come from one read,
  `GET /api/today/markets` (`src/stonks/app/today_markets.py`), which
  arrives with the first screen, so they add no API call. The server sends
  it after every other answer, so it never holds up the figures on top. It
  covers all
  your portfolios and watchlists and uses only stored data. The sections
  load once the page is idle.
  - What moved compares the last two closes. Each row has a gauge whose unit
    is that instrument's own usual day (its average daily change over the 20
    sessions before, at least 5), so a calm bond and a wild coin read on one
    scale. The most unusual moves come first, not the biggest percents. The
    grey lane is one usual day each way. A cut bar went past the end of the
    scale, four usual days. Under the row are the dated facts between the
    two closes: results, an SEC filing, an ex-dividend date, a headline.
    They are never called the cause. A report whose result is not stored
    reads "Results were planned for", never as results, and a day the
    source only estimated is left out until the result is there.
  - Exchanges shows the ones your instruments trade on, most used first, in
    your own time, on the server's clock. It turns over on the minute
    without a request. A lunch break (Hong Kong, Shanghai) is not shown.
  - Indices draws up to four stored series. A fund that stands in for an
    index shows its ticker instead of a level. An index that stopped
    updating gives way to its fund.
  - Headlines are outside text. They are bound as text, never as markup, and
    link only over https.
  - What the data does not hold is said in words (`missing` in the answer),
    with a link to Data for an admin. Someone with no portfolio and no
    watchlist sees the usual exchanges, the index charts and headlines about
    those indices under their first step.
  - A read that broke says "Could not read this just now" (`unread` in the
    answer), never that the data is not there.
  - Someone with a watchlist but no portfolio sees What moved too, above the
    index charts.
  - Counts, days and the list of indices are set in `[today]`
    (`config/default.toml`).
- **Dashboard** (admins, `pages/dashboard/`): a standfirst from the checks
  and strategy counts ("All 12 checks passed. 4 approved, 2 on trial."), a
  summary strip (value, cash, positions, drawdown, strategies), then the
  value and drawdown chart and the positions on the left, and Health (the
  passed count as a mono figure, one row per check) and the recent trading
  runs on the right.
- **Sign-in** (`pages/login/`): a centred 400px sheet on the page
  background with the brand mark above it and no app chrome. The password,
  the code (or setting up the app, or a recovery code) and the recovery
  codes are steps in the same sheet, with Password and Code marked over the
  heading.
- **Not found and No access**: the page header with a standfirst and the
  empty state with one action, Go to Today.
- **Follow** (`pages/strategies/follow-panel.ts`): the strategy page of a
  strategy on trial or approved has a Follow panel. Pick "Alerts only"
  (notify, which needs no portfolio and reads "No portfolio" once you
  follow) or "Paper" in one of your portfolios, then
  `POST /api/subscriptions` (`portfolio.trade`). A strategy on trial can be
  followed on Alerts only. Switching from Paper back to Alerts only asks
  first, since the paper days start again from 0. Approve each trade and
  Automatic are never starting modes. Once you follow it, the panel shows
  `<app-follow-control>` for each portfolio, the same control Today uses,
  to switch it on or off and change the mode.
  The server routes exist now: `GET /api/subscriptions` (each row has
  `paper_days_completed`, `paper_days_required`, `auto_blockers` and
  `paused_reason`), `POST /api/subscriptions` and
  `PATCH /api/subscriptions/{id}` with `{enabled?, mode?, reason?}`. Auto
  answers 403 `step_up_required` without a fresh second factor, and 409
  `auto_blocked` with `blockers` while the checklist fails.
  `GET /api/portfolios` lists your portfolios, each with `trading` (paper
  or live). The console reads the PAPER or LIVE stamp from there, not from
  `GET /api/portfolios/trading-modes` (MCP uses that one).
  The default portfolio at Alpaca or an IB Gateway is LIVE only when its
  orders really go to a live account (`broker` is `alpaca` or `ibkr`), the
  same answer the order paths use.
- **Profile** (`pages/profile/`): account, password, new recovery codes and
  API tokens (a new token is shown once). A token unused for 90 days carries a
  pill, and Last uses opens its last 20 uses (`token-uses.ts`). Sign-in and
  security live here, not in Settings.
- **Portfolios** (`pages/portfolios/`, a tab under Portfolio): "Your portfolios"
  lists each with its PAPER or LIVE stamp, renames one
  (`PATCH /api/portfolios/{id}`) and opens a new paper portfolio with an
  optional starting cash (`POST /api/portfolios`, both `portfolio.manage`).
  Pause, Resume and Archive ask for a reason (`PUT /api/portfolios/{id}/status`),
  and Limits sets that portfolio's own limits (`PUT .../risk-limits`,
  `portfolio-limits-sheet.ts`), which can only be stricter. A follow that such a
  change paused says why in plain words (`shared/follow/follow-rules.ts` `pausedNote`).
  The portfolio picker reloads after each change.
- **Alert settings**
  (`/notifications/settings`) holds the alerts per type and channel and quiet
  hours next to the push opt-in.
  `GET /api/notifications/preferences` has `channel_defaults`: whether each
  channel is on when you never set it, and whether it stands in for push.
  It also has `event_alerts`, one switch per upcoming-event kind (`earnings`,
  `dividends`, `economic`) with plain words. `PUT` takes `event_alerts` and
  `preferences`, and changes only what it is given.
- **Owners.** Jobs and Studio drafts record `owner_id`. A trader sees only
  their own jobs and drafts (others are 404). Admins see all of them.
  `GET /api/alerts` shows only your alerts (admins also see the admin
  audience).
- **Users** (`pages/admin-users/`): add a person, change role, disable or
  enable, reset their authenticator, and reset their password (a sheet
  with the new password and their email typed to confirm). A password reset
  signs them out and stops their API tokens. Every change asks for a fresh
  code. The Status column flags what needs a look, the worst first: Disabled,
  Codes off (100 wrong codes in a row), No authenticator, Unused token.

Checked at 375px in Chromium: no sideways scroll and 44px targets on sign-in,
set-up, home (trader and admin), profile, settings and users.

## Security

- Every same-origin `/api/` request carries a credential, reads included:
  the auth interceptor sets `withCredentials` (session cookie) and adds
  `Authorization: Bearer` when the tab has an API token. Other origins get
  neither.
- The bearer token lives in memory and `sessionStorage` only. It is never
  logged, never put in a URL, never written to `localStorage`.
- Job event streams use the short-lived, job-scoped stream token in `?token=`.
- The console never talks to a broker directly; everything goes through the API.
