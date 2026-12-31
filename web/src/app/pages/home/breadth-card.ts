import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  InjectionToken,
  computed,
  effect,
  inject,
  resource,
} from '@angular/core';

import { MarketService } from '../../api/market.service';
import type { BreadthView } from '../../api/models';
import { formatDate, formatNumber, formatPercent } from '../../core/format/format';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { serverText } from '../../core/i18n/server-text';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

type Breadth = NonNullable<BreadthView['breadth']>;

/** How often the card asks again while breadth is being measured. */
export const BREADTH_POLL_MS = new InjectionToken<number>('BREADTH_POLL_MS', {
  factory: () => 3_000,
});

/** "5 min", "2 h", "3 days": the age of the figures on screen. */
export function ageText(seconds: number): string {
  if (seconds < 3600) return t('{n} min', { n: Math.max(1, Math.round(seconds / 60)) });
  if (seconds < 86_400) return t('{h} h', { h: Math.round(seconds / 3600) });
  const days = Math.round(seconds / 86_400);
  return days === 1 ? t('{n} day', { n: days }) : t('{n} days', { n: days });
}

/** "60% (300 of 500)", or why there is no share yet (screen readers, exports). */
export function aboveText(a: Breadth['above_50']): string {
  if (a.pct === null || a.pct === undefined) return t('Not enough history');
  return t('{pct} ({count} of {total})', {
    pct: formatPercent(a.pct, { digits: 0 }),
    count: formatNumber(a.count),
    total: formatNumber(a.eligible),
  });
}

/**
 * How many stocks take part in the market's move (roadmap 23.14): rises and
 * falls, the share above the 50 and 200 day averages, new one year highs and
 * lows, and heavy selling days on the index. Today shows the split bar of
 * rises against falls and one plain sentence; the four figures and the
 * other sentences wait behind Details (F43). Display only: nothing trades.
 *
 * The server answers within a second (P49): the last value with its age,
 * "computing" while the first value is measured, or "failed" with the
 * reason. The card says which, asks again every few seconds while a
 * measurement runs, and offers a retry on a failure, never an endless
 * skeleton.
 */
@Component({
  selector: 'app-breadth-card',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, LoadingState, ErrorState],
  template: `
    <!-- Built in the update pass, so the translated heading is never empty:
         Today defers this card, and a deferred view fills its text a tick
         after it is created (axe empty-heading, REQ-QUAL-I18N-9). -->
    @if (shown) {
      <section class="page-section" aria-labelledby="home-breadth">
        <header class="section-head">
          <h2 id="home-breadth">{{ 'Market breadth' | t }}</h2>
          @if (asOf(); as day) {
            <span class="as-of num-text">{{ day }}</span>
          }
        </header>
        @if (breadth.error(); as err) {
          <div class="section-body">
            <app-error-state
              [title]="'Could not load breadth' | t"
              [error]="err"
              (retry)="breadth.reload()"
            />
          </div>
        } @else if (!breadth.hasValue()) {
          <div class="section-body">
            <app-loading-state [label]="'Loading market breadth' | t" [rows]="3" />
          </div>
        } @else if (view()?.status === 'failed') {
          <div class="section-body">
            <app-error-state
              [title]="'Could not measure breadth' | t"
              [error]="failure()"
              (retry)="breadth.reload()"
            />
          </div>
        } @else if (view()?.status === 'computing') {
          <div class="section-body measuring">
            <p class="measuring-text" role="status">{{ measuring() }}</p>
            <app-loading-state [label]="'Measuring market breadth' | t" [rows]="2" />
          </div>
        } @else if (b(); as v) {
          <div class="section-body body">
            @if (v.as_of) {
              <div class="split" role="img" [attr.aria-label]="upDown()">
                <span class="bar up" [style.flex-grow]="v.advancers || 0.0001"></span>
                <span class="bar down" [style.flex-grow]="v.decliners || 0.0001"></span>
              </div>
              <p class="split-labels num-text" aria-hidden="true">
                <span class="gain">{{ upWord() }}</span>
                <span class="loss">{{ downWord() }}</span>
              </p>
            }
            <!-- One plain sentence; the figures wait behind Details (F43). -->
            @if (v.lines[0]; as lead) {
              <p class="lead-line">{{ words(lead.text) }}</p>
            }
            @if (v.as_of || v.lines.length > 1) {
              <details class="more">
                <summary>
                  <span class="disclosure-chev" aria-hidden="true"></span>{{ 'Details' | t }}
                </summary>
                @if (v.as_of) {
                  <dl class="figures">
                    <div>
                      <dt>{{ 'Above their 50 day average' | t }}</dt>
                      <dd>
                        <span class="stat-figure">{{ pct(v.above_50) }}</span>
                        <span class="of">{{ ofText(v.above_50) }}</span>
                      </dd>
                    </div>
                    <div>
                      <dt>{{ 'Above their 200 day average' | t }}</dt>
                      <dd>
                        <span class="stat-figure">{{ pct(v.above_200) }}</span>
                        <span class="of">{{ ofText(v.above_200) }}</span>
                      </dd>
                    </div>
                    <div>
                      <dt>{{ 'At a one year high or low' | t }}</dt>
                      <dd>
                        <span class="visually-hidden">{{ highsLows() }}</span>
                        <span aria-hidden="true">
                          <span class="stat-figure">{{ v.new_highs }}</span>
                          <span class="of">{{ 'highs' | t }}</span>
                          <span class="stat-figure">{{ v.new_lows }}</span>
                          <span class="of">{{ 'lows' | t }}</span>
                        </span>
                      </dd>
                    </div>
                    @if (v.distribution_days !== null && v.distribution_days !== undefined) {
                      <div>
                        <dt>{{ 'Heavy selling days' | t }}</dt>
                        <dd>
                          <span class="stat-figure">{{ v.distribution_days }}</span>
                          <span class="of">{{
                            'in {n} sessions' | t: { n: v.distribution_window }
                          }}</span>
                          <span class="meaning">{{ distributionMeaning() }}</span>
                        </dd>
                      </div>
                    }
                  </dl>
                }
                @if (v.lines.length > 1) {
                  <ul class="lines" [attr.aria-label]="'What the numbers mean' | t">
                    @for (line of v.lines.slice(1); track line.key) {
                      <li [class]="'line ' + line.tone">{{ words(line.text) }}</li>
                    }
                  </ul>
                }
              </details>
            }
            <p class="hint">
              {{
                'Measured over {universe}. For context only, nothing trades on it.'
                  | t: { universe: universe() }
              }}
              @if (updating(); as note) {
                <span class="updating" role="status">{{ note }}</span>
              }
            </p>
          </div>
        }
      </section>
    }
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    .as-of {
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .body {
      display: grid;
      gap: var(--space-4);
    }
    /* Rises against falls: an 8px split bar with a 4px gap. */
    .split {
      display: flex;
      gap: 4px;
      height: 8px;
    }
    .bar {
      flex-basis: 0;
      min-width: 2px;
      border-radius: 2px;
    }
    .bar.up {
      background: var(--up);
    }
    .bar.down {
      background: var(--down);
    }
    .split-labels {
      display: flex;
      justify-content: space-between;
      margin-top: calc(var(--space-2) * -1);
      font-size: var(--text-xs);
    }
    .lead-line {
      font-size: var(--text-md);
    }
    .more summary {
      display: inline-flex;
      align-items: center;
      gap: var(--space-1);
      min-height: var(--touch-min);
      color: var(--ink-2);
      font-size: var(--text-sm);
      cursor: pointer;
      list-style: none;
    }
    .more summary::-webkit-details-marker {
      display: none;
    }
    .more[open] .lines {
      margin-top: var(--space-3);
    }
    /* The four figures: a 2x2 grid on hairlines. */
    .figures {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 0 var(--space-5);
      margin: 0;
    }
    .figures > div {
      padding: var(--space-3) 0;
      border-top: 1px solid var(--rule);
    }
    dt {
      color: var(--muted);
      font-size: var(--text-xs);
    }
    dd {
      margin: 2px 0 0;
    }
    .of {
      margin: 0 var(--space-2) 0 var(--space-1);
      color: var(--muted);
      font-size: var(--text-xs);
      font-variant-numeric: tabular-nums;
    }
    .meaning {
      display: block;
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .lines {
      display: grid;
      gap: var(--space-1);
      margin: 0;
      padding: 0;
      list-style: none;
      color: var(--ink);
      font-size: var(--text-md);
    }
    .hint {
      color: var(--muted);
      font-size: var(--text-sm);
    }
    .measuring {
      display: grid;
      gap: var(--space-3);
    }
    .measuring-text {
      color: var(--ink-2);
      font-size: var(--text-md);
    }
  `,
})
export class BreadthCard {
  protected readonly shown = true;
  private readonly api = inject(MarketService);
  private readonly pollMs = inject(BREADTH_POLL_MS);
  protected readonly words = serverText;
  protected readonly breadth = resource({ loader: () => this.api.breadth() });

  protected readonly view = computed(() => (this.breadth.hasValue() ? this.breadth.value() : null));
  protected readonly b = computed(() => this.view()?.breadth ?? null);
  protected readonly universe = computed(() =>
    // The lake is our word for the data store: say what it means (FR-18).
    serverText(this.view()?.universe ?? '').replace(/\bin the lake\b/i, t('Stonks tracks')),
  );
  /** "Measuring breadth. The first run takes about 20 s (8 s so far)." */
  protected readonly measuring = computed(() => {
    const v = this.view();
    const about = Math.max(1, Math.round(v?.expected_seconds ?? 0));
    const ran = v?.running_seconds;
    return ran != null && ran >= 1
      ? t('Measuring breadth. The first run takes about {about} s ({ran} s so far).', {
          about,
          ran: Math.round(ran),
        })
      : t('Measuring breadth. The first run takes about {about} s.', { about });
  });
  /** A failed measurement, as an error for the error state. */
  protected readonly failure = computed(
    () => new Error(this.view()?.error || t('Breadth could not be measured.')),
  );
  /** "Updating now, these figures are 2 h old." while a newer value is measured. */
  protected readonly updating = computed(() => {
    const v = this.view();
    if (!v?.refreshing) return '';
    const age = v.age_seconds;
    return age != null && age >= 60
      ? t('Updating now, these figures are {age} old.', { age: ageText(age) })
      : t('Updating now.');
  });

  constructor() {
    // Ask again while a measurement runs: each answer comes within a second.
    let timer: ReturnType<typeof setTimeout> | undefined;
    effect(() => {
      const v = this.view();
      clearTimeout(timer);
      if (v && (v.status === 'computing' || v.refreshing)) {
        timer = setTimeout(() => this.breadth.reload(), this.pollMs);
      }
    });
    inject(DestroyRef).onDestroy(() => clearTimeout(timer));
  }
  /** What a distribution day is, in place of a bare term (FR-18). */
  protected readonly distributionMeaning = computed(() => {
    const index = this.indexName();
    return index
      ? t('Down days on heavy volume on {index}', { index })
      : t('Down days on heavy volume');
  });
  protected readonly asOf = computed(() => {
    const day = this.b()?.as_of;
    return day ? t('Close of {day}', { day: formatDate(day) }) : null;
  });
  /** "60%", or a dash when no stock has the average yet. */
  protected pct(a: Breadth['above_50']): string {
    return a.pct == null ? '–' : formatPercent(a.pct, { digits: 0 });
  }
  /** "300 of 500", or why there is no share yet. */
  protected ofText(a: Breadth['above_50']): string {
    return a.pct == null
      ? t('Not enough history')
      : t('{count} of {total}', { count: formatNumber(a.count), total: formatNumber(a.eligible) });
  }
  protected readonly upWord = computed(() =>
    t('{n} up', { n: formatNumber(this.b()?.advancers ?? 0) }),
  );
  protected readonly downWord = computed(() =>
    t('{n} down', { n: formatNumber(this.b()?.decliners ?? 0) }),
  );
  protected readonly upDown = computed(() => {
    const v = this.b();
    return v
      ? t('{up} up, {down} down', {
          up: formatNumber(v.advancers),
          down: formatNumber(v.decliners),
        })
      : '';
  });
  protected readonly highsLows = computed(() => {
    const v = this.b();
    return v
      ? t('{highs} highs, {lows} lows', {
          highs: formatNumber(v.new_highs),
          lows: formatNumber(v.new_lows),
        })
      : '';
  });
  protected readonly indexName = computed(() => (this.b()?.index ?? '').split('.')[0]);
}
