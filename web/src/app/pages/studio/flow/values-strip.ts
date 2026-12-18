import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';

import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { FlowLive, OWN_NAMES } from './flow-live';
import { say } from './flow-model';

/**
 * The line above the map or the steps that says whose values the blocks
 * show: one stock up to one day, and how many names the counts cover
 * (REQ-FLOW-LIVE-1, REQ-FLOW-LIVE-9). It says when the values are grey and
 * why (REQ-FLOW-LIVE-2, REQ-FLOW-LIVE-10), names the stocks with no prices
 * and offers Fetch data as its one action (REQ-FLOW-LIVE-8). It shows no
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
  protected readonly say = say;
  protected readonly ownMax = OWN_NAMES;

  protected readonly answer = this.live.answer;
  protected readonly names = computed(() => this.answer()?.names ?? []);
  protected readonly chosen = computed(() => this.live.ticker() ?? this.answer()?.ticker ?? '');
  protected readonly summary = computed(() => this.answer()?.summary ?? null);
  protected readonly missing = computed(() => this.answer()?.missing ?? []);

  protected pickTicker(value: string): void {
    this.live.ticker.set(value || null);
  }

  protected pickDay(value: string): void {
    this.live.day.set(value || null);
  }

  protected addOwn(event: Event, field: HTMLInputElement): void {
    event.preventDefault();
    this.live.addOwn(field.value);
    field.value = '';
  }
}
