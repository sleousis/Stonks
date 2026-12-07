import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  linkedSignal,
  resource,
  signal,
} from '@angular/core';

import type {
  ColumnMapping,
  StatementImportRequest,
  StatementImportView,
  StatementPresetView,
  StatementPreview,
  StatementRowView,
} from '../../api/models';
import { StatementImportsService } from '../../api/statement-imports.service';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { formatDate } from '../../core/format/format';
import { ToastService } from '../../core/notify/toast.service';
import { DataTable, type TableColumn } from '../../shared/ui/data-table/data-table';
import { PageHeader } from '../../shared/ui/page-header';
import { PermissionNote } from '../../shared/ui/permission-note';
import { type SegmentOption, Segmented } from '../../shared/ui/segmented';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { currencyChoices } from '../insights/currencies';
import { ExportSteps, groupByBroker } from './broker-exports-panel';
import {
  MAPPED_FIELDS,
  type MappedField,
  cleanMapping,
  textToList,
  textToTypes,
  typesToText,
} from './statement-mapping';

type Target = 'new' | 'existing';

const TARGETS: SegmentOption<Target>[] = [
  { value: 'new', label: 'A new portfolio' },
  { value: 'existing', label: 'An earlier import' },
];

const STATUS_LABELS: Record<string, string> = {
  new: 'New',
  duplicate: 'Already imported',
  skipped: 'Skipped',
};

const STATUS_TONES: Record<string, 'positive' | 'neutral' | 'warn'> = {
  new: 'positive',
  duplicate: 'neutral',
  skipped: 'warn',
};

/** "dividend" reads "Dividend", "cash_in" reads "Cash in". */
function kindLabel(kind: string | null | undefined): string | null {
  if (!kind) return null;
  const words = kind.replace(/_/g, ' ');
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/**
 * What each row becomes: its status first, then the trade. Status and Kind
 * filter a long file; why a row was skipped sits in its detail.
 */
const ROW_COLUMNS: TableColumn<StatementRowView>[] = [
  { key: 'line', label: 'Line', format: 'integer', mobile: 'title', hoist: 'never', help: false },
  {
    key: 'status',
    label: 'Status',
    format: 'status',
    value: (r) => STATUS_LABELS[r.status] ?? r.status,
    status: (r) => ({ word: STATUS_LABELS[r.status] ?? r.status, tone: STATUS_TONES[r.status] }),
    facet: true,
    mobile: 'inline',
    help: false,
  },
  { key: 'kind', label: 'Kind', value: (r) => kindLabel(r.kind), facet: true, help: false },
  { key: 'day', label: 'Date', format: 'date', help: false },
  {
    key: 'symbol',
    label: 'Symbol',
    ticker: true,
    value: (r) => r.ticker ?? r.symbol ?? null,
    help: false,
  },
  { key: 'quantity', label: 'Quantity', format: 'number', help: false },
  {
    key: 'amount',
    label: 'Amount',
    format: 'signedMoney',
    currency: (r) => r.currency,
    tone: true,
    mobile: 'figure',
    help: false,
  },
  { key: 'reason', label: 'Why skipped', priority: 3, group: 'Why', help: false },
];

/** The file's language, as the preview names it. */
const LOCALE_NAMES: Record<string, string> = {
  en: 'English',
  nl: 'Dutch',
  de: 'German',
  fr: 'French',
  es: 'Spanish',
  it: 'Italian',
  pt: 'Portuguese',
};

/** Find the broker export from the headers (else guess a column mapping). */
const AUTO = 'auto';
/** Skip the broker exports: map the columns by hand. */
const NO_PRESET = 'none';

interface Choice {
  value: string;
  label: string;
}

/** Date formats shown as an example date (31 December 2025). */
const DATE_FORMATS: Choice[] = [
  { value: '', label: 'Find it out' },
  { value: '%d/%m/%Y', label: '31/12/2025' },
  { value: '%m/%d/%Y', label: '12/31/2025' },
  { value: '%Y-%m-%d', label: '2025-12-31' },
  { value: '%d.%m.%Y', label: '31.12.2025' },
  { value: '%d-%m-%Y', label: '31-12-2025' },
];

/** Exchanges a plain symbol can trade on, as the symbol mapping knows them. */
const EXCHANGES: Choice[] = [
  { value: '', label: 'Not set: dollar trades count as US' },
  { value: 'US', label: 'United States' },
  { value: 'LSE', label: 'London' },
  { value: 'XETRA', label: 'Germany (Xetra)' },
  { value: 'TSX', label: 'Toronto' },
  { value: 'TSXV', label: 'TSX Venture' },
  { value: 'ASX', label: 'Australia' },
];

/** The choices, plus the current value when a guess set one that is not listed. */
function withCurrent(list: Choice[], current: string): Choice[] {
  return !current || list.some((c) => c.value === current)
    ? list
    : [...list, { value: current, label: current }];
}

/** Rough bytes cap for a file read in the browser (the API allows 5 MB of text). */
const MAX_FILE_BYTES = 5_000_000;

/**
 * CSV statements for brokers without an API (roadmap 23.17). Pick a file,
 * map its columns onto trades, dividends and cash flows, preview every row,
 * then import. The rows land where a broker connection puts them, so
 * insights, cash flows and tax reports read them. Rows already imported are
 * never added twice, and each import can be undone.
 */
@Component({
  selector: 'app-statement-import-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    PageHeader,
    PermissionNote,
    Segmented,
    DataTable,
    EmptyState,
    ErrorState,
    LoadingState,
    ExportSteps,
  ],
  template: `
    <app-page-header
      title="Import a CSV statement"
      description="Bring trades, dividends and cash flows in from the CSV file your broker exports. DEGIRO files need no mapping."
      backPath="/connections"
      backLabel="Broker connections"
    />

    <section class="panel" aria-labelledby="file-title">
      <div class="panel-head"><h2 id="file-title">1. The file</h2></div>
      <div class="panel-body form form-narrow">
        <div class="field">
          <label for="imp-file">CSV file</label>
          <!-- A drop zone (F140): the real file input covers it, so a click, a
               keyboard press or a dropped file all reach the input itself. -->
          <div class="drop" [class.over]="dragOver()" [class.picked]="!!filename()">
            <svg class="drop-mark" viewBox="0 0 24 24" fill="none" aria-hidden="true">
              <path
                d="M6 3.5h8l4 4V20.5H6z"
                stroke="currentColor"
                stroke-width="1.5"
                stroke-linejoin="round"
              />
              <path d="M14 3.5v4h4" stroke="currentColor" stroke-width="1.5" />
              <path
                d="M12 11v6m-2.5-2.5L12 17l2.5-2.5"
                stroke="currentColor"
                stroke-width="1.5"
                stroke-linecap="round"
                stroke-linejoin="round"
              />
            </svg>
            <span class="drop-text" aria-hidden="true">
              @if (filename(); as name) {
                <strong>{{ name }}</strong>
                <span>{{ lineCount() }} lines. Drop or choose another file to replace it.</span>
              } @else {
                <strong>Drop the CSV file here</strong>
                <span>or choose one. It stays in your browser until you preview it.</span>
              }
            </span>
            <input
              id="imp-file"
              class="drop-input"
              type="file"
              accept=".csv,text/csv"
              aria-describedby="imp-file-hint"
              (dragenter)="dragOver.set(true)"
              (dragleave)="dragOver.set(false)"
              (drop)="dragOver.set(false)"
              (change)="pickFile($any($event.target).files)"
            />
          </div>
          <span id="imp-file-hint" class="visually-hidden">
            @if (filename()) {
              {{ filename() }}, {{ lineCount() }} lines.
            } @else {
              The file stays in your browser until you preview it.
            }
          </span>
        </div>
        <div class="field">
          <label for="imp-preset">What file is it?</label>
          <select
            id="imp-preset"
            class="input"
            aria-describedby="imp-preset-hint"
            (change)="choosePreset($any($event.target).value)"
          >
            <option [value]="auto" [selected]="choice() === auto">Find out from the headers</option>
            @for (p of presetList(); track p.id) {
              <option [value]="p.id" [selected]="choice() === p.id">
                {{ p.broker }} {{ p.label }}
              </option>
            }
            <option [value]="none" [selected]="choice() === none">
              Another broker: I map the columns
            </option>
          </select>
          @if (exportSteps(); as e) {
            <!-- The broker's files in order, here once it is picked (F95). -->
            <app-export-steps
              id="imp-preset-hint"
              [brokerName]="e.broker"
              [presets]="e.presets"
              [current]="choice()"
            />
          } @else {
            <span id="imp-preset-hint" class="hint">{{ presetHint() }}</span>
          }
        </div>
        @if (holdings()) {
          <div class="field">
            <label for="imp-asof">Day of the export</label>
            <input
              id="imp-asof"
              class="input"
              type="date"
              aria-describedby="imp-asof-hint"
              [value]="asOf()"
              (input)="asOf.set($any($event.target).value)"
            />
            <span id="imp-asof-hint" class="hint"
              >The holdings and cash are as of this day. Empty means today.</span
            >
          </div>
        }
        <div class="field">
          <span class="label" aria-hidden="true">Import into</span>
          <app-segmented
            label="Import into"
            [options]="targets"
            [value]="target()"
            (valueChange)="target.set($event)"
          />
        </div>
        @if (target() === 'new') {
          <div class="grid-2">
            <div class="field">
              <label for="imp-name">Portfolio name</label>
              <input
                id="imp-name"
                class="input"
                maxlength="80"
                placeholder="e.g. Old broker"
                [value]="newName()"
                (input)="newName.set($any($event.target).value)"
              />
            </div>
            <div class="field">
              <label for="imp-ccy">Currency</label>
              <select id="imp-ccy" class="input" (change)="currency.set($any($event.target).value)">
                @for (c of currencies(); track c.code) {
                  <option [value]="c.code" [selected]="c.code === currency()">
                    {{ c.code }} {{ c.name }}
                  </option>
                }
              </select>
            </div>
          </div>
        } @else {
          <div class="field">
            <label for="imp-portfolio">Portfolio</label>
            <select
              id="imp-portfolio"
              class="input"
              (change)="portfolioId.set($any($event.target).value)"
            >
              <option value="" [selected]="!portfolioId()">Choose one</option>
              @for (p of csvPortfolios(); track p.id) {
                <option [value]="p.id" [selected]="portfolioId() === p.id">{{ p.name }}</option>
              }
            </select>
            @if (csvPortfolios().length === 0) {
              <span class="hint">No earlier imports yet. Start with a new portfolio.</span>
            }
          </div>
        }
      </div>
    </section>

    @if (headers().length) {
      <section class="panel" aria-labelledby="map-title">
        <div class="panel-head">
          <h2 id="map-title">2. Which column is which</h2>
          @if (guessed()) {
            <span class="hint">A first guess from the headers. Check it.</span>
          }
        </div>
        <div class="panel-body form">
          <div class="grid-3">
            @for (f of fields; track f.key) {
              <div class="field">
                <label [for]="'imp-col-' + f.key">{{ f.label }}</label>
                <select
                  class="input"
                  [id]="'imp-col-' + f.key"
                  (change)="setColumn(f.key, $any($event.target).value)"
                >
                  @if (!f.required) {
                    <option value="" [selected]="!column(f.key)">Not in the file</option>
                  }
                  @for (h of headers(); track h) {
                    <option [value]="h" [selected]="column(f.key) === h">{{ h }}</option>
                  }
                </select>
              </div>
            }
          </div>
          <details class="more" [open]="moreOpen()">
            <summary>More options</summary>
            <div class="grid-2">
              <div class="field">
                <label for="imp-types">Type values</label>
                <input
                  id="imp-types"
                  class="input"
                  aria-describedby="imp-types-hint"
                  [value]="typesText()"
                  (input)="typesText.set($any($event.target).value)"
                />
                <span id="imp-types-hint" class="hint"
                  >What each value in the type column means, for example BUY=trade, DIV=dividend.
                  Kinds: trade, dividend, interest, fee, deposit, withdrawal, split, other.</span
                >
              </div>
              <div class="field">
                <label for="imp-sells">Values that mean a sale</label>
                <input
                  id="imp-sells"
                  class="input"
                  placeholder="SELL"
                  [value]="sellsText()"
                  (input)="sellsText.set($any($event.target).value)"
                />
              </div>
              <div class="field">
                <label for="imp-datefmt">How dates look</label>
                <select
                  id="imp-datefmt"
                  class="input"
                  (change)="dateFormat.set($any($event.target).value)"
                >
                  @for (d of dateFormats(); track d.value) {
                    <option [value]="d.value" [selected]="dateFormat() === d.value">
                      {{ d.label }}
                    </option>
                  }
                </select>
              </div>
              <div class="field">
                <label for="imp-exchange">Where your symbols trade</label>
                <select
                  id="imp-exchange"
                  class="input"
                  (change)="exchange.set($any($event.target).value)"
                >
                  @for (x of exchanges(); track x.value) {
                    <option [value]="x.value" [selected]="exchange() === x.value">
                      {{ x.label }}
                    </option>
                  }
                </select>
              </div>
            </div>
          </details>
          @if (badTypes().length) {
            <p class="error callout" data-tone="loss" role="alert">
              Not understood: {{ badTypes().join(', ') }}
            </p>
          }
        </div>
      </section>
    }

    <div class="actions">
      @let ready = result()?.new ?? 0;
      <button
        type="button"
        class="btn"
        [class.btn-primary]="!ready"
        [disabled]="!canPreview() || busy()"
        [attr.aria-describedby]="previewWhy() ? 'imp-preview-why' : null"
        (click)="preview()"
      >
        {{ busy() === 'preview' ? 'Reading…' : result() ? 'Preview again' : 'Preview' }}
      </button>
      @if (ready) {
        <button
          type="button"
          class="btn btn-primary"
          [disabled]="!!busy() || !canImport()"
          (click)="commit()"
        >
          {{ busy() === 'commit' ? 'Importing…' : 'Import ' + rowsText(ready) }}
        </button>
      }
      @if (previewWhy(); as why) {
        <!-- A disabled Preview says what is missing (F140). -->
        <span id="imp-preview-why" class="why">{{ why }}</span>
      }
    </div>
    <app-permission-note permission="portfolio.manage" />
    @if (error(); as e) {
      <p class="error callout" data-tone="loss" role="alert">{{ e }}</p>
    }

    @if (result(); as r) {
      <section class="panel" aria-labelledby="preview-title">
        <div class="panel-head">
          <h2 id="preview-title">3. Preview</h2>
          <span class="hint" role="status">{{ summary(r) }}</span>
        </div>
        @if (duplicateText(r) || r.unmapped.length || r.notes?.length) {
          <div class="panel-body preview-notes">
            @if (duplicateText(r); as dup) {
              <p class="note callout" data-tone="warn" role="note">{{ dup }}</p>
            }
            @if (r.unmapped.length) {
              <p class="note callout" data-tone="neutral">
                Not covered, kept by symbol: {{ r.unmapped.join(', ') }}
              </p>
            }
            @if (r.notes?.length) {
              <ul class="notes callout" data-tone="neutral">
                @for (n of r.notes; track n) {
                  <li class="note">{{ n }}</li>
                }
              </ul>
            }
          </div>
        }
        <app-data-table
          caption="Rows of the statement"
          [rows]="r.rows"
          [columns]="rowColumns"
          [rowKey]="rowKey"
          [pageSize]="25"
        />
      </section>
    }

    <section class="panel history" aria-labelledby="done-title">
      <div class="panel-head"><h2 id="done-title">Your imports</h2></div>
      @if (imports.error(); as err) {
        <app-error-state
          title="Could not load your imports"
          [error]="err"
          (retry)="imports.reload()"
        />
      } @else if (!imports.hasValue()) {
        <app-loading-state label="Loading your imports" [rows]="2" />
      } @else if (imports.value().length === 0) {
        <app-empty-state
          title="No imports yet"
          message="Each import shows here, and you can undo it."
        />
      } @else {
        <ul class="panel-body imports">
          @for (i of imports.value(); track i.id) {
            <li class="import" [class.undone]="i.undone_at">
              <div class="import-text">
                <span class="import-name">{{ i.filename || i.id }}</span>
                <span class="hint">
                  {{ i.portfolio_name || i.portfolio_id }}: {{ i.rows_added }} added,
                  {{ i.rows_duplicate }} already there, {{ i.rows_skipped }} skipped.
                  @if (i.undone_at) {
                    Undone {{ day(i.undone_at) }}.
                  }
                </span>
              </div>
              @if (!i.undone_at) {
                <button
                  type="button"
                  class="btn btn-ghost"
                  [attr.aria-label]="'Undo the import of ' + (i.filename || i.id)"
                  [disabled]="!canImport() || !!busy()"
                  (click)="undo(i)"
                >
                  Undo
                </button>
              }
            </li>
          }
        </ul>
      }
    </section>
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: grid;
      gap: var(--space-4);
      min-width: 0;
    }
    @include bp.phone {
      :host {
        gap: var(--space-3);
      }
    }
    .form {
      display: grid;
      gap: var(--space-4);
    }
    /* The file step reads as a form, not a full-width strip. */
    .form-narrow {
      max-width: 44rem;
    }
    /* Past imports are a new topic: the section gap above them. */
    .history {
      margin-top: calc(var(--section-gap) - var(--space-4));
    }
    /* The file drop zone: a dashed well; the real input lies over it. */
    .drop {
      position: relative;
      display: flex;
      align-items: center;
      gap: var(--space-3);
      min-height: 88px;
      padding: var(--space-4);
      border: 1px dashed var(--rule-control);
      border-radius: var(--r-sheet);
      background: var(--sunk);
      color: var(--ink-2);
      transition:
        border-color var(--dur-fast) var(--ease-out),
        background-color var(--dur-fast) var(--ease-out);
    }
    .drop:hover,
    .drop.over {
      border-color: var(--accent);
      background: var(--accent-soft);
    }
    .drop.picked {
      border-style: solid;
    }
    .drop:focus-within {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    .drop-mark {
      flex: none;
      width: 28px;
      height: 28px;
      color: var(--muted);
    }
    .drop.picked .drop-mark,
    .drop.over .drop-mark {
      color: var(--accent);
    }
    .drop-text {
      display: grid;
      gap: 2px;
      min-width: 0;
      overflow-wrap: anywhere;
      font-size: var(--text-sm);

      strong {
        color: var(--ink);
        font-size: var(--text-md);
        font-weight: var(--weight-semibold);
      }
    }
    .drop-input {
      position: absolute;
      inset: 0;
      width: 100%;
      height: 100%;
      opacity: 0;
      cursor: pointer;
    }
    .label {
      font-size: var(--text-sm);
      font-weight: var(--weight-medium);
    }
    .why {
      align-self: center;
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .grid-2,
    .grid-3 {
      display: grid;
      gap: var(--space-3);
      grid-template-columns: repeat(auto-fit, minmax(14rem, 1fr));
    }
    .hint {
      font-size: var(--text-xs);
      color: var(--muted);
    }
    .panel-head .hint {
      font-size: var(--text-sm);
      color: var(--ink-2);
      font-variant-numeric: tabular-nums slashed-zero;
    }
    .error {
      margin: 0;
    }
    .preview-notes {
      display: grid;
      gap: var(--space-2);
      border-bottom: 1px solid var(--rule);
    }
    .preview-notes p {
      margin: 0;
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
    }
    .actions .btn,
    .import .btn {
      min-height: var(--touch-min);
    }
    @include bp.phone {
      .actions .btn {
        flex: 1 1 100%;
      }
    }
    .more summary {
      display: inline-flex;
      align-items: center;
      min-height: var(--touch-min);
      cursor: pointer;
      color: var(--ink-2);
      font-size: var(--text-sm);
      font-weight: var(--weight-medium);
    }
    .more .grid-2 {
      margin-top: var(--space-2);
    }
    .notes {
      display: grid;
      gap: var(--space-1);
      margin: 0;
      padding-left: var(--space-6);
    }
    .notes > * + * {
      margin-top: 0;
    }
    .imports {
      display: grid;
      margin: 0;
      padding-block: var(--space-1);
      list-style: none;
    }
    .import {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-2);
      padding: var(--space-2) 0;
      border-bottom: 1px solid var(--rule);
    }
    .import:last-child {
      border-bottom: 0;
    }
    .import.undone .import-name {
      text-decoration: line-through;
    }
    .import-text {
      display: grid;
      gap: 2px;
      min-width: 0;
      overflow-wrap: anywhere;
    }
    .import-name {
      font-weight: var(--weight-semibold);
    }
  `,
})
export class StatementImportPage {
  private readonly api = inject(StatementImportsService);
  private readonly session = inject(SessionService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);

  protected readonly targets = TARGETS;
  protected readonly auto = AUTO;
  protected readonly none = NO_PRESET;
  protected readonly fields = MAPPED_FIELDS;
  protected readonly rowColumns = ROW_COLUMNS;
  protected readonly rowKey = (r: StatementRowView) => String(r.line);

  protected readonly content = signal('');
  protected readonly filename = signal<string | null>(null);
  protected readonly target = signal<Target>('new');
  protected readonly newName = signal('');
  protected readonly currency = signal('USD');
  /** A select of currencies (F140), never a free three-letter box. */
  protected readonly currencies = computed(() => currencyChoices(this.currency()));
  /** A file is dragged over the drop zone. */
  protected readonly dragOver = signal(false);
  protected readonly portfolioId = signal('');
  protected readonly headers = signal<string[]>([]);
  protected readonly guessed = signal(false);
  protected readonly mapping = signal<ColumnMapping | null>(null);
  protected readonly typesText = signal('');
  protected readonly sellsText = signal('');
  protected readonly dateFormat = signal('');
  protected readonly exchange = signal('');
  protected readonly result = signal<StatementPreview | null>(null);
  /** More options opens by itself when the preview skipped rows. */
  protected readonly moreOpen = computed(() => (this.result()?.skipped ?? 0) > 0);
  /** Date formats as examples, plus the guessed one when it is not listed. */
  protected readonly dateFormats = computed(() => withCurrent(DATE_FORMATS, this.dateFormat()));
  protected readonly exchanges = computed(() => withCurrent(EXCHANGES, this.exchange()));
  /** The request the shown preview was made from; Import sends only this. */
  private previewed: string | null = null;
  protected readonly error = signal<string | null>(null);
  protected readonly busy = signal<'preview' | 'commit' | 'undo' | null>(null);

  protected readonly imports = resource({ loader: () => this.api.list() });
  protected readonly presets = resource({ loader: () => this.api.presets() });
  protected readonly presetList = computed<StatementPresetView[]>(() =>
    this.presets.hasValue() ? this.presets.value() : [],
  );
  /** `?preset=` from the Broker connections page (router input binding). */
  readonly preset = input<string>();
  /** `auto`, `none`, or a preset id. */
  protected readonly choice = linkedSignal(() => this.preset() || AUTO);
  protected readonly asOf = signal('');
  protected readonly chosenPreset = computed(() =>
    this.presetList().find((p) => p.id === this.choice()),
  );
  /** A holdings export (DEGIRO Portfolio) describes one day. */
  protected readonly holdings = computed(
    () => this.chosenPreset()?.kind === 'holdings' || this.result()?.kind === 'holdings',
  );
  protected readonly presetHint = computed(() => {
    const p = this.chosenPreset();
    if (p) return p.how_to_export;
    if (this.choice() === NO_PRESET) return 'You say which column is which after the preview.';
    return 'A known broker export (DEGIRO) is found from its headers. Any other file gets a first guess at its columns.';
  });

  protected readonly lineCount = computed(
    () => this.content().split(/\r?\n/).filter(Boolean).length,
  );
  protected readonly badTypes = computed(() => textToTypes(this.typesText()).bad);
  protected readonly canImport = computed(() => this.session.can('portfolio.manage'));
  protected readonly csvPortfolios = computed(() => {
    const seen = new Map<string, string>();
    for (const i of this.imports.hasValue() ? this.imports.value() : []) {
      if (!seen.has(i.portfolio_id)) seen.set(i.portfolio_id, i.portfolio_name || i.portfolio_id);
    }
    return [...seen].map(([id, name]) => ({ id, name }));
  });
  protected readonly canPreview = computed(() => !this.previewWhy() && this.canImport());
  /** What Preview still needs, said beside it while it is off (F140). */
  protected readonly previewWhy = computed(() => {
    if (!this.canImport()) return null; // The permission note says why.
    if (!this.content()) return 'Pick a CSV file first.';
    if (this.target() === 'new' && !this.newName().trim()) return 'Name the new portfolio.';
    if (this.target() === 'existing' && !this.portfolioId())
      return 'Choose the portfolio to add to.';
    return null;
  });
  /** The picked broker export's files in order, when the file is one of them. */
  protected readonly exportSteps = computed(() => {
    const p = this.chosenPreset();
    return p ? (groupByBroker(this.presetList()).find((b) => b.broker === p.broker) ?? null) : null;
  });

  protected localeName(code: string): string {
    return LOCALE_NAMES[code] ?? code;
  }

  protected rowsText(n: number): string {
    return `${n} new ${n === 1 ? 'row' : 'rows'}`;
  }

  /** "Read as DEGIRO Transactions, Dutch. 4 new, 0 already imported, 1 skipped, 5 Jan to 9 Jan." */
  protected summary(r: StatementPreview): string {
    const read = r.preset_label
      ? `Read as ${r.preset_label}${r.locale ? ', ' + this.localeName(r.locale) : ''}. `
      : '';
    const range = r.first_date ? `, ${this.day(r.first_date)} to ${this.day(r.last_date)}` : '';
    return `${read}${r.new} new, ${r.duplicate} already imported, ${r.skipped} skipped${range}.`;
  }

  /** Where the duplicate rows already are, and what to do about it. */
  protected duplicateText(r: StatementPreview): string | null {
    const src = r.duplicates_in;
    if (!r.duplicate || !src) return null;
    const where = `${src.portfolio_name ?? src.portfolio_id} (imported ${this.day(src.imported_on)})`;
    if (r.new) return `${r.duplicate} rows are already in ${where} and are left out.`;
    return `These rows are already in ${where}. Pick An earlier import to add to it, or undo that import first.`;
  }

  protected choosePreset(value: string): void {
    this.choice.set(value || AUTO);
    this.mapping.set(null);
    this.headers.set([]);
    this.result.set(null);
    this.error.set(null);
  }

  protected column(field: MappedField): string {
    return (this.mapping()?.[field] as string | null | undefined) ?? '';
  }

  protected setColumn(field: MappedField, value: string): void {
    const current = this.mapping();
    if (!current) return;
    const next = { ...current, [field]: value || null } as ColumnMapping;
    if (field === 'type') next.kind = value ? null : 'trade';
    this.mapping.set(next);
    this.result.set(null);
  }

  protected async pickFile(files: FileList | null): Promise<void> {
    const file = files?.[0];
    this.result.set(null);
    this.error.set(null);
    if (!file) return;
    if (file.size > MAX_FILE_BYTES) {
      this.error.set('That file is over 5 MB. Split it into smaller statements.');
      return;
    }
    this.filename.set(file.name);
    this.content.set(await file.text());
    // A fresh file starts from a fresh guess.
    this.mapping.set(null);
    this.headers.set([]);
  }

  private body(): StatementImportRequest {
    const mapping = this.mapping();
    const body: StatementImportRequest = {
      content: this.content(),
      filename: this.filename(),
      currency: this.currency() || 'USD',
      portfolio_id: this.target() === 'existing' ? this.portfolioId() : null,
      new_portfolio: this.target() === 'new' ? this.newName().trim() : null,
    };
    const preset = this.choice();
    if (preset !== AUTO) body.preset = preset;
    if (this.holdings() && this.asOf()) body.as_of = this.asOf();
    // Only a preview without a preset fills the mapping (choosePreset clears it).
    if (mapping) {
      body.mapping = cleanMapping({
        ...mapping,
        types: textToTypes(this.typesText()).types,
        sell_values: textToList(this.sellsText()),
        date_format: this.dateFormat() || null,
        exchange: this.exchange() || null,
      });
    }
    return body;
  }

  protected async preview(): Promise<void> {
    this.busy.set('preview');
    this.error.set(null);
    try {
      const out = await this.api.preview(this.body());
      if (!this.mapping() && out.mapping) {
        this.mapping.set(out.mapping);
        this.typesText.set(typesToText(out.mapping.types));
        this.sellsText.set((out.mapping.sell_values ?? []).join(', '));
        this.dateFormat.set(out.mapping.date_format ?? '');
        this.exchange.set(out.mapping.exchange ?? '');
      }
      // A broker preset reads the columns itself: nothing to map.
      this.headers.set(out.mapping ? out.headers : []);
      this.guessed.set(out.guessed);
      this.result.set(out);
      this.previewed = JSON.stringify(this.body());
    } catch (e) {
      this.error.set(e instanceof Error ? e.message : 'Could not read the statement.');
    } finally {
      this.busy.set(null);
    }
  }

  protected async commit(): Promise<void> {
    const body = this.body();
    // A field changed since the preview: its rows and counts no longer say
    // what would be imported, or into which portfolio.
    if (JSON.stringify(body) !== this.previewed) {
      this.result.set(null);
      this.error.set('The settings changed since the preview. Preview again.');
      return;
    }
    this.busy.set('commit');
    this.error.set(null);
    try {
      const done = await this.api.commit(body);
      this.toasts.success(
        `${done.rows_added} rows imported into ${done.portfolio_name ?? done.portfolio_id}.`,
        'Statement imported',
      );
      this.target.set('existing');
      this.portfolioId.set(done.portfolio_id);
      this.result.set(null);
      this.imports.reload();
    } catch (e) {
      this.error.set(e instanceof Error ? e.message : 'Could not import the statement.');
    } finally {
      this.busy.set(null);
    }
  }

  protected async undo(i: StatementImportView): Promise<void> {
    const ok = await this.confirm.confirm({
      title: `Undo the import of ${i.filename || i.id}?`,
      message: `The ${i.rows_added} rows it added go, and the holdings are worked out again. You can import the file again later.`,
      confirmLabel: 'Undo import',
      tone: 'danger',
    });
    if (!ok) return;
    this.busy.set('undo');
    try {
      await this.api.undo(i.id);
      this.imports.reload();
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(null);
    }
  }

  protected day(value: string | null | undefined): string {
    return formatDate(value);
  }
}
