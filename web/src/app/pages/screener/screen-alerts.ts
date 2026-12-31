import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  resource,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import type {
  SavedScreenView,
  ScreenAlertEventView,
  ScreenAlertSet,
  ScreenAlertView,
} from '../../api/models';
import { ScreenerService } from '../../api/screener.service';
import { SessionService } from '../../core/auth/session.service';
import { formatDate, formatDateTime } from '../../core/format/format';
import { ToastService } from '../../core/notify/toast.service';
import { undoDelete } from '../../core/notify/undo';
import { PermissionNote } from '../../shared/ui/permission-note';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

export const WEEKDAYS = [
  msg('Monday'),
  msg('Tuesday'),
  msg('Wednesday'),
  msg('Thursday'),
  msg('Friday'),
] as const;

/** "Daily" or "Weekly on Friday". */
export function cadenceLabel(alert: Pick<ScreenAlertView, 'cadence' | 'weekday'>): string {
  if (alert.cadence === 'weekly' && alert.weekday != null) {
    return t('Weekly on {day}', { day: t(WEEKDAYS[alert.weekday] ?? 'a weekend day') });
  }
  return t('Daily');
}

/** The "When" select's value for a stored alert ("" when there is none). */
export function whenValue(alert: ScreenAlertView | null | undefined): string {
  if (!alert) return '';
  return alert.cadence === 'weekly' && alert.weekday != null ? String(alert.weekday) : 'daily';
}

/** What the value of the "When" select means as an alert body. */
export function alertBody(when: string): ScreenAlertSet {
  if (when === 'daily') return { enabled: true, cadence: 'daily', weekday: null };
  return { enabled: true, cadence: 'weekly', weekday: Number(when) };
}

/**
 * Screen alerts (roadmap 23.17): a saved screen runs after each data
 * refresh and notifies you about names that newly match, and about names
 * that drop out when you ask for it, through your notification channels.
 * Notify only: nothing trades. Shown under your saved screens on the
 * screener page.
 */
@Component({
  selector: 'app-screen-alerts',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, RouterLink, PermissionNote, EmptyState, ErrorState, LoadingState],
  template: `
    <section class="page-section" aria-labelledby="alerts-title">
      <header class="section-head">
        <h2 id="alerts-title">{{ 'Screen alerts' | t }}</h2>
      </header>
      <div class="section-body body">
        <p class="hint intro">
          {{ intro | t }}
          <a routerLink="/notifications/settings">{{ 'Alert settings' | t }}</a>.
        </p>
        @if (alerts.error(); as err) {
          <app-error-state
            [title]="'Could not load your alerts' | t"
            [error]="err"
            (retry)="alerts.reload()"
          />
        } @else if (!alerts.hasValue()) {
          <app-loading-state [label]="'Loading your alerts' | t" [rows]="2" />
        } @else if (screens().length === 0) {
          <app-empty-state
            [title]="'Save a screen first' | t"
            [message]="'Then it can alert you when new names match.' | t"
          />
        } @else {
          <ul class="alerts">
            @for (s of screens(); track s.id) {
              @let a = byScreen().get(s.id);
              <li class="alert">
                <div class="alert-text">
                  <span class="alert-name">{{ s.name }}</span>
                  <span class="hint">
                    @if (a) {
                      {{ label(a) }}{{ a.enabled ? '' : (', off' | t) }}.
                      @if (a.last_as_of) {
                        {{ 'Last ran' | t }} <span class="num">{{ day(a.last_as_of) }}</span>,
                        {{ '{n} matched.' | t: { n: a.matched } }}
                      } @else {
                        {{ 'Not run yet.' | t }}
                      }
                    } @else {
                      {{ 'No alert.' | t }}
                    }
                  </span>
                  @if (a?.last_run_at; as at) {
                    <span class="hint"
                      >{{ 'Last run' | t }} <span class="num">{{ moment(at) }}</span>.</span
                    >
                  }
                  @if (a?.paused; as p) {
                    <span class="paused" role="status">{{ p | t }}</span>
                  }
                  @if (a?.last_error; as e) {
                    <span class="error">{{
                      'The last run failed: {error}' | t: { error: (e | t) }
                    }}</span>
                  }
                  @if (a) {
                    <label class="check">
                      <input
                        type="checkbox"
                        [checked]="a.notify_dropped"
                        [disabled]="!canEdit() || busy() === s.id"
                        (change)="setDropped(s, a, $any($event.target))"
                      />
                      <span
                        >{{ 'Also tell me when names drop out' | t
                        }}<span class="visually-hidden"> ({{ s.name }})</span></span
                      >
                    </label>
                  }
                </div>
                <div class="alert-actions">
                  <label class="visually-hidden" [for]="'alert-when-' + s.id">{{
                    'When {name} alerts' | t: { name: s.name }
                  }}</label>
                  <select
                    class="input"
                    [id]="'alert-when-' + s.id"
                    [disabled]="!canEdit() || busy() === s.id"
                    (change)="setWhen(s, $any($event.target))"
                  >
                    @if (!a) {
                      <option value="" selected>{{ 'Choose when' | t }}</option>
                    }
                    <option value="daily" [selected]="a?.cadence === 'daily'">
                      {{ 'Daily' | t }}
                    </option>
                    @for (d of weekdays; track d) {
                      <option
                        [value]="$index"
                        [selected]="a?.cadence === 'weekly' && a?.weekday === $index"
                      >
                        {{ 'Weekly on {day}' | t: { day: (d | t) } }}
                      </option>
                    }
                  </select>
                  @if (a) {
                    <button
                      type="button"
                      class="btn btn-ghost btn-compact"
                      [attr.aria-label]="'Remove the alert on {name}' | t: { name: s.name }"
                      [disabled]="!canEdit() || busy() === s.id"
                      (click)="remove(s)"
                    >
                      {{ 'Remove' | t }}
                    </button>
                  }
                </div>
              </li>
            }
          </ul>
        }
        <app-permission-note permission="notifications.manage" />

        @if (events.hasValue() && events.value().items.length) {
          <h3 class="events-title">{{ 'What your alerts found' | t }}</h3>
          <ul class="events">
            @for (e of events.value().items; track e.id) {
              <li>
                <span class="num when">{{ day(e.as_of) }}</span>
                <span class="event-text"
                  ><strong>{{ e.screen_name || ('A deleted screen' | t) }}</strong>
                  @for (group of names(e); track group.label) {
                    <span class="tickers">
                      <span class="group">{{ group.label | t }}</span>
                      @for (ticker of group.tickers; track ticker) {
                        <span class="ticker-tag">{{ ticker }}</span>
                      }
                    </span>
                  }
                </span>
              </li>
            }
          </ul>
        }
      </div>
    </section>
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: block;
      min-width: 0;
    }
    .body {
      display: grid;
      gap: var(--space-4);
    }
    .hint {
      color: var(--muted);
      font-size: var(--text-sm);
    }
    .intro {
      max-width: var(--measure);
    }
    .alerts,
    .events {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    /* One row per saved screen: name and state left, the cadence right. */
    .alert {
      display: grid;
      grid-template-columns: minmax(0, 1fr) auto;
      align-items: center;
      gap: var(--space-2) var(--space-4);
      min-height: var(--row-h);
      padding: var(--space-3) 0;
      border-bottom: 1px solid var(--rule);
    }
    .alert:first-child {
      border-top: 1px solid var(--rule);
    }
    .alert-text {
      display: grid;
      gap: 2px;
      min-width: 0;
    }
    .alert-name {
      font-weight: var(--weight-semibold);
      overflow-wrap: anywhere;
    }
    .error {
      color: var(--down);
      font-size: var(--text-sm);
    }
    /* Paused is a warning, not a failure: orange (DESIGN.md warning rule). */
    .paused {
      color: var(--warn);
      font-size: var(--text-sm);
    }
    .alert-actions {
      display: flex;
      align-items: center;
      gap: var(--space-2);
    }
    .alert-actions .input {
      width: auto;
      min-width: 10rem;
    }
    .events-title {
      padding-bottom: var(--space-2);
      border-bottom: 2px solid var(--rule-strong);
      font-size: var(--text-lead);
      font-weight: var(--weight-bold);
    }
    .events li {
      display: grid;
      grid-template-columns: 6.5rem minmax(0, 1fr);
      gap: var(--space-3);
      padding: var(--space-3) 0;
      border-bottom: 1px solid var(--rule);
    }
    .when {
      color: var(--muted);
      font-size: var(--text-sm);
    }
    .event-text {
      display: grid;
      gap: var(--space-1);
      min-width: 0;
    }
    .tickers {
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      gap: var(--space-1);
    }
    /* New or Dropped out, in one narrow column so the tickers line up. */
    .group {
      min-width: 6.5rem;
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    @include bp.phone {
      .alert {
        grid-template-columns: minmax(0, 1fr);
      }
      .alert-actions .input {
        flex: 1;
      }
      .events li {
        grid-template-columns: minmax(0, 1fr);
      }
    }
  `,
})
export class ScreenAlerts {
  private readonly api = inject(ScreenerService);
  private readonly session = inject(SessionService);
  private readonly toasts = inject(ToastService);

  /** Your saved screens (the page loads them). */
  readonly screens = input.required<readonly SavedScreenView[]>();

  protected readonly weekdays = WEEKDAYS;
  protected readonly intro = msg(
    "A saved screen can tell you when new names start to match, and when names drop out. It runs after each data refresh. The first run only notes today's matches. Choose where alerts go in",
  );
  protected readonly busy = signal<string | null>(null);
  protected readonly alerts = resource({ loader: () => this.api.alerts() });
  protected readonly events = resource({ loader: () => this.api.alertEvents({ limit: 10 }) });
  protected readonly byScreen = computed(
    () => new Map((this.alerts.hasValue() ? this.alerts.value() : []).map((a) => [a.screen_id, a])),
  );
  protected readonly canEdit = computed(() => this.session.can('notifications.manage'));

  protected label(a: ScreenAlertView): string {
    return cadenceLabel(a);
  }

  /** The names an alert reported, new ones first, then the ones that left. */
  protected names(e: ScreenAlertEventView): { label: string; tickers: readonly string[] }[] {
    return [
      { label: msg('New'), tickers: e.tickers },
      { label: msg('Dropped out'), tickers: e.dropped ?? [] },
    ].filter((group) => group.tickers.length > 0);
  }

  protected day(value: string): string {
    return formatDate(value);
  }

  protected moment(value: string): string {
    return formatDateTime(value);
  }

  /** Read the alerts again, after a screen came back. */
  reload(): void {
    this.alerts.reload();
  }

  /** Whether the saved screen has an alert, so deleting it can say so. */
  hasAlert(screenId: string): boolean {
    return this.byScreen().has(screenId);
  }

  protected async setWhen(screen: SavedScreenView, select: HTMLSelectElement): Promise<void> {
    const when = select.value;
    if (!when) return;
    this.busy.set(screen.id);
    try {
      const saved = await this.api.setAlert(screen.id, alertBody(when));
      this.toasts.success(
        t('{name} alerts you {when}.', {
          name: screen.name,
          when: cadenceLabel(saved).toLowerCase(),
        }),
      );
      this.alerts.reload();
    } catch {
      // The error interceptor already showed the API's message. Put the
      // select back: its option bindings did not change, so nothing else will.
      select.value = whenValue(this.byScreen().get(screen.id));
    } finally {
      this.busy.set(null);
    }
  }

  protected async setDropped(
    screen: SavedScreenView,
    alert: ScreenAlertView,
    box: HTMLInputElement,
  ): Promise<void> {
    const on = box.checked;
    this.busy.set(screen.id);
    try {
      await this.api.setAlert(screen.id, {
        cadence: alert.cadence,
        weekday: alert.weekday,
        enabled: alert.enabled,
        notify_dropped: on,
      });
      this.toasts.success(
        on
          ? t('{name} also tells you about names that drop out.', { name: screen.name })
          : t('{name} tells you about new names only.', { name: screen.name }),
      );
      this.alerts.reload();
    } catch {
      // The error interceptor already showed the API's message. Put the box back.
      box.checked = !on;
    } finally {
      this.busy.set(null);
    }
  }

  /** At once, with Undo (REQ-UX-SAFE-9): the names it knows come back too. */
  protected async remove(screen: SavedScreenView): Promise<void> {
    this.busy.set(screen.id);
    try {
      await this.api.deleteAlert(screen.id);
      const name = t('The alert on {name}', { name: screen.name });
      this.toasts.success(
        t('Removed the alert on {name}.', { name: screen.name }),
        undefined,
        undoDelete(
          this.toasts,
          name,
          () => this.api.restoreAlert(screen.id),
          () => this.alerts.reload(),
        ),
      );
      this.alerts.reload();
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(null);
    }
  }
}
