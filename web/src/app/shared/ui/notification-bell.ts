import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  OnInit,
  computed,
  inject,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import type { PauseUpdate } from '../../api/models';
import { NotificationsService } from '../../api/notifications.service';
import { SessionService } from '../../core/auth/session.service';
import { formatDateTime } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { NotificationFeedService } from '../../core/notify/notification-feed.service';
import { ToastService } from '../../core/notify/toast.service';

type PauseChoice = NonNullable<PauseUpdate['pause']>;

/** The pause choices in the bell menu, shortest first (REQ-NOTIF-PREF-10). */
export const PAUSE_OPTIONS: readonly { value: PauseChoice; label: string }[] = [
  { value: '1h', label: msg('For 1 hour') },
  { value: '8h', label: msg('For 8 hours') },
  { value: 'next_open', label: msg("Until tomorrow's market open") },
  { value: 'until_resumed', label: msg('Until I resume') },
];

/** "Paused until I resume" or "Paused until Tue 15:30". */
export function pausedLine(until: string | null | undefined): string {
  if (!until) return '';
  if (until.startsWith('9999')) return t('Alerts are paused until you resume them.');
  return t('Alerts are paused until {when}.', { when: formatDateTime(until) });
}

/**
 * The bell: its name says how many are unread, and it opens a small menu
 * with the Inbox and a pause for every alert that is not urgent (two taps,
 * REQ-NOTIF-PREF-10). A polite live region beside it says a new urgent
 * notification without moving focus (REQ-NOTIF-FEED-8). Starts the quiet
 * unread-count poll on its own, so the shell only places it:
 *
 *   <app-notification-bell />
 */
@Component({
  selector: 'app-notification-bell',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, TranslatePipe],
  host: {
    '(document:click)': 'onDocumentClick($event)',
    '(keydown.escape)': 'close(true)',
    '(focusout)': 'onFocusOut($event)',
  },
  template: `
    <button
      type="button"
      class="btn btn-ghost bell"
      data-bell-button
      aria-haspopup="dialog"
      aria-controls="bell-menu"
      [attr.aria-expanded]="open()"
      [attr.aria-label]="label()"
      [attr.title]="label()"
      (click)="toggle()"
    >
      <svg viewBox="0 0 20 20" width="20" height="20" aria-hidden="true">
        <path
          d="M10 3a4.5 4.5 0 0 0-4.5 4.5v3.2L4 13.5h12l-1.5-2.8V7.5A4.5 4.5 0 0 0 10 3Z"
          fill="none"
          stroke="currentColor"
          stroke-width="1.6"
          stroke-linejoin="round"
        />
        <path
          d="M8.2 15.8a1.9 1.9 0 0 0 3.6 0"
          fill="none"
          stroke="currentColor"
          stroke-width="1.6"
        />
      </svg>
      @if (count() > 0) {
        <span class="badge num" aria-hidden="true">{{ badge() }}</span>
      }
    </button>
    <!-- Polite, never focus: new urgent notifications only (REQ-NOTIF-FEED-8). -->
    <span class="visually-hidden" role="status" aria-live="polite" data-bell-live>{{
      feed.announcement()
    }}</span>
    @if (open()) {
      <div
        id="bell-menu"
        class="chrome-sheet menu"
        role="dialog"
        [attr.aria-label]="'Notifications' | t"
      >
        <a class="row-button inbox" routerLink="/notifications" (click)="close()">
          {{ 'See all notifications' | t }}
          @if (count() > 0) {
            <span class="state">{{ '{n} unread' | t: { n: count() } }}</span>
          }
        </a>
        @if (canPause()) {
          <div class="pause" role="group" aria-labelledby="bell-pause-title">
            <p id="bell-pause-title" class="pause-title">{{ 'Pause alerts' | t }}</p>
            <p class="hint">
              {{ 'They still land in the Inbox. Urgent alerts about real money still come.' | t }}
            </p>
            @if (pausedUntil(); as until) {
              <p class="paused" role="status">{{ paused(until) }}</p>
              <button type="button" class="row-button" [disabled]="busy()" (click)="pause(null)">
                {{ 'Resume alerts now' | t }}
              </button>
            } @else {
              @for (o of options; track o.value) {
                <button
                  type="button"
                  class="row-button"
                  [disabled]="busy()"
                  (click)="pause(o.value)"
                >
                  {{ o.label | t }}
                </button>
              }
            }
          </div>
        }
      </div>
    }
  `,
  styles: `
    :host {
      position: relative;
      display: inline-flex;
    }
    .bell {
      position: relative;
      width: var(--touch-min);
      height: var(--touch-min);
      min-height: var(--touch-min);
      padding: 0;
    }
    .bell[aria-expanded='true'] {
      color: var(--accent);
    }
    .badge {
      position: absolute;
      top: 4px;
      right: 2px;
      min-width: 18px;
      height: 18px;
      padding: 0 5px;
      border: 2px solid var(--raise);
      border-radius: var(--radius-pill);
      background: var(--down);
      color: var(--on-down);
      font-family: var(--font-mono);
      font-size: var(--text-2xs);
      font-variant-numeric: tabular-nums slashed-zero;
      font-weight: var(--weight-semibold);
      line-height: 14px;
      text-align: center;
      box-sizing: border-box;
    }
    /* Opens under the bell, right edges aligned, never wider than a phone. */
    .menu {
      top: calc(100% + var(--space-1));
      right: 0;
      display: grid;
      gap: var(--space-1);
      width: min(280px, calc(100vw - 2 * var(--space-3)));
      transform-origin: top right;
    }
    .row-button {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-2);
      width: 100%;
      min-height: var(--touch-min);
      padding: 0 var(--space-3);
      border: 0;
      border-radius: var(--r-ctl);
      background: none;
      color: inherit;
      font: inherit;
      font-size: var(--text-sm);
      text-align: left;
      text-decoration: none;
      cursor: pointer;
    }
    .row-button:hover:not(:disabled) {
      background: var(--sunk);
    }
    .row-button:disabled {
      opacity: 0.6;
      cursor: default;
    }
    .state {
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .pause {
      display: grid;
      gap: var(--space-1);
      padding-top: var(--space-2);
      border-top: 1px solid var(--rule);
    }
    .pause-title {
      padding: 0 var(--space-3);
      font-size: var(--text-sm);
      font-weight: var(--weight-semibold);
    }
    .hint,
    .paused {
      padding: 0 var(--space-3);
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .paused {
      color: var(--ink-2);
    }
  `,
})
export class NotificationBell implements OnInit {
  protected readonly feed = inject(NotificationFeedService);
  private readonly api = inject(NotificationsService);
  private readonly session = inject(SessionService);
  private readonly toasts = inject(ToastService);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly destroyRef = inject(DestroyRef);

  protected readonly options = PAUSE_OPTIONS;
  protected readonly open = signal(false);
  protected readonly busy = signal(false);
  /** When the running pause ends, read from the preferences when the menu opens. */
  protected readonly pausedUntil = signal<string | null>(null);
  protected readonly canPause = computed(() => this.session.can('notifications.self'));
  protected readonly paused = pausedLine;

  protected readonly count = this.feed.unread;
  protected readonly badge = computed(() => (this.count() > 99 ? '99+' : String(this.count())));
  protected readonly label = computed(() =>
    this.count() > 0 ? t('Notifications, {n} unread', { n: this.count() }) : t('Notifications'),
  );

  ngOnInit(): void {
    this.feed.watch(this.destroyRef);
  }

  protected toggle(): void {
    if (this.open()) {
      this.close();
      return;
    }
    this.open.set(true);
    if (this.canPause()) void this.loadPause();
  }

  protected close(refocus = false): void {
    if (!this.open()) return;
    this.open.set(false);
    if (refocus) this.host.nativeElement.querySelector<HTMLElement>('[data-bell-button]')?.focus();
  }

  /** Tab past the last item: an open sheet would cover what has the focus now. */
  protected onFocusOut(event: FocusEvent): void {
    const to = event.relatedTarget as Node | null;
    if (to && !this.host.nativeElement.contains(to)) this.close();
  }

  protected onDocumentClick(event: Event): void {
    if (this.open() && !this.host.nativeElement.contains(event.target as Node)) this.close();
  }

  protected async pause(choice: PauseChoice | null): Promise<void> {
    this.busy.set(true);
    try {
      const prefs = await this.api.setPause(choice);
      this.pausedUntil.set(prefs.paused_until ?? null);
      this.toasts.success(
        prefs.paused_until ? pausedLine(prefs.paused_until) : t('Alerts are on again.'),
      );
      this.close(true);
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
    }
  }

  private async loadPause(): Promise<void> {
    try {
      this.pausedUntil.set((await this.api.preferences(true)).paused_until ?? null);
    } catch {
      // The menu still offers the pause choices.
    }
  }
}
