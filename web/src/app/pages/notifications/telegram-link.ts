import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  effect,
  inject,
  output,
  resource,
  signal,
} from '@angular/core';

import type { TelegramLinkCodeView } from '../../api/models';
import { TelegramService } from '../../api/telegram.service';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { formatDate, formatTime } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { BusyButton } from '../../shared/ui/busy-button';
import { OneTimeSecret } from '../../shared/ui/one-time-secret';
import { PermissionNote } from '../../shared/ui/permission-note';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';

const PRIVACY = msg(
  'Telegram bot chats are not end-to-end encrypted. If you ask the bot for positions or today, your holdings and profit or loss appear in that chat.',
);

/** A t.me link to the bot, or null when the server does not know its name. */
export function botLink(username: string | null | undefined): string | null {
  const name = username?.replace(/^@/, '').trim();
  return name && /^[A-Za-z0-9_]{3,64}$/.test(name) ? `https://t.me/${name}` : null;
}

/**
 * The bot's link with the code in it: Telegram opens the chat with a Start
 * button that sends `/start CODE`, so nobody copies or types the code.
 */
export function startLink(bot: string | null, code: string | null | undefined): string | null {
  return bot && code ? `${bot}?start=${encodeURIComponent(code)}` : null;
}

/**
 * Alert settings, Telegram: whether your chat is linked, a one-time code to link
 * it (shown once; one tap opens the bot with it, or it goes to the bot as
 * `/link CODE`), and unlinking. Coming back from Telegram reads the link again. A linked
 * chat gets your notifications and can ask the bot for status, positions and
 * signals, and stop trading.
 */
@Component({
  selector: 'app-telegram-link',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BusyButton,
    OneTimeSecret,
    PermissionNote,
    StatusPill,
    LoadingState,
    ErrorState,
    TranslatePipe,
  ],
  template: `
    <section class="panel" aria-labelledby="telegram-title">
      <div class="panel-head">
        <h3 id="telegram-title">Telegram</h3>
        @if (link.hasValue()) {
          <app-status-pill
            [status]="link.value().linked ? 'active' : 'idle'"
            [label]="link.value().linked ? ('Linked' | t) : ('Not linked' | t)"
            [tone]="link.value().linked ? 'positive' : 'neutral'"
          />
        }
      </div>
      <div class="panel-body body">
        @if (link.error(); as err) {
          <app-error-state
            [title]="'Could not read your Telegram link' | t"
            [error]="err"
            (retry)="link.reload()"
          />
        } @else if (!link.hasValue()) {
          <app-loading-state [label]="'Loading your Telegram link' | t" [rows]="2" />
        } @else {
          @let l = link.value();
          @if (!l.bot_configured) {
            <p class="lead">
              {{
                'This server has no Telegram bot yet, so nothing can be sent there. An admin can add one.'
                  | t
              }}
            </p>
            @if (isAdmin()) {
              <p class="hint">
                {{
                  "For admins: the Telegram section of the operations guide has the steps. You make a bot with BotFather, put its token in the server's environment and restart the server. Each person then links their own chat here."
                    | t
                }}
              </p>
            }
          } @else if (l.bot_refused) {
            <p class="lead" data-telegram="refused">
              {{
                "Telegram is unavailable right now: it refused this server's bot. Nothing is sent there until an admin fixes it."
                  | t
              }}
            </p>
            @if (isAdmin()) {
              <p class="hint">
                {{
                  "For admins: Telegram says the bot token is wrong or was revoked. Put a working token in the server's environment and restart the server. The Health page shows it too."
                    | t
                }}
              </p>
            }
            @if (l.linked) {
              <div class="actions">
                <button
                  type="button"
                  class="btn btn-danger"
                  [disabled]="!canManage()"
                  [appBusy]="busy()"
                  (click)="unlink()"
                >
                  {{ 'Unlink Telegram' | t }}
                </button>
              </div>
            }
          } @else if (l.linked) {
            <p class="lead">
              {{ 'Your notifications also go to' | t }}
              <strong>{{ l.username ? '@' + l.username : ('your Telegram chat' | t) }}</strong>{{
                l.linked_at ? ', ' + ('linked on {date}' | t: { date: day(l.linked_at) }) : ''
              }}.
            </p>
            @if (l.bot_enabled) {
              <p class="hint">
                {{
                  'In the chat, ask for status, today, positions or signals, or stop trading. Resuming trading works only here in the console.'
                    | t
                }}
              </p>
            }
            <p class="hint privacy" data-telegram="privacy">{{ privacy | t }}</p>
            <div class="actions">
              <button
                type="button"
                class="btn btn-danger"
                [disabled]="!canManage()"
                [appBusy]="busy()"
                (click)="unlink()"
              >
                {{ 'Unlink Telegram' | t }}
              </button>
              <app-permission-note permission="notifications.self" />
            </div>
          } @else {
            <p class="lead">
              {{
                'Link your Telegram chat to get your notifications there. Make a code, then send it to the bot.'
                  | t
              }}
            </p>
            <p class="hint privacy" data-telegram="privacy">{{ privacy | t }}</p>
            @if (code(); as c) {
              <app-one-time-secret
                [values]="['/link ' + c.code]"
                [label]="'Link message' | t"
                [warning]="
                  'Shown once. Send this to the bot before {time}.'
                    | t: { time: time(c.expires_at) }
                "
              />
              @if (start(); as href) {
                <a
                  class="btn btn-primary open-bot"
                  [href]="href"
                  target="_blank"
                  rel="noopener noreferrer"
                  >{{ 'Open Telegram' | t }}</a
                >
                <p class="hint">
                  {{
                    'Tap Start in the chat with {bot}, then come back here. Telegram on another device? Send it the message above.'
                      | t: { bot: '@' + botName() }
                  }}
                </p>
              } @else {
                <ol class="steps">
                  <li>{{ "Ask your admin for the bot's name." | t }}</li>
                  <li>{{ 'Send the message above in a private chat.' | t }}</li>
                  <li>{{ 'Come back and check the link.' | t }}</li>
                </ol>
              }
              <div class="actions">
                <button
                  type="button"
                  class="btn"
                  [class.btn-primary]="!start()"
                  (click)="checkLink()"
                >
                  {{ 'Check the link' | t }}
                </button>
                <button type="button" class="btn" [appBusy]="busy()" (click)="makeCode()">
                  {{ 'New code' | t }}
                </button>
              </div>
            } @else {
              <div class="actions">
                <button
                  type="button"
                  class="btn btn-primary"
                  [disabled]="!canManage()"
                  [appBusy]="busy()"
                  (click)="makeCode()"
                >
                  {{ 'Get a link code' | t }}
                </button>
                <app-permission-note permission="notifications.self" />
              </div>
            }
            @if (!l.bot_enabled) {
              <p class="hint">
                {{ 'The bot sends notifications here, but does not answer messages.' | t }}
              </p>
            }
          }
        }
      </div>
    </section>
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    .body {
      display: grid;
      gap: var(--space-3);
    }
    .lead {
      max-width: var(--measure);
      color: var(--ink-2);
      overflow-wrap: anywhere;
    }
    .hint {
      max-width: var(--measure);
      color: var(--muted);
      font-size: var(--text-sm);
    }
    .steps {
      display: grid;
      gap: var(--space-1);
      margin: 0;
      padding-left: var(--space-5);
      font-size: var(--text-sm);
    }
    .open-bot {
      justify-self: start;
      min-height: var(--touch-min);
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
    }
  `,
})
export class TelegramLink {
  /** REQ-NOTIF-TG-10: what a linked chat reveals, said before and after linking. */
  protected readonly privacy = PRIVACY;
  private readonly api = inject(TelegramService);
  private readonly session = inject(SessionService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);

  protected readonly link = resource({ loader: () => this.api.status() });
  /** The chat just got linked (the setup guide ticks its step). */
  readonly linked = output<void>();
  /** The code just made. Kept only while this panel lives. */
  protected readonly code = signal<TelegramLinkCodeView | null>(null);
  protected readonly busy = signal(false);
  protected readonly isAdmin = computed(() => this.session.isAdmin());
  protected readonly canManage = computed(() => this.session.can('notifications.self'));

  protected readonly botName = computed(() => {
    const fromCode = this.code()?.bot_username;
    const fromLink = this.link.hasValue() ? this.link.value().bot_username : null;
    return (fromCode ?? fromLink ?? '').replace(/^@/, '');
  });
  protected readonly start = computed(() => startLink(botLink(this.botName()), this.code()?.code));

  constructor() {
    let before: boolean | null = null;
    effect(() => {
      if (!this.link.hasValue()) return;
      const now = this.link.value().linked;
      if (now && before === false) this.linked.emit();
      before = now;
    });
    // Back from Telegram (another app on a phone, another window on a
    // computer): see whether the chat got linked, without asking for a tap.
    const back = () => {
      if (document.visibilityState === 'visible' && this.waiting()) this.link.reload();
    };
    document.addEventListener('visibilitychange', back);
    window.addEventListener('focus', back);
    inject(DestroyRef).onDestroy(() => {
      document.removeEventListener('visibilitychange', back);
      window.removeEventListener('focus', back);
    });
  }

  /** A code is out and the chat is not linked yet. */
  private waiting(): boolean {
    return !!this.code() && this.link.hasValue() && !this.link.value().linked;
  }

  protected day(v: string): string {
    return formatDate(v);
  }
  protected time(v: string): string {
    return formatTime(v);
  }

  async makeCode(): Promise<void> {
    this.busy.set(true);
    try {
      this.code.set(await this.api.createCode());
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
    }
  }

  protected checkLink(): void {
    this.link.reload();
  }

  async unlink(): Promise<void> {
    const ok = await this.confirm.confirm({
      title: t('Unlink Telegram?'),
      message: t('Your notifications stop going to Telegram, and the bot stops answering you.'),
      confirmLabel: t('Unlink'),
      tone: 'danger',
    });
    if (!ok) return;
    this.busy.set(true);
    try {
      await this.api.unlink();
      this.code.set(null);
      this.toasts.success(t('Unlinked Telegram.'));
      this.link.reload();
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
    }
  }
}
