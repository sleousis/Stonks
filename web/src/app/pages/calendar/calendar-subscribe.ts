import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  resource,
  signal,
} from '@angular/core';
import { ActivatedRoute } from '@angular/router';

import type { CalendarFeedCreated, PushCalendarView } from '../../api/models';

import { CalendarsService } from '../../api/calendars.service';
import { SessionService } from '../../core/auth/session.service';
import { formatAgo } from '../../core/format/format';
import { errorMessage } from '../../core/http/api-error';
import { CopyButton } from '../../shared/ui/copy-button';
import { feedUrl, googleSubscribeUrl, pushOutcome, webcalUrl } from './calendar-subscribe-view';

/**
 * Your calendar in another app (REQ-UNIV-CAL-17, -23, -24): a read-only
 * iCalendar feed URL to subscribe to (Apple, Outlook, Google), and the
 * optional Google Calendar push that writes the events straight in.
 */
@Component({
  selector: 'app-calendar-subscribe',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [CopyButton],
  template: `
    <details class="subscribe" [open]="!!outcome() || !!created()">
      <summary><h2>Add to your calendar app</h2></summary>
      @if (outcome(); as text) {
        <p class="note" role="status">{{ text }}</p>
      }
      <section aria-labelledby="feed-title">
        <h3 id="feed-title">Subscribe by URL</h3>
        <p class="muted">
          Earnings and ex-dividend dates of what you hold and watch, by ticker only. The URL never
          shows quantities or amounts, and works without signing in, so keep it private. Make a new
          one or stop it at any time.
        </p>
        @if (created(); as made) {
          <div class="url" role="group" aria-label="Your feed URL">
            <code class="num-text">{{ url(made) }}</code>
            <app-copy-button [text]="url(made)" label="feed URL" />
          </div>
          <p class="muted">Shown once. Copy it now; Stonks keeps only a fingerprint of it.</p>
          <div class="actions">
            <a
              class="btn btn-primary"
              [href]="google(made)"
              target="_blank"
              rel="noopener noreferrer"
              >Add to Google Calendar<span class="visually-hidden"> (opens in a new tab)</span></a
            >
            <a class="btn" [href]="webcal(made)">Open in Apple or Outlook</a>
          </div>
          <p class="muted small">
            Google reads a subscribed feed on its own schedule, often every several hours, and only
            when its servers can reach this address. A Stonks that only your family reaches over
            Tailscale is not reachable for Google: use the Google Calendar push below instead.
          </p>
        }
        @if (canManage()) {
          <div class="actions">
            <button type="button" class="btn" (click)="makeFeed()" [disabled]="busy()">
              {{ feed.value()?.active ? 'Make a new URL' : 'Make a feed URL' }}
            </button>
            @if (feed.value()?.active) {
              <button
                type="button"
                class="btn btn-tertiary"
                (click)="stopFeed()"
                [disabled]="busy()"
              >
                Stop the URL
              </button>
            }
          </div>
          @if (feed.value(); as f) {
            @if (f.active) {
              <p class="muted small">
                A feed URL is live
                {{ f.last_read_at ? '; a calendar app last read it ' + ago(f.last_read_at) : '' }}.
              </p>
            }
          }
        } @else {
          <p class="muted">Viewers can read the calendar here. A trader makes a feed URL.</p>
        }
      </section>

      <section aria-labelledby="push-title">
        <h3 id="push-title">Push to Google Calendar</h3>
        @for (p of push.value() ?? []; track p.provider) {
          @if (!p.available) {
            <p class="muted">{{ p.unavailable_reason }}</p>
          } @else if (!p.connected) {
            <p class="muted">
              Stonks writes your earnings and ex-dividend dates into a calendar you pick, after each
              daily calendar refresh, so changes show within minutes. You can take the access back
              here or in your Google account.
            </p>
            @if (canManage()) {
              <button type="button" class="btn" (click)="connect(p.provider)" [disabled]="busy()">
                Connect {{ p.label }}
              </button>
            }
          } @else {
            <p>
              Connected{{ p.calendar_name ? ', writing to ' + p.calendar_name : '' }}.
              @if (p.last_push_at) {
                <span class="muted">Last push {{ ago(p.last_push_at) }}.</span>
              }
            </p>
            @if (p.last_error) {
              <p class="warn" role="alert">The last push failed: {{ p.last_error }}</p>
            }
            <div class="actions">
              <label class="pick">
                <span>Calendar</span>
                <select
                  [value]="p.calendar_id ?? ''"
                  (focus)="loadCalendars()"
                  (change)="choose($any($event.target).value)"
                >
                  <option value="" disabled>Pick a calendar</option>
                  @if (p.calendar_id && !calendars().length) {
                    <option [value]="p.calendar_id">{{ p.calendar_name }}</option>
                  }
                  @for (c of calendars(); track c.id) {
                    <option [value]="c.id">{{ c.name }}{{ c.primary ? ' (main)' : '' }}</option>
                  }
                </select>
              </label>
              <button
                type="button"
                class="btn"
                (click)="pushNow()"
                [disabled]="busy() || !p.calendar_id"
              >
                Push now
              </button>
              <button
                type="button"
                class="btn btn-tertiary"
                (click)="disconnect()"
                [disabled]="busy()"
              >
                Disconnect
              </button>
            </div>
          }
        }
      </section>
      @if (error(); as e) {
        <p class="warn" role="alert">{{ e }}</p>
      }
    </details>
  `,
  styles: `
    :host {
      display: block;
    }
    .subscribe {
      border-top: 1px solid var(--rule);
      border-bottom: 1px solid var(--rule);
      padding: var(--space-3) 0;
    }
    summary {
      cursor: pointer;
      min-height: 44px;
      display: flex;
      align-items: center;
    }
    summary h2 {
      display: inline;
      font-size: var(--text-md);
      margin: 0;
    }
    section {
      display: grid;
      gap: var(--space-2);
      margin-top: var(--space-4);
    }
    h3 {
      font-size: var(--text-sm);
      margin: 0;
    }
    .url {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
      align-items: center;
    }
    code {
      overflow-wrap: anywhere;
      font-size: var(--text-sm);
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
      align-items: end;
    }
    .actions .btn {
      min-height: 44px;
    }
    .pick {
      display: grid;
      gap: var(--space-1);
    }
    .pick select {
      min-height: 44px;
    }
    .muted {
      color: var(--ink-2);
    }
    .small {
      font-size: var(--text-sm);
    }
    .warn {
      color: var(--neg, var(--ink));
    }
  `,
})
export class CalendarSubscribe {
  private readonly api = inject(CalendarsService);
  private readonly session = inject(SessionService);
  private readonly route = inject(ActivatedRoute, { optional: true });

  protected readonly canManage = computed(() => this.session.can('notifications.manage'));
  protected readonly feed = resource({ loader: () => this.api.feed() });
  protected readonly push = resource({ loader: () => this.api.pushStatus() });
  protected readonly created = signal<CalendarFeedCreated | null>(null);
  protected readonly calendars = signal<PushCalendarView[]>([]);
  protected readonly busy = signal(false);
  protected readonly error = signal<string | null>(null);
  protected readonly outcome = computed(() => {
    const q = this.route?.snapshot.queryParamMap;
    return q ? pushOutcome(q.get('push'), q.get('reason')) : null;
  });

  protected url(made: CalendarFeedCreated): string {
    return feedUrl(made.path, made.url, window.location.origin);
  }

  protected google(made: CalendarFeedCreated): string {
    return googleSubscribeUrl(this.url(made));
  }

  protected webcal(made: CalendarFeedCreated): string {
    return webcalUrl(this.url(made));
  }

  protected ago(at: string): string {
    return formatAgo(at);
  }

  private async act(work: () => Promise<unknown>): Promise<void> {
    this.busy.set(true);
    this.error.set(null);
    try {
      await work();
    } catch (err) {
      this.error.set(errorMessage(err));
    } finally {
      this.busy.set(false);
    }
  }

  protected makeFeed(): Promise<void> {
    return this.act(async () => {
      this.created.set(await this.api.createFeed());
      this.feed.reload();
    });
  }

  protected stopFeed(): Promise<void> {
    return this.act(async () => {
      await this.api.revokeFeed();
      this.created.set(null);
      this.feed.reload();
    });
  }

  protected connect(provider: string): Promise<void> {
    return this.act(async () => {
      const started = await this.api.startPush(provider);
      window.location.assign(started.url);
    });
  }

  protected loadCalendars(): Promise<void> {
    if (this.calendars().length) return Promise.resolve();
    return this.act(async () => this.calendars.set(await this.api.pushCalendars()));
  }

  protected choose(id: string): Promise<void> {
    return this.act(async () => {
      await this.api.choosePushCalendar(id);
      this.push.reload();
    });
  }

  protected pushNow(): Promise<void> {
    return this.act(async () => {
      await this.api.runPush();
      this.push.reload();
    });
  }

  protected disconnect(): Promise<void> {
    return this.act(async () => {
      await this.api.disconnectPush();
      this.calendars.set([]);
      this.push.reload();
    });
  }
}
