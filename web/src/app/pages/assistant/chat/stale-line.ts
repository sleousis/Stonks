import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';

import { COPY } from './copy';
import { dayKey, dayMonth } from './message-time';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { personZone } from '../../../core/format/format';

/** A chat whose figures were read on an earlier day than today is stale (CHAT-STATE-4). */
export function isStale(lastDataAt: number | null, now: number, timeZone: string): boolean {
  if (!lastDataAt) return false;
  return dayKey(lastDataAt, timeZone) !== dayKey(now, timeZone) && now > lastDataAt;
}

/** "Figures in this chat are from 5 Dec" with Refresh figures (CHAT-STATE-4). */
@Component({
  imports: [TranslatePipe],
  selector: 'app-stale-line',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (show()) {
      <div class="stale">
        <span>{{ text() }}</span>
        <button type="button" class="act" (click)="refresh.emit()">
          {{ 'Refresh figures' | t }}
        </button>
      </div>
    }
  `,
  styles: `
    .stale {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2) var(--space-3);
      margin: var(--space-3) 0;
      padding: var(--space-2) var(--space-3);
      border: 1px solid color-mix(in srgb, var(--warn) 45%, transparent);
      border-radius: var(--r-sheet);
      background: var(--warn-soft);
      color: var(--ink);
      font-size: var(--text-sm);
    }
    .act {
      min-height: 32px;
      padding: 0 var(--space-3);
      border: 1px solid var(--rule);
      border-radius: var(--r-ctl);
      background: var(--raise);
      color: var(--ink);
      font: inherit;
      cursor: pointer;
    }
    .act:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    @media (pointer: coarse) {
      .act {
        min-height: var(--touch-min);
      }
    }
  `,
})
export class StaleLine {
  readonly lastDataAt = input<number | null>(null);
  readonly now = input.required<number>();
  readonly timeZone = input(personZone());
  readonly refresh = output<void>();
  protected readonly show = computed(() => isStale(this.lastDataAt(), this.now(), this.timeZone()));
  protected readonly text = computed(() =>
    COPY['C-STALE-1'](this.lastDataAt() ? dayMonth(this.lastDataAt()!, this.timeZone()) : ''),
  );
}
