import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  input,
  output,
  resource,
  signal,
} from '@angular/core';

import { ChartsService } from '../../api/charts.service';
import type { MissingLineView, ReturnLineView, StrategySummary } from '../../api/models';
import { StrategiesService } from '../../api/strategies.service';
import { SessionService } from '../../core/auth/session.service';
import { formatDate, formatPercent } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { jsonCodec, readStored, writeStored } from '../../core/storage/stored';
import { strategyDisplayName } from '../strategy-names';
import { ErrorState } from '../ui/states';
import { TickerInput } from '../ui/ticker-input/ticker-input';
import type { ChartColor, ChartSeries } from './chart-engine';

/** Most lines a person adds to one chart (REQ-LEAD-GAP-8). */
export const MAX_COMPARED_LINES = 4;

export interface ComparedLine {
  kind: 'ticker' | 'strategy';
  id: string;
}

/**
 * How the added lines are drawn. None uses a colour a return chart already
 * gives a meaning: brass is real money, cobalt and ink its test, red a drop.
 */
export const COMPARE_STYLES: readonly { color: ChartColor; dashed: boolean }[] = [
  { color: 'violet', dashed: false },
  { color: 'info', dashed: false },
  { color: 'violet', dashed: true },
  { color: 'info', dashed: true },
];

const CODEC = jsonCodec<ComparedLine[]>((value) => {
  if (!Array.isArray(value)) return undefined;
  const lines = value.filter(
    (v): v is ComparedLine =>
      !!v && (v.kind === 'ticker' || v.kind === 'strategy') && typeof v.id === 'string' && !!v.id,
  );
  return lines.slice(0, MAX_COMPARED_LINES).map(({ kind, id }) => ({ kind, id }));
});

/** Each person has their own choice, on every return chart of this browser. */
export function compareStorageKey(userId: string): string {
  return `stonks.chart.compare.${userId}`;
}

/**
 * The added lines as chart series. Growth is drawn as a return in percent,
 * or with `money` as what the same money would be worth.
 */
export function compareLines(
  lines: readonly ReturnLineView[],
  money?: { start: number; currency: string | null | undefined },
): ChartSeries[] {
  return lines.map((line, i) => {
    const style = COMPARE_STYLES[i % COMPARE_STYLES.length];
    const base = {
      id: `with-${line.kind}-${line.id}`,
      label: line.name,
      kind: 'line' as const,
      color: style.color,
      dashed: style.dashed,
    };
    return money
      ? {
          ...base,
          format: 'money' as const,
          currency: money.currency,
          points: line.points.map((p) => ({ time: p.day, value: p.growth * money.start })),
        }
      : {
          ...base,
          format: 'percent' as const,
          points: line.points.map((p) => ({ time: p.day, value: p.growth - 1 })),
        };
  });
}

const REASONS: Record<MissingLineView['reason'], string> = {
  unknown: msg('{name} is not there any more.'),
  no_values: msg('{name} has no values in these dates.'),
  starts_later: msg(
    '{name} starts on {day}, after this chart does, so it cannot be compared fairly.',
  ),
};

/** Why a chosen line is not on the chart, in one sentence. */
export function missingWords(line: MissingLineView): string {
  return t(REASONS[line.reason], { name: line.name, day: formatDate(line.first_day) });
}

/**
 * "Compare with" under a return chart: up to four tickers or strategies over
 * exactly the chart's own dates (REQ-LEAD-GAP-8). The parent draws what
 * `linesChange` sends. One with no value on the first day is named with the
 * reason, never drawn from a later start. The choice is kept per person in
 * this browser.
 */
@Component({
  selector: 'app-compare-with',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TickerInput, ErrorState, TranslatePipe],
  template: `
    <details class="compare" [open]="open()" (toggle)="open.set($any($event.target).open)">
      <summary>
        {{ 'Compare with' | t }}
        @if (picked().length) {
          <span class="num count">{{ picked().length }}</span>
        }
      </summary>
      @if (open()) {
        <div class="body">
          <p class="hint">
            {{
              'Up to 4 tickers or strategies, over the same dates and from the same start. Your choice is remembered.'
                | t
            }}
          </p>
          <div class="pick">
            <app-ticker-input
              [label]="'Tickers' | t"
              [idPrefix]="idPrefix() + '-compare'"
              [tickers]="tickers()"
              [max]="room('ticker')"
              [allowSave]="false"
              (tickersChange)="setTickers($event)"
            />
            <div class="field">
              <label [for]="idPrefix() + '-compare-strategy'">{{ 'Strategies' | t }}</label>
              <select
                class="input"
                [id]="idPrefix() + '-compare-strategy'"
                [disabled]="full() || !choices().length"
                (change)="addStrategy($any($event.target))"
              >
                <option value="">{{ (full() ? '4 chosen' : 'Add a strategy') | t }}</option>
                @for (s of choices(); track s.id) {
                  <option [value]="s.id">{{ s.name }}</option>
                }
              </select>
              @if (strategies().length) {
                <ul class="chosen" [attr.aria-label]="'Strategies added' | t">
                  @for (id of strategies(); track id) {
                    <li>
                      <span class="name">{{ strategyName(id) }}</span>
                      <button
                        type="button"
                        class="btn btn-ghost btn-compact"
                        [attr.aria-label]="'Remove {name}' | t: { name: strategyName(id) }"
                        (click)="remove(id)"
                      >
                        {{ 'Remove' | t }}
                      </button>
                    </li>
                  }
                </ul>
              }
            </div>
          </div>
        </div>
      }
    </details>
    @if (found.error(); as err) {
      <app-error-state
        [title]="'Could not load the lines to compare' | t"
        [error]="err"
        (retry)="found.reload()"
      />
    } @else {
      @if (drawn().length) {
        <ul class="results" [attr.aria-label]="'Compared over the same dates' | t">
          @for (line of drawn(); track line.kind + line.id) {
            <li>
              <span class="name">{{ line.name }}</span>
              <span class="num">{{ pct(line.total_return) }}</span>
            </li>
          }
        </ul>
      }
      @for (m of missing(); track m.kind + m.id) {
        <p class="missing" role="status">{{ words(m) }}</p>
      }
    }
  `,
  styles: `
    :host {
      display: grid;
      gap: var(--space-2);
      min-width: 0;
    }
    summary {
      display: flex;
      align-items: center;
      gap: var(--space-2);
      width: fit-content;
      min-height: var(--touch-min);
      color: var(--accent);
      font-weight: var(--weight-label);
      cursor: pointer;
    }
    summary::before {
      content: '';
      width: 7px;
      height: 7px;
      margin-right: 2px;
      border-right: 2px solid currentColor;
      border-bottom: 2px solid currentColor;
      transform: rotate(-45deg);
      transition: transform var(--dur-fast) var(--ease-out);
    }
    details[open] > summary::before {
      transform: rotate(45deg);
    }
    summary::-webkit-details-marker {
      display: none;
    }
    .count {
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .body {
      display: grid;
      gap: var(--space-3);
      padding-bottom: var(--space-2);
    }
    .hint,
    .missing {
      max-width: var(--measure);
      margin: 0;
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .pick {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(min(100%, 260px), 1fr));
      gap: var(--space-4);
      align-items: start;
      max-width: 760px;
    }
    .chosen,
    .results {
      display: grid;
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .chosen li {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-2);
      min-width: 0;
    }
    .results {
      grid-template-columns: repeat(auto-fit, minmax(min(100%, 210px), 1fr));
      gap: 0 var(--space-5);
    }
    .results li {
      display: flex;
      justify-content: space-between;
      gap: var(--space-3);
      min-width: 0;
      padding-block: var(--space-2);
      border-bottom: 1px solid var(--rule);
    }
    .name {
      min-width: 0;
      overflow-wrap: anywhere;
    }
  `,
})
export class CompareWith {
  private readonly charts = inject(ChartsService);
  private readonly strategiesApi = inject(StrategiesService);
  private readonly session = inject(SessionService);

  /** The chart's own first and last day (`YYYY-MM-DD`). */
  readonly start = input.required<string>();
  readonly end = input.required<string>();
  /** The strategy the chart is about: it is on the chart already. */
  readonly own = input<string | null>(null);
  readonly idPrefix = input('chart');

  /** The lines to draw, in the order of the choice. */
  readonly linesChange = output<readonly ReturnLineView[]>();

  protected readonly open = signal(false);
  private readonly key = computed(() => compareStorageKey(this.session.me()?.user_id ?? 'none'));
  protected readonly picked = signal<readonly ComparedLine[]>([]);

  protected readonly tickers = computed(() => idsOf(this.picked(), 'ticker'));
  protected readonly strategies = computed(() => idsOf(this.picked(), 'strategy'));
  protected readonly full = computed(() => this.picked().length >= MAX_COMPARED_LINES);

  /** Read once the panel is open, or a stored choice needs a name. */
  private readonly catalog = resource({
    params: () => this.open() || this.strategies().length > 0 || undefined,
    loader: () => this.strategiesApi.list({ limit: 200 }),
  });
  protected readonly choices = computed(() => {
    const items = this.catalog.hasValue() ? this.catalog.value().items : [];
    return items
      .filter((s) => s.id !== this.own() && !this.strategies().includes(s.id))
      .map((s) => ({ id: s.id, name: nameOf(s) }))
      .sort((a, b) => a.name.localeCompare(b.name));
  });

  private readonly asked = computed(() =>
    this.picked().filter((l) => l.kind !== 'strategy' || l.id !== this.own()),
  );
  protected readonly found = resource({
    params: () =>
      this.asked().length > 0 && this.start() < this.end()
        ? { lines: this.asked(), start: this.start(), end: this.end() }
        : undefined,
    loader: ({ params }) => this.charts.returns(params.lines, params.start, params.end),
  });
  protected readonly drawn = computed<readonly ReturnLineView[]>(() => {
    if (!this.asked().length || !this.found.hasValue()) return [];
    const lines = this.found.value().lines;
    return this.asked().flatMap((a) => lines.filter((l) => l.kind === a.kind && l.id === a.id));
  });
  protected readonly missing = computed<readonly MissingLineView[]>(() =>
    this.asked().length && this.found.hasValue() ? this.found.value().missing : [],
  );
  protected readonly words = missingWords;

  constructor() {
    effect(() => this.picked.set(readStored(this.key(), CODEC, [])));
    effect(() => this.linesChange.emit(this.drawn()));
  }

  /** How many more of one kind fit beside the others. */
  protected room(kind: ComparedLine['kind']): number {
    return MAX_COMPARED_LINES - this.picked().filter((l) => l.kind !== kind).length;
  }

  protected setTickers(ids: readonly string[]): void {
    const keep = ids.slice(0, this.room('ticker'));
    if (keep.join() === this.tickers().join()) return;
    this.choose([
      ...keep.map((id) => ({ kind: 'ticker' as const, id })),
      ...this.picked().filter((l) => l.kind === 'strategy'),
    ]);
  }

  protected addStrategy(select: HTMLSelectElement): void {
    const id = select.value;
    select.value = '';
    if (id && !this.full()) this.choose([...this.picked(), { kind: 'strategy', id }]);
  }

  protected remove(id: string): void {
    this.choose(this.picked().filter((l) => l.kind !== 'strategy' || l.id !== id));
  }

  protected strategyName(id: string): string {
    const items = this.catalog.hasValue() ? this.catalog.value().items : [];
    const found = items.find((s) => s.id === id);
    return found ? nameOf(found) : strategyDisplayName(id);
  }

  protected pct(value: number): string {
    return formatPercent(value, { signed: true });
  }

  private choose(lines: readonly ComparedLine[]): void {
    this.picked.set(lines);
    writeStored(this.key(), [...lines], CODEC, 'local', { removeWhen: (v) => v.length === 0 });
  }
}

function nameOf(s: Pick<StrategySummary, 'id' | 'name' | 'starter'>): string {
  return strategyDisplayName(s.id, { starter: s.starter, name: s.name });
}

function idsOf(lines: readonly ComparedLine[], kind: ComparedLine['kind']): string[] {
  return lines.filter((l) => l.kind === kind).map((l) => l.id);
}
