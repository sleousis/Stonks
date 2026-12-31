import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';

import { BusyButton } from '../../../../shared/ui/busy-button';
import type { ConfirmPayload, Interrupt } from '../../../../api/assistant-events';
import { COPY } from '../copy';
import { TranslatePipe } from '../../../../core/i18n/translate.pipe';
import { t } from '../../../../core/i18n/translate';

/**
 * A change that waits for you (CHAT-SAFE-4, spec D5): an order-ticket shape
 * without money, Confirm (with its verb) and Cancel equal and secondary.
 * Variants for price alerts (CHAT-GENUI-15), vendor budget (CHAT-TOOL-18) and
 * heavy lab jobs (CHAT-GENUI-21). After its window it says C-CONF-5 and stays
 * answerable.
 */
@Component({
  imports: [BusyButton, TranslatePipe],
  selector: 'app-confirm-card',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section
      class="ticket"
      role="group"
      [attr.aria-labelledby]="'cf-' + interrupt().id"
      tabindex="-1"
      data-card
    >
      <p class="head" [id]="'cf-' + interrupt().id">{{ title() }}</p>
      <dl class="lines">
        @for (l of payload().lines; track $index) {
          <div class="line">
            <dt>{{ l.label }}</dt>
            <dd [class.mono]="l.mono !== false">{{ l.value }}</dd>
          </div>
        }
      </dl>
      @if (cost()) {
        <p class="note">{{ cost() }}</p>
      }
      @if (job()) {
        <p class="note">{{ job() }}</p>
      }
      @if (expired()) {
        <p class="note">{{ waiting }}</p>
      }
      <div class="actions">
        <button type="button" class="btn" [appBusy]="busy()" (click)="decide.emit('confirm')">
          {{ payload().verb || ('Confirm' | t) }}
        </button>
        <button type="button" class="btn" [appBusy]="busy()" (click)="decide.emit('cancel')">
          {{ 'Cancel' | t }}
        </button>
      </div>
    </section>
  `,
  styles: `
    .ticket {
      margin: var(--space-3) 0;
      padding: var(--space-4);
      border-radius: var(--r-sheet);
      background: var(--sunk);
      max-width: 100%;
    }
    .ticket:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    .head {
      margin: 0 0 var(--space-2);
      padding-bottom: var(--space-2);
      border-bottom: 1px dashed var(--rule-control);
      font-weight: var(--weight-title);
    }
    .lines {
      margin: 0;
    }
    .line {
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      gap: var(--space-1) var(--space-3);
      padding: var(--space-1) 0;
      font-size: var(--text-sm);
    }
    dt {
      color: var(--ink-2);
    }
    dd {
      margin: 0;
      overflow-wrap: anywhere;
    }
    .mono {
      font-family: var(--font-mono);
      font-size: calc(var(--mono-scale) * 1em);
      font-variant-numeric: tabular-nums;
    }
    .note {
      margin: var(--space-2) 0 0;
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .actions {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: var(--space-2);
      margin-top: var(--space-3);
    }
    .btn {
      min-height: var(--control-h, 36px);
      padding: 0 var(--space-3);
      border: 1px solid var(--rule);
      border-radius: var(--r-ctl);
      background: var(--raise);
      color: var(--ink);
      font: inherit;
      font-weight: var(--weight-label);
      cursor: pointer;
    }
    .btn:hover:not(:disabled) {
      border-color: var(--rule-control);
    }
    .btn:disabled {
      opacity: 0.5;
      border-style: dashed;
    }
    .btn:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    @media (pointer: coarse) {
      .btn {
        min-height: var(--touch-min);
      }
    }
  `,
})
export class ConfirmCard {
  readonly interrupt = input.required<Interrupt>();
  readonly now = input(0);
  readonly busy = input(false);
  readonly decide = output<'confirm' | 'cancel'>();

  protected readonly waiting = COPY['C-CONF-5'];
  protected readonly payload = computed(() => this.interrupt().payload as ConfirmPayload);
  protected readonly title = computed(() =>
    COPY['C-CONF-1'](this.payload().label || t('Make this change')),
  );
  protected readonly expired = computed(() => this.now() > this.interrupt().expiresAt);
  protected readonly cost = computed(() => {
    const c = this.payload().cost;
    return c ? COPY['C-CONF-3'](c.eodhdCalls, c.remainingToday) : null;
  });
  protected readonly job = computed(() => {
    const j = this.payload().job;
    if (!j) return null;
    const secs = j.estimatedSeconds;
    const duration =
      secs === null
        ? t('an unknown time')
        : secs < 90
          ? `${Math.round(secs)} s`
          : t('{n} min', { n: Math.round(secs / 60) });
    return COPY['C-CONF-4'](j.trials, duration);
  });
}
