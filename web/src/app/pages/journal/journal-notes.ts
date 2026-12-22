import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  resource,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { JournalService } from '../../api/journal.service';
import type { SubjectNoteView } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { formatDateTime } from '../../core/format/format';
import { errorMessage } from '../../core/http/api-error';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { WriteError } from '../../shared/ui/figure-notes';
import { PermissionNote } from '../../shared/ui/permission-note';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';

/** One subject in the filter: a ticker, or a playbook by its name. */
export interface NoteSubject {
  key: string;
  label: string;
  count: number;
}

const FENCE = /^\s*(`{3,}|~{3,})/;

/**
 * A saved answer as plain words. The chat's markdown bundle loads with the
 * chat page only (CHAT-PERF-11), so the journal drops the marks and keeps
 * the text: links keep their words, code keeps its lines, list items get a
 * bullet. Open in chat shows the answer formatted.
 */
export function notePlainText(markdown: string): string {
  const out: string[] = [];
  for (const line of markdown.replace(/\r\n?/g, '\n').split('\n')) {
    if (FENCE.test(line)) continue;
    out.push(
      line
        .replace(/^\s{0,3}#{1,6}\s+/, '')
        .replace(/^\s*>\s?/, '')
        .replace(/^\s*[-*+]\s+/, '• ')
        .replace(/!?\[([^\]]*)\]\([^)]*\)/g, '$1')
        .replace(/(\*\*|__)(.+?)\1/g, '$2')
        .replace(/(^|[^\w*])[*_]([^*_\s][^*_]*?)[*_](?=[^\w*]|$)/g, '$1$2')
        .replace(/`+([^`]*)`+/g, '$1'),
    );
  }
  return out.join('\n').trim();
}

/** The subjects your notes are on, most notes first, then by name. */
export function noteSubjects(notes: readonly SubjectNoteView[]): NoteSubject[] {
  const by = new Map<string, NoteSubject>();
  for (const n of notes) {
    const key = `${n.subject_kind}:${n.subject}`;
    const found = by.get(key);
    if (found) found.count += 1;
    else by.set(key, { key, label: n.subject_name, count: 1 });
  }
  return [...by.values()].sort((a, b) => b.count - a.count || a.label.localeCompare(b.label));
}

/**
 * Notes on tickers and playbooks (CHAT-MSG-10): answers saved from the
 * assistant with Save to journal, each with the time of its data, what its
 * figures were checked against and a way back to the chat.
 */
@Component({
  selector: 'app-journal-notes',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    TranslatePipe,
    RouterLink,
    EmptyState,
    ErrorState,
    LoadingState,
    WriteError,
    PermissionNote,
  ],
  styleUrl: './journal.scss',
  template: `
    <section class="page-section" aria-labelledby="jn-title">
      <header class="section-head">
        <h2 id="jn-title">
          {{ 'Notes' | t }}
          @if (notes.hasValue()) {
            <span class="count num">{{ notes.value().length }}</span>
          }
        </h2>
      </header>
      <p class="lead">
        {{
          'Answers you saved from the assistant, on a ticker or a playbook. Use Save to journal under an answer to add one.'
            | t
        }}
      </p>
      @if (!canWrite()) {
        <app-permission-note permission="portfolio.manage" />
      }

      @if (notes.error(); as err) {
        <app-error-state
          [title]="'Could not load your notes' | t"
          [error]="err"
          (retry)="notes.reload()"
        />
      } @else if (!notes.hasValue()) {
        <app-loading-state [label]="'Loading your notes' | t" [rows]="3" />
      } @else if (notes.value().length === 0) {
        <app-empty-state
          [title]="'No notes yet' | t"
          [message]="'Ask the assistant about a ticker or a setup, then save the answer here.' | t"
        />
      } @else {
        @if (subjects().length > 1) {
          <div class="field jn-filter">
            <label for="jn-subject">{{ 'Show notes on' | t }}</label>
            <select
              id="jn-subject"
              class="input"
              [value]="subject()"
              (change)="subject.set($any($event.target).value)"
            >
              <option value="">{{ 'Every ticker and playbook' | t }}</option>
              @for (s of subjects(); track s.key) {
                <option [value]="s.key" [selected]="s.key === subject()">
                  {{ s.label }} ({{ s.count }})
                </option>
              }
            </select>
          </div>
        }
        <app-write-error [message]="deleteFailed()" />
        <ul class="jn-list">
          @for (n of shown(); track n.id) {
            <li>
              <article class="jn-note" [attr.aria-labelledby]="'jn-' + n.id">
                <header class="jn-head">
                  <p class="pb-name" [id]="'jn-' + n.id">
                    <span class="pb-chip" [class.jn-ticker]="n.subject_kind === 'ticker'">{{
                      n.subject_name
                    }}</span>
                    <span class="muted">
                      {{ 'Saved' | t }} <span class="num">{{ when(n.created_at) }}</span>
                    </span>
                  </p>
                  @if (canWrite()) {
                    @if (confirming() === n.id) {
                      <span class="jn-confirm">
                        <button
                          type="button"
                          class="btn btn-compact"
                          [disabled]="busy()"
                          (click)="remove(n)"
                        >
                          {{ 'Delete for good' | t }}
                        </button>
                        <button
                          type="button"
                          class="btn btn-compact"
                          (click)="confirming.set(null)"
                        >
                          {{ 'Keep' | t }}
                        </button>
                      </span>
                    } @else {
                      <button
                        type="button"
                        class="btn btn-compact"
                        [disabled]="busy()"
                        [attr.aria-label]="
                          'Delete the note on {name}' | t: { name: n.subject_name }
                        "
                        (click)="confirming.set(n.id)"
                      >
                        {{ 'Delete' | t }}
                      </button>
                    }
                  }
                </header>
                <p class="jn-body jn-plain">{{ plain(n.body) }}</p>
                <footer class="jn-foot muted">
                  @if (n.as_of) {
                    <p>
                      {{ 'Data as of' | t }} <span class="num">{{ when(n.as_of) }}</span>
                    </p>
                  }
                  @if (n.sources.length) {
                    <p>
                      {{ 'Checked against' | t }}:
                      @for (s of n.sources; track $index; let last = $last) {
                        <span class="num">{{ s.key || s.tool }}</span>{{ last ? '' : ', ' }}
                      }
                    </p>
                  }
                  @if (n.conversation_id) {
                    <p>
                      <a
                        [routerLink]="['/assistant', n.conversation_id]"
                        [queryParams]="n.message_id ? { m: n.message_id } : {}"
                        >{{ 'Open the chat' | t }}</a
                      >
                    </p>
                  }
                </footer>
              </article>
            </li>
          }
        </ul>
      }
    </section>
  `,
})
export class JournalNotes {
  private readonly journal = inject(JournalService);
  private readonly session = inject(SessionService);
  private readonly toasts = inject(ToastService);

  protected readonly canWrite = computed(() => this.session.can('portfolio.manage'));
  protected readonly busy = signal(false);
  protected readonly deleteFailed = signal<string | null>(null);
  /** The note whose Delete waits for a second press. */
  protected readonly confirming = signal<string | null>(null);
  /** The picked subject (`kind:subject`), or empty for every note. */
  protected readonly subject = signal('');

  protected readonly notes = resource({ loader: () => this.journal.notes() });
  protected readonly subjects = computed(() =>
    this.notes.hasValue() ? noteSubjects(this.notes.value()) : [],
  );
  protected readonly shown = computed(() => {
    if (!this.notes.hasValue()) return [];
    const pick = this.subject();
    const all = this.notes.value();
    return pick ? all.filter((n) => `${n.subject_kind}:${n.subject}` === pick) : all;
  });

  protected readonly plain = notePlainText;

  protected when(iso: string): string {
    return formatDateTime(iso);
  }

  protected async remove(n: SubjectNoteView): Promise<void> {
    this.deleteFailed.set(null);
    this.busy.set(true);
    try {
      await this.journal.deleteNote(n.id);
      this.toasts.success(t('Deleted the note on {name}.', { name: n.subject_name }));
      this.confirming.set(null);
      if (this.shown().length === 1) this.subject.set('');
      this.notes.reload();
    } catch (err) {
      this.deleteFailed.set(errorMessage(err));
    } finally {
      this.busy.set(false);
    }
  }
}
