import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  linkedSignal,
  resource,
  signal,
} from '@angular/core';

import type { DigestUpdate, DigestView } from '../../api/models';
import { NotificationsService } from '../../api/notifications.service';
import { SessionService } from '../../core/auth/session.service';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { BusyButton } from '../../shared/ui/busy-button';
import { ALERT_CATEGORIES } from '../../shared/ui/notification-prefs';
import { PermissionNote } from '../../shared/ui/permission-note';
import { ErrorState, LoadingState } from '../../shared/ui/states';

/**
 * How many alerts each category sent in the last 7 days, and a switch to get
 * a category as one summary a day (REQ-NOTIF-PREF-11, REQ-NOTIF-PREF-12).
 * The count beside the switch is the reason to flip it. The Inbox still
 * shows each alert at once.
 */
@Component({
  selector: 'app-daily-summary',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, PermissionNote, LoadingState, ErrorState, TranslatePipe],
  template: `
    <section class="panel" aria-labelledby="summary-title">
      <div class="panel-head">
        <h3 id="summary-title">{{ 'Daily summary' | t }}</h3>
      </div>
      <p class="lead">
        {{
          'Too many alerts of one kind? Get them as one summary a day. The Inbox still shows each one at once, and urgent alerts about real money always come right away.'
            | t
        }}
      </p>
      @if (digest.error(); as err) {
        <app-error-state
          [title]="'Could not load your daily summary' | t"
          [error]="err"
          (retry)="digest.reload()"
        />
      } @else if (!view()) {
        <app-loading-state [label]="'Loading your daily summary' | t" [rows]="4" />
      } @else {
        <ul class="kinds">
          @for (row of rows(); track row.value) {
            <li>
              <label>
                <span class="text">
                  <span class="name">{{ row.label | t }}</span>
                  <span class="count muted">{{ countText(row.count) }}</span>
                </span>
                <input
                  type="checkbox"
                  role="switch"
                  [checked]="row.digest"
                  [disabled]="busy() || !canManage()"
                  [attr.aria-label]="'{alert} as a daily summary' | t: { alert: row.label | t }"
                  (change)="setDigest(row.value, $event)"
                />
              </label>
            </li>
          }
        </ul>
        <div class="when">
          <label for="summary-at">{{
            'Send the summary at ({zone})' | t: { zone: view()?.timezone ?? 'UTC' }
          }}</label>
          <div class="row">
            <input
              id="summary-at"
              class="input"
              type="time"
              step="900"
              [disabled]="busy() || !canManage()"
              [value]="sendAt()"
              (input)="sendAt.set($any($event.target).value)"
            />
            <button
              type="button"
              class="btn"
              [disabled]="!canManage() || !sendAt() || sendAt() === view()?.send_time"
              [appBusy]="busy()"
              (click)="saveTime()"
            >
              {{ 'Save time' | t }}
            </button>
          </div>
        </div>
        <app-permission-note permission="notifications.self" />
      }
    </section>
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    .lead {
      max-width: var(--measure);
      padding: var(--space-4) 0 var(--space-1);
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .kinds {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    li {
      border-bottom: 1px solid var(--rule);
    }
    /* The whole row is the switch's target, 44px or taller. */
    li label {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-3);
      min-height: 44px;
      padding: var(--space-2) 0;
      cursor: pointer;
    }
    .text {
      display: grid;
      min-width: 0;
    }
    .name {
      font-weight: var(--weight-semibold);
    }
    .count {
      font-size: var(--text-xs);
      font-variant-numeric: tabular-nums;
    }
    li input {
      flex: none;
    }
    .when {
      display: grid;
      gap: var(--space-2);
      padding: var(--space-4) 0 var(--space-3);
      font-size: var(--text-sm);
    }
    .row {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
    }
    .row .input {
      width: auto;
      min-width: 8rem;
    }
  `,
})
export class DailySummary {
  private readonly api = inject(NotificationsService);
  private readonly toasts = inject(ToastService);
  private readonly session = inject(SessionService);

  protected readonly digest = resource({ loader: () => this.api.digest() });
  protected readonly view = computed<DigestView | null>(() =>
    this.digest.hasValue() ? this.digest.value() : null,
  );
  protected readonly canManage = computed(() => this.session.can('notifications.self'));
  protected readonly busy = signal(false);
  private readonly storedAt = computed(() => this.view()?.send_time ?? '');
  protected readonly sendAt = linkedSignal(() => this.storedAt());

  protected readonly rows = computed(() => {
    const by = new Map((this.view()?.categories ?? []).map((c) => [c.category, c]));
    const admin = this.session.isAdmin();
    return ALERT_CATEGORIES.filter((c) => by.has(c.value) && (!c.admins || admin)).map((c) => ({
      value: c.value,
      label: c.label,
      count: by.get(c.value)!.received_7d,
      digest: by.get(c.value)!.digest,
    }));
  });

  protected countText(count: number): string {
    if (count === 0) return t('None in the last 7 days');
    return count === 1 ? t('1 in the last 7 days') : t('{count} in the last 7 days', { count });
  }

  protected async setDigest(
    category: DigestView['categories'][number]['category'],
    event: Event,
  ): Promise<void> {
    const box = event.target as HTMLInputElement;
    const on = box.checked;
    if (!(await this.save({ categories: [{ category, digest: on }] }))) box.checked = !on;
  }

  protected async saveTime(): Promise<void> {
    const at = this.sendAt();
    if (await this.save({ send_time: at })) {
      this.toasts.success(t('Your summary comes at {time}.', { time: at }));
    }
  }

  /** False when it did not save. The API layer shows the reason. */
  private async save(body: DigestUpdate): Promise<boolean> {
    this.busy.set(true);
    try {
      this.digest.set(await this.api.updateDigest(body));
      return true;
    } catch {
      return false;
    } finally {
      this.busy.set(false);
    }
  }
}
