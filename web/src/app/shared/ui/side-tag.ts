import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import { t } from '../../core/i18n/translate';

/**
 * The order side as an 18px tag: a solid green "B" for a buy, an outlined
 * red "S" for a sell. Fill versus outline and the letter carry the meaning,
 * never colour alone; screen readers hear "Buy" or "Sell". With `even` both
 * sides look the same apart from the letter.
 *
 *   <app-side-tag [side]="order.side" />
 */
@Component({
  selector: 'app-side-tag',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<span
    class="tag"
    [attr.data-side]="kind()"
    [attr.data-even]="even() ? '' : null"
    [attr.title]="word()"
    ><span aria-hidden="true">{{ letter() }}</span
    ><span class="visually-hidden">{{ word() }}</span></span
  >`,
  styles: `
    :host {
      display: inline-flex;
      vertical-align: middle;
    }
    .tag {
      display: inline-grid;
      place-items: center;
      box-sizing: border-box;
      width: 18px;
      height: 18px;
      border: 1.5px solid transparent;
      border-radius: var(--r-tag);
      font-family: var(--font-mono);
      font-size: var(--text-2xs);
      font-weight: 700;
      line-height: 1;
    }
    /* Buy: solid. Sell: outlined. The shape differs, not only the hue. */
    .tag[data-side='buy'] {
      border-color: var(--up-fill);
      background: var(--up-fill);
      color: var(--on-up);
    }
    .tag[data-side='sell'] {
      border-color: var(--down);
      background: transparent;
      color: var(--down);
    }
    /* Even: buy and sell carry the same weight, told apart by the letter and the
       word only, where a stronger buy would nudge (the chat's draft card). */
    .tag[data-even] {
      border-color: var(--rule-control);
      background: transparent;
      color: var(--ink);
    }
    .tag[data-side='other'] {
      border: 1px dashed var(--rule-control);
      color: var(--ink-2);
    }
  `,
})
export class SideTag {
  /** `buy` / `sell` (any case); anything else shows its first letter. */
  readonly side = input.required<string | null | undefined>();
  /** Same outline and ink for buy and sell (CHAT-GENUI-18). */
  readonly even = input(false);

  protected readonly kind = computed(() => {
    const s = (this.side() ?? '').toLowerCase();
    return s === 'buy' || s === 'sell' ? s : 'other';
  });
  protected readonly letter = computed(() => {
    const k = this.kind();
    if (k === 'buy') return 'B';
    if (k === 'sell') return 'S';
    return (this.side() ?? '?').charAt(0).toUpperCase() || '?';
  });
  protected readonly word = computed(() => {
    const k = this.kind();
    if (k === 'buy') return t('Buy');
    if (k === 'sell') return t('Sell');
    return this.side() ?? t('Unknown side');
  });
}
