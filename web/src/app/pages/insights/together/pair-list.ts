import { ChangeDetectionStrategy, Component, computed, input, signal } from '@angular/core';

import type { PairLikeness, TogetherView } from '../../../api/models';
import { formatPercent } from '../../../core/format/format';
import { msg, t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { Segmented, type SegmentOption } from '../../../shared/ui/segmented';
import { AlikeLine } from './alike-line';
import { alikeText, pairWord } from './together-model';

type End = 'closest' | 'farthest';

const ENDS: readonly SegmentOption<End>[] = [
  { value: 'closest', label: msg('Most alike') },
  { value: 'farthest', label: msg('Least alike') },
];

/** "0.78 to 0.86 is likely": the range these days allow. */
export function rangeText(pair: PairLikeness): string {
  return t('{low} to {high} is likely', { low: alikeText(pair.low), high: alikeText(pair.high) });
}

/** "7% is the same companies", null when no fund in the pair has a list. */
export function sameText(pair: Pick<PairLikeness, 'same_companies'>): string | null {
  return pair.same_companies == null || pair.same_companies < 0.005
    ? null
    : t('{share} is the same companies', {
        share: formatPercent(pair.same_companies, { digits: 0 }),
      });
}

/**
 * The closest and the least alike pairs (REQ-BOOKS-TOG-8): beside the grid on
 * a wide screen, and in its place on a phone.
 */
@Component({
  selector: 'app-pair-list',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Segmented, AlikeLine, TranslatePipe],
  template: `
    <app-segmented [label]="'Which pairs' | t" [options]="ends" [(value)]="end" />
    <ol [attr.aria-label]="(end() === 'closest' ? 'Most alike' : 'Least alike') | t">
      @for (p of pairs(); track p.a + p.b) {
        <li>
          <span class="names"
            ><span class="ticker">{{ p.a }}</span> {{ 'and' | t }}
            <span class="ticker">{{ p.b }}</span></span
          >
          <span class="num figure">{{ text(p.alike) }}</span>
          <app-alike-line [pair]="p" />
          <span class="sub"
            ><span>{{ word(p) }}</span>
            <span class="num-text">{{ range(p) }}</span>
            @if (same(p); as s) {
              <span class="num-text">{{ s }}</span>
            }
          </span>
        </li>
      }
    </ol>
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    ol {
      margin: var(--space-2) 0 0;
      padding: 0;
      list-style: none;
    }
    li {
      display: grid;
      grid-template-columns: minmax(0, 1fr) auto;
      align-items: baseline;
      gap: 2px var(--space-3);
      padding: var(--space-3) 0;
      border-bottom: 1px solid var(--rule);
      font-size: var(--text-md);
    }
    .names {
      overflow-wrap: anywhere;
    }
    .figure {
      font-weight: var(--weight-semibold);
    }
    app-alike-line,
    .sub {
      grid-column: 1 / -1;
    }
    .sub {
      display: flex;
      flex-wrap: wrap;
      gap: 0 var(--space-3);
      color: var(--muted);
      font-size: var(--text-sm);
    }
  `,
})
export class PairList {
  readonly view = input.required<TogetherView>();
  protected readonly ends = ENDS;
  protected readonly end = signal<End>('closest');
  protected readonly pairs = computed(() => this.view()[this.end()].slice(0, 6));
  protected readonly text = alikeText;
  protected readonly word = pairWord;
  protected readonly range = rangeText;
  protected readonly same = sameText;
}
