import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  linkedSignal,
  model,
  output,
  resource,
  signal,
} from '@angular/core';

import { JournalService } from '../../api/journal.service';
import { SessionService } from '../../core/auth/session.service';
import { formatDate, isoDay } from '../../core/format/format';
import { errorMessage } from '../../core/http/api-error';
import { t } from '../../core/i18n/translate';
import { ToastService } from '../../core/notify/toast.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { FirstView } from '../../shared/first-view';
import { BusyButton } from '../../shared/ui/busy-button';
import { WriteError } from '../../shared/ui/figure-notes';
import { PermissionNote } from '../../shared/ui/permission-note';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { DayNoteDrafts, type DayNoteText } from './day-note-drafts';

/**
 * One trading day's note (REQ-BOOKS-JRN-17): the plan before the session and
 * the review after it. The day starts as today or the day picked on the
 * calendar; saving both empty removes the note. Text not saved yet is kept
 * for its own day and portfolio, and the days that have some are named.
 */
@Component({
  selector: 'app-journal-day-note',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, PermissionNote, TranslatePipe, ErrorState, LoadingState, WriteError],
  styleUrl: './journal.scss',
  template: `
    <form class="day-note" (submit)="$event.preventDefault(); save()" novalidate>
      <h3 #title class="sub-title" tabindex="-1">{{ 'Day note' | t }}</h3>
      <div class="field">
        <label for="note-day">{{ 'Day' | t }}</label>
        <input
          id="note-day"
          class="input num"
          type="date"
          [max]="today"
          [value]="day()"
          (change)="pick($any($event.target).value)"
        />
      </div>
      @if (elsewhere().length) {
        <p class="kept" role="status">
          <span>{{ 'Not saved yet:' | t }}</span>
          @for (d of elsewhere(); track d) {
            <!-- The button goes once its day is open, so the focus moves on first. -->
            <button type="button" class="btn btn-compact" (click)="title.focus(); pick(d)">
              {{ dateText(d) }}
            </button>
          }
        </p>
      }
      <!-- A stored note that did not load is never saved over (REQ-BOOKS-X-5). -->
      @if (note.error(); as err) {
        <app-error-state
          [title]="'Could not load the note of this day' | t"
          [error]="err"
          (retry)="note.reload()"
        />
      } @else if (!note.hasValue()) {
        <app-loading-state [label]="'Loading the note of this day' | t" [rows]="2" />
      } @else {
        <div class="field">
          <label for="note-plan">{{ 'Plan before the session' | t }}</label>
          <textarea
            id="note-plan"
            class="input"
            rows="3"
            maxlength="4000"
            [disabled]="!canWrite()"
            [value]="plan()"
            (input)="write({ plan: $any($event.target).value })"
          ></textarea>
        </div>
        <div class="field">
          <label for="note-review">{{ 'Review after it' | t }}</label>
          <textarea
            id="note-review"
            class="input"
            rows="3"
            maxlength="4000"
            [disabled]="!canWrite()"
            [value]="review()"
            (input)="write({ review: $any($event.target).value })"
          ></textarea>
        </div>
        <div class="actions">
          <button type="submit" class="btn btn-primary" [disabled]="!canWrite()" [appBusy]="busy()">
            {{ 'Save note for {day}' | t: { day: dateText(day()) } }}
          </button>
          @if (draft()) {
            <span class="muted">{{ 'Unsaved changes' | t }}</span>
          }
          <app-permission-note permission="portfolio.manage" />
        </div>
        <app-write-error [message]="failed()" />
      }
    </form>
  `,
  styles: `
    .day-note {
      display: grid;
      gap: var(--space-3);
      margin-top: var(--space-4);
    }
    textarea {
      width: 100%;
      min-height: 5rem;
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
      align-items: center;
    }
    .actions .btn,
    .kept .btn {
      min-height: 44px;
    }
    .kept {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
      align-items: center;
      font-size: var(--text-sm);
    }
  `,
})
export class JournalDayNote {
  private readonly journal = inject(JournalService);
  private readonly ctx = inject(PortfolioContextService);
  private readonly session = inject(SessionService);
  private readonly toasts = inject(ToastService);
  private readonly drafts = inject(DayNoteDrafts);

  /** The day picked on the calendar or in the date field, if any. */
  readonly picked = model<string | null>(null);
  readonly saved = output<void>();

  protected readonly today = isoDay();
  protected readonly day = computed(() => this.picked() ?? this.today);
  /** The portfolio the note belongs to: empty for the default one, picked or not. */
  private readonly book = computed(() => {
    const id = this.ctx.selectedId();
    return id && !this.ctx.current()?.is_default ? id : '';
  });
  protected readonly canWrite = computed(() => this.session.can('portfolio.manage'));
  protected readonly busy = signal(false);
  /** Why the last save failed; gone when another day or portfolio is picked. */
  protected readonly failed = linkedSignal<string, string | null>({
    source: () => `${this.book()} ${this.day()}`,
    computation: () => null,
  });

  protected readonly note = resource({
    params: () => ({ portfolio: this.ctx.selectedId(), day: this.day() }),
    loader: ({ params }) => this.journal.dayNotes(params.day, params.day),
  });
  constructor() {
    // It stands on the first screen: hold that until this has answered (REQ-UX-PAGE-8).
    inject(FirstView, { optional: true })?.wait(this.note);
  }

  private readonly stored = computed<DayNoteText>(() => {
    const note = this.note.hasValue() ? this.note.value()[0] : undefined;
    return { plan: note?.plan ?? '', review: note?.review ?? '' };
  });
  /** What was typed for this day and not saved, if anything. */
  protected readonly draft = computed(() => this.drafts.get(this.book(), this.day()));
  private readonly text = computed(() => this.draft() ?? this.stored());
  protected readonly plan = computed(() => this.text().plan);
  protected readonly review = computed(() => this.text().review);
  /** The other days of this portfolio with unsaved text. */
  protected readonly elsewhere = computed(() =>
    this.drafts.days(this.book()).filter((d) => d !== this.day()),
  );
  protected readonly dateText = formatDate;

  protected pick(value: string): void {
    if (value) this.picked.set(value);
  }

  /** Keep what is typed, until it is saved or typed back to the stored note. */
  protected write(typed: Partial<DayNoteText>): void {
    this.drafts.keep(this.book(), this.day(), { ...this.text(), ...typed }, this.stored());
  }

  protected async save(): Promise<void> {
    if (!this.note.hasValue() || this.busy()) return;
    // The day and portfolio may change while the save is on its way.
    const book = this.book();
    const day = this.day();
    const sent = this.text();
    const before = this.stored();
    const here = () => this.book() === book && this.day() === day;
    this.failed.set(null);
    this.busy.set(true);
    try {
      const saved = await this.journal.saveDayNote(day, {
        plan: sent.plan || null,
        review: sent.review || null,
      });
      if (here()) this.note.set(saved ? [saved] : []);
      // What was typed on while it was saved is still unsaved. No draft left
      // means it was typed back to the note as it was before this save.
      this.drafts.keep(book, day, this.drafts.get(book, day) ?? before, sent);
      this.toasts.success(t('Saved the note for {day}.', { day: formatDate(day) }));
      this.saved.emit();
    } catch (err) {
      const why = errorMessage(err);
      if (here()) this.failed.set(why);
      else this.toasts.error(why, t('Could not save the note for {day}', { day: formatDate(day) }));
    } finally {
      this.busy.set(false);
    }
  }
}
