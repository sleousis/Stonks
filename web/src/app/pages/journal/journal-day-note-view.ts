import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  resource,
} from '@angular/core';

import { JournalService } from '../../api/journal.service';
import { formatDate, isoDay } from '../../core/format/format';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { PrivateTextPipe } from '../../core/privacy/private-text.pipe';
import { FirstView } from '../../shared/first-view';
import { PermissionNote } from '../../shared/ui/permission-note';

/**
 * A trading day's note as text, for someone who may read the book but not
 * write in it (REQ-BOOKS-ROLE-2).
 */
@Component({
  selector: 'app-journal-day-note-view',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [PermissionNote, PrivateTextPipe, TranslatePipe],
  template: `
    <h3 class="title">{{ 'Day note for {day}' | t: { day: dayLabel() } }}</h3>
    @if (note.error()) {
      <p class="muted">{{ 'Could not load the note of this day.' | t }}</p>
      <button type="button" class="btn" (click)="note.reload()">{{ 'Try again' | t }}</button>
    } @else if (note.hasValue()) {
      @if (current(); as n) {
        @if (n.plan) {
          <p class="label">{{ 'Plan before the session' | t }}</p>
          <p class="text">{{ n.plan | privateText }}</p>
        }
        @if (n.review) {
          <p class="label">{{ 'Review after it' | t }}</p>
          <p class="text">{{ n.review | privateText }}</p>
        }
      } @else {
        <p class="muted">{{ 'No note for this day.' | t }}</p>
      }
    }
    <app-permission-note permission="portfolio.manage" />
  `,
  styles: `
    :host {
      display: grid;
      gap: var(--space-2);
      margin-top: var(--space-4);
    }
    .btn {
      justify-self: start;
    }
    .title {
      font-size: var(--text-body);
      font-weight: var(--weight-semibold);
    }
    .label {
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .text {
      max-width: var(--measure);
      white-space: pre-wrap;
      overflow-wrap: anywhere;
    }
  `,
})
export class JournalDayNoteView {
  private readonly journal = inject(JournalService);
  private readonly ctx = inject(PortfolioContextService);

  /** The day picked on the calendar; null shows today. */
  readonly picked = input<string | null>(null);

  private readonly day = computed(() => this.picked() ?? isoDay());
  protected readonly dayLabel = computed(() => formatDate(this.day()));
  protected readonly note = resource({
    params: () => ({ portfolio: this.ctx.selectedId(), day: this.day() }),
    loader: ({ params }) => this.journal.dayNotes(params.day, params.day),
  });
  constructor() {
    // It stands on the first screen: hold that until this has answered (REQ-UX-PAGE-8).
    inject(FirstView, { optional: true })?.wait(this.note);
  }

  protected readonly current = computed(() =>
    this.note.hasValue() ? (this.note.value()[0] ?? null) : null,
  );
}
