import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  linkedSignal,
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
import { WriteError } from '../../shared/ui/figure-notes';
import { PermissionNote } from '../../shared/ui/permission-note';
import { ErrorState, LoadingState } from '../../shared/ui/states';

/**
 * One trading day's note (REQ-BOOKS-JRN-17): the plan before the session and
 * the review after it. The day starts as today or the day picked on the
 * calendar; saving both empty removes the note.
 */
@Component({
  selector: 'app-journal-day-note',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [PermissionNote, TranslatePipe, ErrorState, LoadingState, WriteError],
  styleUrl: './journal.scss',
  template: `
    <form class="day-note" (submit)="$event.preventDefault(); save()" novalidate>
      <h3 class="sub-title">{{ 'Day note' | t }}</h3>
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
            (input)="plan.set($any($event.target).value)"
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
            (input)="review.set($any($event.target).value)"
          ></textarea>
        </div>
        <div class="actions">
          <button
            type="submit"
            class="btn btn-primary"
            [disabled]="!canWrite() || busy()"
            [attr.aria-busy]="busy()"
          >
            {{ 'Save note for {day}' | t: { day: dayLabel() } }}
          </button>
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
    .actions .btn {
      min-height: 44px;
    }
  `,
})
export class JournalDayNote {
  private readonly journal = inject(JournalService);
  private readonly ctx = inject(PortfolioContextService);
  private readonly session = inject(SessionService);
  private readonly toasts = inject(ToastService);

  /** The day picked on the calendar, if any. */
  readonly picked = input<string | null>(null);
  readonly saved = output<void>();

  protected readonly today = isoDay();
  protected readonly day = linkedSignal(() => this.picked() ?? this.today);
  protected readonly canWrite = computed(() => this.session.can('portfolio.manage'));
  protected readonly busy = signal(false);
  /** Why the last save failed; gone when another day is picked. */
  protected readonly failed = linkedSignal<string, string | null>({
    source: () => this.day(),
    computation: () => null,
  });

  protected readonly note = resource({
    params: () => ({ portfolio: this.ctx.selectedId(), day: this.day() }),
    loader: ({ params }) => this.journal.dayNotes(params.day, params.day),
  });
  private readonly current = computed(() =>
    this.note.hasValue() ? (this.note.value()[0] ?? null) : null,
  );
  protected readonly plan = linkedSignal(() => this.current()?.plan ?? '');
  protected readonly review = linkedSignal(() => this.current()?.review ?? '');
  protected readonly dayLabel = computed(() => formatDate(this.day()));

  protected pick(value: string): void {
    if (value) this.day.set(value);
  }

  protected async save(): Promise<void> {
    if (!this.note.hasValue() || this.busy()) return;
    this.failed.set(null);
    this.busy.set(true);
    try {
      await this.journal.saveDayNote(this.day(), {
        plan: this.plan() || null,
        review: this.review() || null,
      });
      this.toasts.success(t('Saved the note for {day}.', { day: this.dayLabel() }));
      this.note.reload();
      this.saved.emit();
    } catch (err) {
      this.failed.set(errorMessage(err));
    } finally {
      this.busy.set(false);
    }
  }
}
