import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  computed,
  inject,
  input,
  linkedSignal,
} from '@angular/core';

import type { PairLikeness, TogetherView } from '../../../api/models';
import { t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { AlikeLine } from './alike-line';
import { rangeText, sameText } from './pair-list';
import { alikeText, gridRows, pairWord } from './together-model';

/**
 * How alike every two holdings moved (REQ-BOOKS-TOG-3): a triangle whose
 * steps are the names, those that move alike side by side, with an ink
 * outline round each group that acts like one. Each cell has its figure, so
 * the tint is never the only sign, and violet marks opposite ways. Point at,
 * focus or tap a cell to read its range above. The arrow keys move in it.
 */
@Component({
  selector: 'app-alike-grid',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [AlikeLine, TranslatePipe],
  template: `
    @if (open(); as p) {
      <div class="readout">
        <p class="names">
          <span class="ticker">{{ p.a }}</span> {{ 'and' | t }}
          <span class="ticker">{{ p.b }}</span>
        </p>
        <p class="num figure">{{ text(p.alike) }}</p>
        <div class="line">
          <app-alike-line [pair]="p" />
          <p class="ends" aria-hidden="true">
            <span>{{ 'Opposite' | t }}</span><span>{{ 'Unrelated' | t }}</span
            ><span>{{ 'The same' | t }}</span>
          </p>
        </div>
        <p class="say">
          {{ word(p) }}, <span class="num-text">{{ range(p) }}.</span>
          @if (same(p); as s) {
            <span class="num-text">{{ s }}.</span>
          }
        </p>
      </div>
    }
    <div class="scroll">
      <table role="grid" [attr.aria-label]="'How alike each two move' | t">
        <thead class="visually-hidden">
          <tr>
            <th scope="col">{{ 'Holding' | t }}</th>
            @for (r of rows(); track r.ticker) {
              <th scope="col">{{ r.ticker }}</th>
            }
          </tr>
        </thead>
        <tbody>
          @for (r of rows(); track r.ticker; let i = $index) {
            <tr>
              <th scope="row" class="visually-hidden">{{ r.ticker }}</th>
              @for (c of r.cells; track $index; let j = $index) {
                <td
                  role="gridcell"
                  class="cell num"
                  [class]="'s' + c.shade"
                  [class.opposite]="c.opposite"
                  [class.g-left]="c.edges.includes('left')"
                  [class.g-bottom]="c.edges.includes('bottom')"
                  [class.on]="c.pair === open()"
                  [attr.data-at]="i + ':' + j"
                  [attr.aria-selected]="c.pair === open()"
                  [attr.aria-label]="label(c.pair)"
                  [tabIndex]="c.pair === open() ? 0 : -1"
                  (mouseenter)="open.set(c.pair)"
                  (focus)="open.set(c.pair)"
                  (click)="open.set(c.pair)"
                  (keydown)="onKey($event, i, j)"
                >
                  {{ text(c.pair.alike) }}
                </td>
              }
              <td
                class="step"
                aria-hidden="true"
                [class.g-left]="r.edges.includes('left')"
                [class.g-bottom]="r.edges.includes('bottom')"
                [class.lit]="lit(r.ticker)"
              >
                <span class="ticker">{{ r.ticker }}</span>
              </td>
            </tr>
          }
        </tbody>
      </table>
    </div>
  `,
  styles: `
    @use 'breakpoints' as bp;

    :host {
      display: block;
      min-width: 0;
    }
    .readout {
      display: grid;
      grid-template-columns: auto auto minmax(10rem, 1fr);
      align-items: center;
      gap: var(--space-1) var(--space-5);
      min-height: 5.5rem;
      padding-bottom: var(--space-4);
    }
    .readout .figure {
      font-size: var(--text-stat);
      font-weight: var(--weight-semibold);
      letter-spacing: -0.03em;
    }
    .names {
      min-width: 11rem;
    }
    .say {
      grid-column: 1 / -1;
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .ends {
      display: flex;
      justify-content: space-between;
      color: var(--muted);
      font-size: var(--text-2xs);
    }
    .scroll {
      max-width: 100%;
      overflow-x: auto;
      /* Room for the focus ring. */
      padding: 3px;
      margin: -3px;
    }
    table {
      border-collapse: collapse;
      /* The last name stands past the last column. */
      margin-right: 3rem;
    }
    .cell {
      width: 48px;
      min-width: 48px;
      height: 34px;
      padding: 0;
      border: 1px solid var(--bg);
      font-size: var(--text-xs);
      text-align: center;
      cursor: default;
      --tint: var(--ink);
    }
    .cell.opposite {
      --tint: var(--chart-violet);
    }
    .s0 {
      background: color-mix(in srgb, var(--tint) 4%, var(--bg));
      color: var(--ink-2);
    }
    .s1 {
      background: color-mix(in srgb, var(--tint) 11%, var(--bg));
      color: var(--ink);
    }
    .s2 {
      background: color-mix(in srgb, var(--tint) 21%, var(--bg));
      color: var(--ink);
    }
    .s3 {
      background: color-mix(in srgb, var(--tint) 34%, var(--bg));
      color: var(--ink);
    }
    .s4 {
      background: color-mix(in srgb, var(--tint) 80%, var(--bg));
      color: var(--bg);
    }
    .cell.on {
      outline: 2px solid var(--accent);
      outline-offset: -2px;
    }
    .cell:focus-visible {
      outline: 3px solid var(--accent);
      outline-offset: -2px;
    }
    /* The step: where a name's row ends and its column starts. */
    .step {
      position: relative;
      width: 48px;
      min-width: 48px;
      height: 34px;
      padding: 0;
    }
    /* Out of the flow, so a long name never widens its column. */
    .step .ticker {
      position: absolute;
      inset: 0 auto 0 var(--space-2);
      display: flex;
      align-items: center;
      font-size: var(--text-xs);
      white-space: nowrap;
    }
    @include bp.coarse {
      .cell,
      .step {
        height: var(--touch-min);
      }
    }
    .step.lit .ticker {
      color: var(--accent);
    }
    /* The outline of a group that acts like one: a stair along the names. */
    .g-left {
      border-left: 2px solid var(--ink);
    }
    .g-bottom {
      border-bottom: 2px solid var(--ink);
    }
  `,
})
export class AlikeGrid {
  readonly view = input.required<TogetherView>();
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  protected readonly rows = computed(() => gridRows(this.view()));
  /** The pair being read: the closest one until another is picked. */
  protected readonly open = linkedSignal<PairLikeness | null>(() => {
    const cells = this.rows().flatMap((r) => r.cells.map((c) => c.pair));
    return cells.reduce<PairLikeness | null>(
      (best, p) => (best && best.alike >= p.alike ? best : p),
      null,
    );
  });

  protected readonly text = alikeText;
  protected readonly word = pairWord;
  protected readonly range = rangeText;
  protected readonly same = sameText;

  protected lit(ticker: string): boolean {
    const p = this.open();
    return p?.a === ticker || p?.b === ticker;
  }

  protected label(p: PairLikeness): string {
    return t('{a} and {b}: {alike}, {word}', {
      a: p.a,
      b: p.b,
      alike: alikeText(p.alike),
      word: pairWord(p),
    });
  }

  protected onKey(event: KeyboardEvent, i: number, j: number): void {
    const last = this.rows().length - 1;
    const to: Record<string, [number, number]> = {
      ArrowUp: [i - 1, j],
      ArrowDown: [i + 1, j],
      ArrowLeft: [i, j - 1],
      ArrowRight: [i, j + 1],
      Home: [i, 0],
      End: [i, i - 1],
    };
    const [row, col] = to[event.key] ?? [-1, -1];
    if (row < 1 || row > last || col < 0 || col >= row) return;
    event.preventDefault();
    this.host.nativeElement.querySelector<HTMLElement>(`[data-at="${row}:${col}"]`)?.focus();
  }
}
