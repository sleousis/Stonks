import { ChangeDetectionStrategy, Component, computed, effect, inject, input } from '@angular/core';

import { InstrumentNamesService } from './instrument-names.service';

/**
 * The instrument's name next to or under its ticker (REQ-UX-COPY-9). Quiet:
 * nothing shows until the name is known, or when it is only the ticker again.
 *
 *   <span class="ticker">{{ h.ticker }}</span> <app-ticker-name [ticker]="h.ticker" />
 */
@Component({
  selector: 'app-ticker-name',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '[class.inline]': 'inline()' },
  template: `@if (name(); as n) {
    <span class="name" [title]="n">{{ n }}</span>
  }`,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    :host(.inline) {
      display: inline-block;
      vertical-align: baseline;
    }
    .name {
      display: block;
      max-width: 24ch;
      overflow: hidden;
      color: var(--muted);
      font-family: var(--font-sans);
      font-size: var(--text-xs);
      font-weight: var(--weight-regular);
      line-height: 1.3;
      letter-spacing: normal;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
  `,
})
export class TickerName {
  readonly ticker = input.required<string>();
  /** On the ticker's own line, not under it. */
  readonly inline = input(false, { transform: (v: boolean | '') => v === '' || v });

  private readonly names = inject(InstrumentNamesService);
  protected readonly name = computed(() => {
    const name = this.names.name(this.ticker());
    return name && name.toUpperCase() !== this.ticker().toUpperCase() ? name : null;
  });

  constructor() {
    effect(() => this.names.ask(this.ticker()));
  }
}
