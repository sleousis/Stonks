import { ChangeDetectionStrategy, Component, computed, input, output, signal } from '@angular/core';

import { KillSheet } from '../../../shared/ui/kill-sheet';
import { COPY, copy } from './copy';
import { envelopeText } from './header-chips';
import type { AssistantStatus } from './models';
import { PanelSheet } from './panel-sheet';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { t } from '../../../core/i18n/translate';
import { personZone } from '../../../core/format/format';

/** The scope words a halt row carries: "your portfolios", "everyone", "Main". */
export function haltScope(status: AssistantStatus | null): string | null {
  const h = status?.halts[0];
  if (!h) return null;
  if (h.scope === 'global') return t('everyone');
  if (h.scope === 'user') return t('your portfolios');
  return h.scope;
}

/**
 * What the assistant can do now (C-ENV-8, CHAT-SAFE-30, CHAT-SAFE-7): read
 * your data, the research writes it may run by name, and whether it can
 * suggest orders. A halt says why it is Research only (C-ENV-6). The link
 * opens the existing Stop trading sheet.
 */
@Component({
  selector: 'app-envelope-sheet',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, PanelSheet, KillSheet],
  template: `
    <app-panel-sheet [open]="open()" [title]="title" (dismiss)="dismiss.emit()">
      <p class="now">
        <strong>{{ headline() }}</strong>
      </p>
      @if (halt(); as scope) {
        <p class="callout" data-tone="loss">{{ haltText(scope) }}</p>
      }
      <ul class="can">
        <li>{{ 'Reads your Stonks data with your permissions.' | t }}</li>
        @if (writes().length) {
          <li>
            {{
              'Runs these without asking, unless Ask before any change is on: {names}.'
                | t: { names: writes().join(', ') }
            }}
          </li>
        }
        @if (researchOnly()) {
          <li>{{ 'Cannot suggest orders now.' | t }}</li>
        } @else {
          <li>
            {{ 'Can suggest orders. Only you approve them, in Approvals, with your code.' | t }}
          </li>
        }
        <li>{{ 'Never places an order.' | t }}</li>
      </ul>
      @if (canStop()) {
        <button type="button" class="btn btn-danger" (click)="killOpen.set(true)">
          {{ stop }}
        </button>
      }
    </app-panel-sheet>
    @if (canStop()) {
      <app-kill-sheet [(open)]="killOpen" />
    }
  `,
  styles: `
    .now {
      margin-bottom: var(--space-3);
    }
    .can {
      display: grid;
      gap: var(--space-2);
      margin: var(--space-3) 0 var(--space-4);
      padding-left: 1.2em;
      color: var(--ink-2);
    }
  `,
})
export class EnvelopeSheet {
  readonly open = input(false);
  readonly status = input<AssistantStatus | null>(null);
  readonly researchOnly = input(true);
  readonly timeZone = input(personZone());
  /** Viewers cannot stop trading, so they get no link. */
  readonly canStop = input(false);
  readonly dismiss = output<void>();

  protected readonly title = COPY['C-ENV-8'];
  protected readonly stop = COPY['C-ENV-8-LINK'];
  protected readonly killOpen = signal(false);
  protected readonly headline = computed(() =>
    envelopeText(this.status(), this.researchOnly(), this.timeZone()),
  );
  protected readonly writes = computed(() => this.status()?.envelope.researchWrites ?? []);
  protected readonly halt = computed(() => haltScope(this.status()));
  protected haltText(scope: string): string {
    return copy.envHalt(scope);
  }
}
