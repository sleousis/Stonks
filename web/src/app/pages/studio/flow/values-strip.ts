import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  Injector,
  afterNextRender,
  computed,
  inject,
  output,
  signal,
} from '@angular/core';

import type { FlowTrace } from '../../../api/models';
import { msg, t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { FlowLive, OWN_NAMES } from './flow-live';
import { say } from './flow-model';

/** What happened to the stock on the day, in a few words. The day view says why. */
const VERDICTS: Record<FlowTrace['decision'], string> = {
  bought: msg('{ticker} was bought'),
  held: msg('{ticker} is held'),
  sold: msg('{ticker} was sold'),
  waiting: msg('No free place for {ticker}'),
  not_bought: msg('{ticker} was not bought'),
  no_price: msg('No price for {ticker}'),
  not_member: msg('{ticker} is not on the list'),
};

/**
 * The line above the map or the steps that says whose values the blocks
 * show: one stock up to one day, and how many names the counts cover
 * (REQ-FLOW-LIVE-1, REQ-FLOW-LIVE-9). It says when the values are grey and
 * why (REQ-FLOW-LIVE-2, REQ-FLOW-LIVE-10), names the stocks with no prices
 * and offers Fetch data as its one action (REQ-FLOW-LIVE-8). It ends with
 * what happened to the stock, one tap from the reason in the day view. It shows no
 * return or other result of a test: values are signals, never performance.
 */
@Component({
  selector: 'app-values-strip',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  templateUrl: './values-strip.html',
  styleUrl: './values-strip.scss',
})
export class ValuesStrip {
  protected readonly live = inject(FlowLive);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly injector = inject(Injector);
  /** A person wants the reason: the parent goes to the day view. */
  readonly why = output<void>();
  protected readonly say = say;
  protected readonly ownMax = OWN_NAMES;

  protected readonly answer = this.live.answer;
  protected readonly names = computed(() => this.answer()?.names ?? []);
  protected readonly chosen = computed(() => this.live.ticker() ?? this.answer()?.ticker ?? '');
  protected readonly summary = computed(() => this.answer()?.summary ?? null);
  protected readonly missing = computed(() => this.answer()?.missing ?? []);

  /** Never said of an older answer, so it is never read as current. */
  protected readonly verdict = computed(() => {
    const a = this.live.stale() ? null : this.answer();
    const decision = a?.trace?.decision;
    return a?.ticker && decision ? t(VERDICTS[decision], { ticker: a.ticker }) : '';
  });
  /** The field for a stock of your own, opened from its button. */
  private readonly addingOwn = signal(false);
  protected readonly ownShown = computed(() => this.addingOwn() || this.live.own().length > 0);

  protected startOwn(): void {
    this.addingOwn.set(true);
    afterNextRender(
      () => this.host.nativeElement.querySelector<HTMLElement>('#values-own')?.focus(),
      { injector: this.injector },
    );
  }

  protected pickTicker(value: string): void {
    this.live.pickTicker(value || null);
  }

  protected pickDay(value: string): void {
    this.live.goToDay(value || null);
  }

  protected addOwn(event: Event, field: HTMLInputElement): void {
    event.preventDefault();
    this.live.addOwn(field.value);
    field.value = '';
  }
}
