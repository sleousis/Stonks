import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import type { PairLikeness } from '../../../api/models';

/**
 * A pair on the line from opposite (-1) to the same (1): a mark at its
 * likeness and a band over the range these days allow. Decoration beside the
 * figures, so screen readers skip it.
 */
@Component({
  selector: 'app-alike-line',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { 'aria-hidden': 'true' },
  template: `
    <span class="zero"></span>
    <span
      class="band"
      [class.opposite]="pair().alike < 0"
      [style.left.%]="low()"
      [style.width.%]="width()"
    ></span>
    <span class="mark" [style.left.%]="at()"></span>
  `,
  styles: `
    :host {
      position: relative;
      display: block;
      height: 12px;
      min-width: 5rem;
    }
    /* The whole line, from opposite to the same. */
    :host::before {
      content: '';
      position: absolute;
      inset: calc(50% - 0.5px) 0 auto;
      height: 1px;
      background: var(--rule-control);
    }
    .zero {
      position: absolute;
      left: 50%;
      top: 2px;
      bottom: 2px;
      width: 1px;
      background: var(--rule-control);
    }
    .band {
      position: absolute;
      top: 3px;
      bottom: 3px;
      min-width: 2px;
      background: color-mix(in srgb, var(--ink) 34%, var(--bg));
    }
    .band.opposite {
      background: color-mix(in srgb, var(--chart-violet) 45%, var(--bg));
    }
    .mark {
      position: absolute;
      top: 0;
      bottom: 0;
      width: 3px;
      margin-left: -1.5px;
      background: var(--ink);
    }
  `,
})
export class AlikeLine {
  readonly pair = input.required<PairLikeness>();
  private readonly place = (v: number) => ((Math.max(-1, Math.min(1, v)) + 1) / 2) * 100;
  protected readonly at = computed(() => this.place(this.pair().alike));
  protected readonly low = computed(() => this.place(this.pair().low));
  protected readonly width = computed(() => this.place(this.pair().high) - this.low());
}
