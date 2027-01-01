import {
  ChangeDetectionStrategy,
  Component,
  booleanAttribute,
  computed,
  input,
} from '@angular/core';

import { formatPercent, toneClass } from '../../core/format/format';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { type StrategyFigures, earlyWords, figuresLabel, staleWords } from '../strategy-figures';
import { StatusPill } from './status-pill';
import { ValueText } from './value-text';
import { WholeFigures } from './whole-figures';

/**
 * The line under a strategy's figures: "Paper, Aug 1, 2026 to Sep 25, 2026",
 * a Stale tag with the reason when they are old, and "Figures unavailable"
 * when they could not be worked out (with the reason for admins).
 *
 *   <app-figures-note [figures]="sheet.figures" />
 */
@Component({
  selector: 'app-figures-note',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [StatusPill, TranslatePipe, WholeFigures],
  template: `
    @let f = figures();
    @if (f?.unavailable) {
      <app-status-pill status="warn" [label]="'Figures unavailable' | t" />
      @if (f?.unavailable_detail; as detail) {
        <span class="detail">{{ detail }}</span>
      }
    } @else {
      @if (label(); as l) {
        <app-whole-figures class="label" [text]="l" />
      }
      @if (stale(); as s) {
        <app-status-pill status="stale" [label]="s" />
      }
    }
  `,
  styles: `
    :host {
      display: inline-flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: inherit;
      gap: 2px var(--space-2);
      color: var(--muted);
      font-family: var(--font-sans);
      font-size: var(--text-xs);
      font-weight: var(--weight-regular);
      white-space: normal;
    }
    .detail {
      overflow-wrap: anywhere;
    }
  `,
})
export class FiguresNote {
  readonly figures = input.required<StrategyFigures | null | undefined>();
  protected readonly label = computed(() => figuresLabel(this.figures()));
  protected readonly stale = computed(() => staleWords(this.figures()));
}

/**
 * One strategy return, never without its label: the percent, or "Day 12 of
 * at least 63" while it is too early, with the source and period under it.
 *
 *   <app-strategy-return [value]="row.paper.total_return" [figures]="row.figures" />
 */
@Component({
  selector: 'app-strategy-return',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [FiguresNote, ValueText],
  host: { '[class.start]': 'start()' },
  template: `
    @if (!figures()?.unavailable) {
      @if (early(); as e) {
        <span class="early">{{ e }}</span>
      } @else if (text(); as v) {
        <span class="num" [class]="tone()">{{ v }}</span>
      } @else {
        <app-value [text]="null" />
      }
    }
    <app-figures-note [figures]="figures()" />
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: inline-grid;
      justify-items: end;
      justify-content: end;
      gap: 2px;
      min-width: 8rem;
      text-align: right;
    }
    :host(.start) {
      justify-items: start;
      justify-content: start;
      text-align: left;
    }
    .early {
      color: var(--ink-2);
      font-family: var(--font-sans);
      font-size: var(--text-sm);
      font-weight: var(--weight-medium);
      white-space: nowrap;
    }
    /* A phone row: leave the room to the name on the left. */
    @include bp.phone {
      :host {
        min-width: 0;
        max-width: 12rem;
      }
    }
  `,
})
export class StrategyReturn {
  readonly value = input.required<number | null | undefined>();
  readonly figures = input.required<StrategyFigures | null | undefined>();
  /** Line up at the start instead of the end. */
  readonly start = input(false, { transform: booleanAttribute });

  protected readonly early = computed(() => earlyWords(this.figures()));
  protected readonly tone = computed(() => toneClass(this.value()));
  protected readonly text = computed(() => {
    const v = this.value();
    return v == null ? null : formatPercent(v, { signed: true, digits: 2 });
  });
}
