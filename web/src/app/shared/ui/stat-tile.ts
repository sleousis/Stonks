import {
  ChangeDetectionStrategy,
  Component,
  booleanAttribute,
  computed,
  input,
} from '@angular/core';

import { splitMoney } from '../../core/format/format';
import { countUp } from './count-up';
import { FlapFigure } from './flap-figure';
import { HelpTip } from './help-tip';
import { ValueText, isMissingText } from './value-text';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

export type StatTone = 'gain' | 'loss' | '';

/**
 * One figure in a summary strip. Format the value before passing it in (money/pct pipes).
 * Metric labels found in the glossary ("Sharpe", "Max drawdown") get a help
 * tip automatically; pass `help` to name the glossary term explicitly, or
 * `[help]="false"` to hide it.
 *
 *   <app-stat-tile label="Cash" [value]="p.cash | money: { currency: p.currency }" [detail]="cashShare() | pct" />
 *
 * The page's headline figure is `featured`: split-flap board cells
 * (`app-flap-figure`) in the condensed figure face, in brass when `live`
 * (real money), flipping the characters that change. A plain tile with
 * `amount` and `format` counts up to the figure instead.
 *
 * A value made of words (a strategy name, a date) wraps instead of running
 * off a narrow cell (UX-27) and is set in the sans, so a phrase like
 * "Too early to tell" does not shout. A figure shrinks first and wraps only
 * when it is still wider than its cell, so nothing is cut.
 *
 * A tile is a cell of a summary strip: put tiles in `.summary-strip` (or
 * the older `.stat-strip`), which draws the 2px ink rule on top and the 1px
 * rules between cells. `bare` is kept for older pages and changes nothing.
 *
 *   <div class="summary-strip"><app-stat-tile label="Cash" [value]="cash" /> ...</div>
 *
 *   <app-stat-tile label="Value" featured [live]="isLive()" [amount]="total" [format]="money" />
 *
 * A tile whose detail comes with its figure takes a `sample` of that line:
 * it holds the room while loading, so the page under it does not jump.
 */
@Component({
  selector: 'app-stat-tile',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, FlapFigure, HelpTip, ValueText],
  host: {
    class: 'stat-tile',
    '[class.featured]': 'featured()',
    '[class.live]': 'live()',
    '[class.text]': 'isText()',
    '[class.bare]': 'bare()',
  },
  template: `
    <p class="label">
      {{ label() | t }}
      @if (helpTerm(); as term) {
        <app-help-tip [term]="term" />
      }
    </p>
    @if (loading()) {
      <div class="figure-line" aria-hidden="true">
        <p class="value skeleton">&nbsp;</p>
        @if (sample(); as line) {
          <p class="detail sample">{{ line }}</p>
        }
      </div>
      <span class="visually-hidden">{{ 'Loading {name}' | t: { name: label() | t } }}</span>
    } @else {
      <div class="figure-line">
        @if (board()) {
          <p class="value">
            <app-flap-figure [value]="fw()" [minor]="fc()" [label]="finalText()" />
          </p>
        } @else if (counting()) {
          <p class="value" aria-hidden="true">
            <span [textContent]="sw()"></span><span class="minor" [textContent]="sc()"></span>
          </p>
          <span class="visually-hidden">{{ finalText() }}</span>
        } @else if (empty()) {
          <!-- The one empty mark (F115): a dash, read out as Not available. -->
          <p class="value"><app-value [text]="null" /></p>
        } @else {
          <p class="value">
            <span [textContent]="fw()"></span><span class="minor" [textContent]="fc()"></span>
          </p>
        }
        @if (detail()) {
          <p class="detail" [class]="detailTone()">{{ detail() | t }}</p>
        }
      </div>
    }
  `,
  styles: `
    @use 'breakpoints' as bp;
    /* A cell of a summary strip: no box. The strip draws the 2px ink rule
       and the 1px rules between cells. */
    :host {
      display: block;
      min-width: 0;
      container-type: inline-size;
      padding: var(--space-4) var(--space-5);
    }
    :host(:first-child) {
      padding-left: 0;
    }
    @include bp.phone {
      :host {
        padding: var(--space-3) var(--space-4);
      }
      :host(:nth-child(odd)) {
        padding-left: 0;
      }
    }
    .label {
      color: var(--muted);
      font-size: var(--text-xs);
      font-weight: var(--weight-medium);
    }
    .label app-help-tip {
      margin-left: 2px;
    }
    .figure-line {
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      gap: 0 var(--space-2);
      margin-top: var(--space-1);
    }
    .value {
      /* Shrinks on narrow cells before a figure breaks across lines. */
      font-family: var(--font-mono);
      font-size: clamp(var(--text-control), 13cqi, var(--text-stat));
      font-weight: var(--weight-semibold);
      font-variant-numeric: tabular-nums slashed-zero;
      letter-spacing: -0.03em;
      line-height: 1.25;
      min-width: 0;
      overflow-wrap: anywhere;
    }
    /* The headline figure: split-flap board cells in the condensed figure
       face, like Today. Cells are wider than glyphs, so it shrinks sooner. */
    :host(.featured) .value {
      font-family: var(--font-figure);
      font-size: clamp(var(--text-stat), 11cqi, var(--text-figure));
      font-weight: 600;
      font-variant-numeric: tabular-nums lining-nums;
      font-synthesis: none;
      letter-spacing: var(--tracking-figure-condensed);
      line-height: 1.08;
    }
    /* As tall as the line of board cells that replaces it: the currency
       label hangs from the top of the cells and lifts them. */
    :host(.featured) .skeleton {
      height: 1.65em;
    }
    /* Cents are smaller in the same ink, so brass stays brass. */
    .minor {
      font-size: max(var(--text-2xs), 0.6em);
    }
    .minor:empty {
      display: none;
    }
    /* Real money: the figure turns brass. */
    :host(.live) .value {
      color: var(--brass);
    }
    /* Words, not a figure: the sans, quieter. */
    :host(.text) .value {
      font-family: var(--font-sans);
      font-size: var(--text-lead);
      font-weight: var(--weight-semibold);
      font-variant-numeric: tabular-nums;
      letter-spacing: normal;
    }
    .detail {
      color: var(--muted);
      font-size: var(--text-sm);
      font-variant-numeric: tabular-nums;
      white-space: normal;
    }
    .detail.gain {
      color: var(--up);
    }
    .detail.loss {
      color: var(--down);
    }
    .sample {
      visibility: hidden;
    }
    .skeleton {
      width: 60%;
      border-radius: var(--r-tag);
      background: var(--sunk);
    }
  `,
})
export class StatTile {
  readonly label = input.required<string>();
  readonly value = input<string | null>(null);
  readonly detail = input<string | null>(null);
  readonly detailTone = input<StatTone>('');
  readonly loading = input(false);
  /** A typical detail line, never shown: it keeps the tile's height while loading. */
  readonly sample = input<string | null>(null);
  /** The page's headline figure: display face, larger, with a rule. One per page. */
  readonly featured = input(false, { transform: booleanAttribute });
  /** Real money: the headline figure and its frame turn brass. */
  readonly live = input(false, { transform: booleanAttribute });
  /** Inside a panel: no box, a hairline at the start (see `.stat-strip`). */
  readonly bare = input(false, { transform: booleanAttribute });
  /** The raw number behind `value`; with `format`, the figure counts up to it. */
  readonly amount = input<number | null>(null);
  readonly format = input<((n: number) => string) | null>(null);
  /** Glossary key or label for the help tip; defaults to `label`, `false` hides it. */
  readonly help = input<string | false | null>(null);

  private readonly animated = countUp(() =>
    this.format() && !this.featured() ? this.amount() : null,
  );

  protected readonly counting = computed(() => this.format() !== null && this.amount() !== null);
  /** The featured figure on board cells; words stay words. */
  protected readonly board = computed(
    () => this.featured() && !this.isText() && !!this.finalText(),
  );
  /** Nothing to show: no value, the dash, or an old "n/a". */
  protected readonly empty = computed(() => !this.counting() && isMissingText(this.finalText()));
  protected readonly finalText = computed(() => {
    const fmt = this.format();
    const amount = this.amount();
    return fmt && amount !== null ? fmt(amount) : this.value();
  });
  protected readonly shown = computed(() => {
    const fmt = this.format();
    const n = this.animated();
    return fmt && n !== null ? fmt(n) : this.finalText();
  });

  /** Words, not a figure: two letters in a row ("Momentum 3fa9", "Sep 2",
   *  "1h ago", "5 of 5"). Words are set in Archivo with tabular figures;
   *  Martian Mono stays for figures. A leading currency code ("US$10,000",
   *  "CHF 3,400") is part of a figure. */
  protected readonly isText = computed(() => {
    const text = (this.finalText() ?? '').replace(/^[+\-−]?\s*[A-Z]{1,3}(?:\$|\s)(?=[\d.,])/u, '');
    return /\p{L}{2}/u.test(text);
  });

  /** A featured money figure splits off its cents; anything else stays whole. */
  protected split(text: string | null): [string, string] {
    const t = text ?? '';
    const money = /[^\d\s.,+\-−%]/u.test(t) && !t.endsWith('%');
    return this.featured() && !this.isText() && money ? splitMoney(t) : [t, ''];
  }

  private readonly shownParts = computed(() => this.split(this.shown()));
  private readonly finalParts = computed(() => this.split(this.finalText()));
  /** The figure while counting and at rest: whole part and muted cents. */
  protected readonly sw = computed(() => this.shownParts()[0]);
  protected readonly sc = computed(() => this.shownParts()[1]);
  protected readonly fw = computed(() => this.finalParts()[0]);
  protected readonly fc = computed(() => this.finalParts()[1]);

  protected readonly helpTerm = computed(() => {
    const help = this.help();
    return help === false ? null : (help ?? this.label());
  });
}
