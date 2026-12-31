import { ChangeDetectionStrategy, Component, inject, input, output, signal } from '@angular/core';

import type { PlanDraftView, PlanView } from '../../api/models';
import { PlansService } from '../../api/plans.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { formatDateTime } from '../../core/format/format';
import { ApiError } from '../../core/http/api-error';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { BusyButton } from '../../shared/ui/busy-button';
import { ModeStamp } from '../../shared/ui/mode-stamp';
import { draftBy, draftChanges, stampStage } from './plan-text';

/**
 * Changes that wait for the person (REQ-LEAD-EASE-3). The assistant, MCP and
 * API tokens can only draft a change to a plan about real money: each
 * one is an order-ticket style box with what changes, from and to, and it
 * does nothing until it is applied here.
 */
@Component({
  selector: 'app-plan-drafts',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, ModeStamp, TranslatePipe],
  template: `
    @for (d of plan().drafts ?? []; track d.id) {
      <article class="draft" [attr.data-live]="plan().next_book === 'real'">
        <header>
          <strong>{{ by(d) }}</strong>
          <span class="muted num">{{ when(d.created_at) }}</span>
          <app-mode-stamp size="sm" [live]="plan().money === 'real'" [stage]="stage(plan())" />
        </header>
        <ul>
          @for (line of changes(d); track line) {
            <li>{{ line }}</li>
          }
        </ul>
        <div class="actions">
          <button
            type="button"
            class="btn"
            [class.btn-live]="plan().next_book === 'real'"
            [disabled]="disabled()"
            [appBusy]="busy()"
            (click)="apply(d)"
          >
            {{ 'Make this change' | t }}
          </button>
          <button
            type="button"
            class="btn btn-ghost"
            [disabled]="disabled()"
            [appBusy]="busy()"
            (click)="discard(d)"
          >
            {{ 'Throw it away' | t }}
          </button>
        </div>
      </article>
    }
  `,
  styles: `
    :host {
      display: grid;
      gap: var(--space-3);
      min-width: 0;
    }
    /* An order ticket: sunk, a head over a dashed rule, brass edge for real money. */
    .draft {
      display: grid;
      gap: var(--space-3);
      max-width: 44rem;
      padding: var(--space-4);
      border: 1px solid var(--rule);
      border-radius: var(--r-sheet);
      background: var(--sunk);
    }
    .draft[data-live='true'] {
      border: 2px solid var(--brass-fill);
    }
    header {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-1) var(--space-3);
      padding-bottom: var(--space-3);
      border-bottom: 1px dashed var(--rule-strong);
    }
    header app-mode-stamp {
      margin-left: auto;
    }
    header .muted {
      font-size: var(--text-xs);
    }
    ul {
      display: grid;
      gap: var(--space-1);
      margin: 0;
      padding: 0;
      list-style: none;
      overflow-wrap: anywhere;
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
    }
  `,
})
export class PlanDrafts {
  private readonly api = inject(PlansService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);

  readonly plan = input.required<PlanView>();
  readonly disabled = input(false);
  /** The plan after a draft was applied or thrown away. */
  readonly changed = output<PlanView>();

  protected readonly busy = signal(false);
  protected readonly by = draftBy;
  protected readonly stage = stampStage;
  protected readonly when = (at: string) => formatDateTime(at);
  protected readonly changes = (d: PlanDraftView) => draftChanges(this.plan().terms, d);

  protected async apply(d: PlanDraftView): Promise<void> {
    const yes = await this.confirm.confirm({
      title: t('Make this change?'),
      message: this.changes(d).join('. ') + '. ' + t('It starts with the next date.'),
      confirmLabel: t('Make this change'),
      tone: d.action === 'end' ? 'danger' : 'default',
    });
    if (yes) await this.run(() => this.api.applyDraft(this.plan().id, d.id), t('Change made.'));
  }

  protected async discard(d: PlanDraftView): Promise<void> {
    await this.run(() => this.api.discardDraft(this.plan().id, d.id), t('Draft thrown away.'));
  }

  private async run(work: () => Promise<PlanView>, done: string): Promise<void> {
    if (this.busy()) return;
    this.busy.set(true);
    try {
      this.changed.emit(await work());
      this.toasts.success(done);
    } catch (e) {
      // The error interceptor already showed the API's own message.
      if (!(e instanceof ApiError)) this.toasts.error(t('That did not work. Try again.'));
    } finally {
      this.busy.set(false);
    }
  }
}
