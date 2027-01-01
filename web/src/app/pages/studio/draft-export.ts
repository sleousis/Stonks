import { DOCUMENT } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  output,
  resource,
  signal,
} from '@angular/core';

import { StudioService } from '../../api/studio.service';
import { formatDateTime } from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { CopyButton } from '../../shared/ui/copy-button';
import { saveFile } from '../../shared/ui/export-button';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { say } from './flow/flow-model';

/** A file name every system takes, from the strategy's name in any alphabet. */
export function fileName(name: string): string {
  const plain = name
    .normalize('NFC')
    .replace(/[^\p{L}\p{N}]+/gu, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 60);
  return `${plain || 'strategy'}.stonks.json`;
}

/**
 * What goes along before a strategy leaves as a file (REQ-FLOW-SHARE-3):
 * the stocks typed, the reason it should work, and the notes only when the
 * person asks. A private list goes as a number of names.
 */
@Component({
  selector: 'app-draft-export',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '(keydown.escape)': 'closed.emit()' },
  imports: [CopyButton, ErrorState, LoadingState, TranslatePipe],
  template: `
    <section class="sheet-box" aria-labelledby="export-title">
      <h2 id="export-title" tabindex="-1">{{ 'Export or send a copy' | t }}</h2>
      @if (preview.error(); as err) {
        <app-error-state
          [title]="'Could not read what would go along' | t"
          [error]="err"
          (retry)="preview.reload()"
        />
      } @else if (!preview.hasValue()) {
        <app-loading-state [label]="'Reading what would go along' | t" [rows]="3" />
      } @else {
        @let p = preview.value();
        <div class="two">
          <div>
            <h3>{{ 'Goes along' | t }}</h3>
            <dl>
              <div>
                <dt>{{ 'Name and every block' | t }}</dt>
                <dd>{{ p.name }}</dd>
              </div>
              @if (p.typed_names.length) {
                <div>
                  <dt>{{ 'Stocks you typed' | t }}</dt>
                  <dd class="num">{{ p.typed_names.join(', ') }}</dd>
                </div>
              }
              @for (l of p.private_lists; track l.block) {
                <div>
                  <dt>{{ 'A list' | t }}</dt>
                  <dd>{{ say(l.text) }}</dd>
                </div>
              }
              @if (p.hypothesis) {
                <div>
                  <dt>{{ 'Why it should work' | t }}</dt>
                  <dd>{{ p.hypothesis }}</dd>
                </div>
              }
              <div>
                <dt>{{ 'How often it was checked' | t }}</dt>
                <dd>{{ checksText() }}</dd>
              </div>
            </dl>
            @if (p.notes.trim()) {
              <label class="check">
                <input
                  type="checkbox"
                  id="export-notes"
                  [checked]="notes()"
                  (change)="notes.set($any($event.target).checked)"
                />
                <span>
                  {{ 'Send my notes along too' | t }}
                  <span class="quote">{{ p.notes }}</span>
                </span>
              </label>
            }
          </div>
          <div>
            <h3>{{ 'Never goes along' | t }}</h3>
            <ul>
              <li>{{ 'Earlier versions' | t }}</li>
              <li>{{ 'Results of tests and trials' | t }}</li>
              <li>{{ 'Your account, portfolios and orders' | t }}</li>
              <li>{{ 'The stocks in a private list' | t }}</li>
            </ul>
          </div>
        </div>
      }
      @if (sent(); as s) {
        <div class="link" role="status">
          <p>
            <strong>{{ 'The link is ready.' | t }}</strong>
            {{
              'Pass it to one other member of this server. It opens once, until {when}. You see it only now.'
                | t: { when: s.until }
            }}
          </p>
          <code>{{ s.url }}</code>
          <div class="actions">
            <app-copy-button [text]="s.url" [label]="'Link' | t" />
            <button type="button" class="btn" id="copy-stop" [disabled]="busy()" (click)="stop()">
              {{ 'Stop the link' | t }}
            </button>
          </div>
        </div>
      }
      <div class="actions">
        <button type="button" class="btn" (click)="closed.emit()">
          {{ (sent() ? 'Done' : 'Cancel') | t }}
        </button>
        <button
          type="button"
          class="btn"
          id="copy-send"
          [disabled]="busy() || !preview.hasValue()"
          (click)="send()"
        >
          {{ (sent() ? 'Make another link' : 'Send to another member') | t }}
        </button>
        <button
          type="button"
          class="btn btn-primary"
          id="export-save"
          [disabled]="busy() || !preview.hasValue()"
          [attr.aria-busy]="busy()"
          (click)="save()"
        >
          {{ busy() ? ('Preparing file' | t) : ('Save the file' | t) }}
        </button>
      </div>
    </section>
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: block;
      margin-bottom: var(--space-6);
    }
    section {
      display: grid;
      gap: var(--space-4);
      padding: var(--space-4);
    }
    h2 {
      font-size: var(--text-section);
    }
    h3 {
      margin-bottom: var(--space-2);
      font-size: var(--text-md);
    }
    .two {
      display: grid;
      gap: var(--space-5) var(--space-8);
      @include bp.from-tablet {
        grid-template-columns: minmax(0, 3fr) minmax(0, 2fr);
      }
      > div {
        min-width: 0;
      }
    }
    dl {
      margin: 0;
      div {
        padding: var(--space-2) 0;
        border-top: 1px solid var(--rule);
      }
    }
    dt {
      font-size: var(--text-sm);
      color: var(--ink-2);
    }
    dd {
      margin: 0;
      max-width: 65ch;
      overflow-wrap: anywhere;
    }
    .num {
      font-family: var(--font-mono);
      font-size: var(--text-sm);
    }
    ul {
      display: grid;
      gap: var(--space-2);
      margin: 0;
      padding-left: var(--space-4);
      color: var(--ink-2);
    }
    .check {
      align-items: flex-start;
      margin-top: var(--space-2);
      input {
        flex: none;
        margin-top: 3px;
      }
    }
    .quote {
      display: block;
      max-width: 65ch;
      font-size: var(--text-sm);
      color: var(--muted);
      white-space: pre-line;
      overflow-wrap: anywhere;
    }
    .link {
      display: grid;
      gap: var(--space-2);
      p {
        max-width: 65ch;
        margin: 0;
      }
      code {
        padding: var(--space-2) var(--space-3);
        border-radius: var(--radius-md);
        background: var(--sunk);
        font-size: var(--text-sm);
        overflow-wrap: anywhere;
      }
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
    }
  `,
})
export class DraftExport {
  private readonly studio = inject(StudioService);
  private readonly toasts = inject(ToastService);
  private readonly doc = inject(DOCUMENT);

  readonly draftId = input.required<string>();
  readonly ensureSaved = input<() => Promise<boolean>>(() => Promise.resolve(true));
  readonly closed = output<void>();

  protected readonly say = say;
  protected readonly notes = signal(false);
  protected readonly busy = signal(false);
  protected readonly preview = resource({
    params: () => ({ id: this.draftId() }),
    loader: async ({ params }) => {
      await this.ensureSaved()();
      return this.studio.exportPreview(params.id);
    },
  });

  protected readonly checksText = computed(() => {
    if (!this.preview.hasValue()) return '';
    const { signed, n_checks: n } = this.preview.value();
    if (!signed) {
      return t(
        'This server has no signing key, so whoever opens the file reads “Earlier checks unknown”.',
      );
    }
    return n === 1
      ? t('1 check, signed by this server')
      : t('{n} checks, signed by this server', { n });
  });

  /** The link just made. It is never shown again (REQ-FLOW-SHARE-2). */
  protected readonly sent = signal<{ url: string; until: string } | null>(null);

  protected async send(): Promise<void> {
    if (this.busy() || !this.preview.hasValue()) return;
    this.busy.set(true);
    try {
      if (!(await this.ensureSaved()())) return;
      const { path, expires_at } = await this.studio.sendCopy(this.draftId(), this.notes());
      this.sent.set({
        url: new URL(path, this.doc.location.origin).href,
        until: formatDateTime(expires_at),
      });
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
    }
  }

  /** Every open link of this draft stops, so one passed on by mistake is safe. */
  protected async stop(): Promise<void> {
    if (this.busy()) return;
    this.busy.set(true);
    try {
      await this.studio.stopCopies(this.draftId());
      this.sent.set(null);
      this.toasts.success(t('The links of this strategy no longer open.'));
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
    }
  }

  protected async save(): Promise<void> {
    if (this.busy() || !this.preview.hasValue()) return;
    this.busy.set(true);
    const name = this.preview.value().name;
    try {
      // An edit made while this stood open belongs in the file too.
      if (!(await this.ensureSaved()())) return;
      const file = await this.studio.export(this.draftId(), this.notes());
      const blob = new Blob([JSON.stringify(file, null, 2)], { type: 'application/json' });
      saveFile(this.doc, { blob, filename: fileName(name) });
      this.toasts.success(t('Saved {name} as a file.', { name }));
      this.closed.emit();
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
    }
  }
}
