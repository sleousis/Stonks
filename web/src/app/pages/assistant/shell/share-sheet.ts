import { DOCUMENT, Location } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  effect,
  inject,
  input,
  signal,
  untracked,
  output,
} from '@angular/core';

import {
  AssistantConversationsService,
  type ChatShare,
} from '../../../api/assistant-conversations.service';
import { formatDateTime } from '../../../core/format/format';
import { errorMessage } from '../../../core/http/api-error';
import { msg, t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { ToastService } from '../../../core/notify/toast.service';
import { OneTimeSecret } from '../../../shared/ui/one-time-secret';
import { PanelSheet } from './panel-sheet';

/** The line under a working link: when it was made and what it shows. */
export function shareLine(s: ChatShare): string {
  const what = s.messages === 1 ? t('1 message') : t('{n} messages', { n: String(s.messages) });
  return s.showToolData
    ? t('Shared {when}. {what}, with tool details.', { when: formatDateTime(s.createdAt), what })
    : t('Shared {when}. {what}, tool details hidden.', { when: formatDateTime(s.createdAt), what });
}

/**
 * Share a read-only link to one chat (CHAT-LIST-9). The link opens for
 * people signed in to this Stonks and shows the chat as it is now, with
 * account numbers masked; tool details stay hidden unless the owner
 * includes them. The link is shown once. A new link replaces the old one
 * and Stop sharing closes it at once.
 */
@Component({
  selector: 'app-share-sheet',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, PanelSheet, OneTimeSecret],
  template: `
    <app-panel-sheet [open]="open()" [title]="'Share a read-only link' | t" (dismiss)="close()">
      <p class="intro">
        {{
          'People signed in to this Stonks can read the chat as it is now. Later messages and your files stay private, and account numbers are masked.'
            | t
        }}
      </p>
      @if (failed()) {
        <div class="callout" data-tone="loss" role="alert">
          <p>{{ failed() }}</p>
          <button type="button" class="btn btn-compact" (click)="load()">
            {{ 'Retry' | t }}
          </button>
        </div>
      } @else if (loading()) {
        <p class="about" role="status">{{ 'Checking the link' | t }}</p>
      } @else {
        @if (link(); as url) {
          <app-one-time-secret [values]="[url]" [label]="linkLabel" [warning]="linkWarning" />
        }
        @if (share(); as s) {
          <p class="state" role="status">{{ line(s) }}</p>
        }
        <div class="row">
          <div class="what">
            <span class="name" id="share-tools">{{ 'Include tool details' | t }}</span>
            <span class="about">{{
              'What the assistant looked up and got back, with account numbers masked.' | t
            }}</span>
          </div>
          <button
            type="button"
            class="switch-control"
            role="switch"
            aria-labelledby="share-tools"
            [attr.aria-checked]="withTools()"
            [disabled]="busy()"
            (click)="withTools.set(!withTools())"
          >
            <span class="track"><span class="thumb"></span></span>
          </button>
        </div>
        <div class="actions">
          <button
            type="button"
            class="btn btn-primary"
            [disabled]="busy()"
            [attr.aria-busy]="busy()"
            (click)="make()"
          >
            {{ share() ? ('Make a new link' | t) : ('Make link' | t) }}
          </button>
          @if (share()) {
            <button type="button" class="btn btn-danger" [disabled]="busy()" (click)="stop()">
              {{ 'Stop sharing' | t }}
            </button>
          }
        </div>
        @if (share()) {
          <p class="about">{{ 'A new link stops the old one from working.' | t }}</p>
        }
      }
    </app-panel-sheet>
  `,
  styles: `
    :host {
      display: contents;
    }
    .intro {
      margin: 0 0 var(--space-4);
      max-width: 60ch;
    }
    .about,
    .state {
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .state {
      margin: var(--space-3) 0 0;
    }
    .row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-3);
      min-height: var(--row-h);
      margin-top: var(--space-3);
      padding: var(--space-2) 0;
      border-top: 1px solid var(--rule);
      border-bottom: 1px solid var(--rule);
    }
    .what {
      display: grid;
      gap: 2px;
    }
    .name {
      font-weight: var(--weight-medium);
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
      margin: var(--space-4) 0 var(--space-2);
    }
  `,
})
export class ShareSheet {
  private readonly api = inject(AssistantConversationsService);
  private readonly toasts = inject(ToastService);
  private readonly doc = inject(DOCUMENT);
  private readonly location = inject(Location);

  readonly open = input(false);
  readonly conversationId = input<string | null>(null);
  readonly dismiss = output<void>();

  readonly share = signal<ChatShare | null>(null);
  /** The full link, only right after making it: it is never shown again. */
  readonly link = signal<string | null>(null);
  readonly withTools = signal(false);
  readonly loading = signal(false);
  readonly busy = signal(false);
  readonly failed = signal<string | null>(null);
  protected readonly line = shareLine;
  protected readonly linkLabel = msg('Share link');
  protected readonly linkWarning = msg('Copy the link now. It is shown only once.');

  constructor() {
    effect(() => {
      const id = this.conversationId();
      if (this.open() && id) untracked(() => void this.load());
    });
  }

  async load(): Promise<void> {
    const id = this.conversationId();
    if (!id) return;
    this.failed.set(null);
    this.link.set(null);
    this.share.set(null);
    this.loading.set(true);
    try {
      const s = await this.api.shareState(id);
      if (id !== this.conversationId()) return;
      this.share.set(s);
      this.withTools.set(s?.showToolData ?? false);
    } catch (err) {
      if (id === this.conversationId()) this.failed.set(errorMessage(err));
    } finally {
      if (id === this.conversationId()) this.loading.set(false);
    }
  }

  async make(): Promise<void> {
    const id = this.conversationId();
    if (!id || this.busy()) return;
    this.busy.set(true);
    try {
      const made = await this.api.share(id, this.withTools());
      if (id !== this.conversationId()) return;
      this.share.set({ ...made, path: undefined });
      this.link.set(made.path ? this.absolute(made.path) : null);
    } catch (err) {
      this.toasts.error(errorMessage(err), t('Could not make the link'));
    } finally {
      this.busy.set(false);
    }
  }

  async stop(): Promise<void> {
    const id = this.conversationId();
    if (!id || this.busy()) return;
    this.busy.set(true);
    try {
      await this.api.unshare(id);
      if (id === this.conversationId()) {
        this.share.set(null);
        this.link.set(null);
      }
      this.toasts.success(t('The link no longer works.'));
    } catch (err) {
      this.toasts.error(errorMessage(err), t('Could not stop sharing'));
    } finally {
      this.busy.set(false);
    }
  }

  protected close(): void {
    this.link.set(null);
    this.dismiss.emit();
  }

  private absolute(path: string): string {
    return this.doc.location.origin + this.location.prepareExternalUrl(path);
  }
}
