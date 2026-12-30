import { ChangeDetectionStrategy, Component, computed, inject, input, output } from '@angular/core';

import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { LabLockboxState } from './lockbox-state.service';

/**
 * Says, next to a lab form's window, when its end reaches into the lockbox
 * (REQ-LAB-DATA-12), which lab runs and sweeps never read. It offers a
 * one-click "End on <date>" fix, the day before the lockbox. Admins also
 * get an optional reason field that opens the lockbox for this run; other
 * people never see it. Renders nothing while the window is clear; a page
 * in a grid wraps it in `@if (lockbox.reaches(end))` so no empty cell stays.
 *
 * `capped`: the form already ends its lab run the day before the lockbox
 * (the Studio's shared window), so the note only says so. `practiceEnd`:
 * the last day every test of this strategy reads, backtests too, which may
 * be earlier (REQ-FLOW-HONEST-7).
 */
@Component({
  selector: 'app-lockbox-note',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `
    @if (shown()) {
      @let p = idPrefix();
      <div class="lockbox" [class.held]="held()" [id]="p + '-lockbox'" role="status">
        <p class="say">{{ sentence() }}</p>
        @if (!capped() && !opened()) {
          <button type="button" class="btn fix" [id]="p + '-lockbox-fix'" (click)="useSafeEnd()">
            {{ fixLabel() }}
          </button>
        }
        @if (canOpen() && state.isAdmin() && state.reaches(end())) {
          <div class="field">
            <label [for]="p + '-lockbox-reason'">
              {{ 'Open the lockbox' | t }}
              <span class="muted">{{ '(optional, admins only)' | t }}</span>
            </label>
            <input
              class="input"
              type="text"
              maxlength="1000"
              [id]="p + '-lockbox-reason'"
              [value]="reason()"
              [attr.aria-describedby]="p + '-lockbox-reason-hint'"
              (input)="reasonChange.emit($any($event.target).value)"
            />
            <span class="hint" [id]="p + '-lockbox-reason-hint'">
              {{
                'Say why this run may read the lockbox. Stonks records who opened it and why.' | t
              }}
            </span>
          </div>
        }
      </div>
    }
  `,
  styles: `
    :host {
      display: block;
    }
    .lockbox {
      display: grid;
      gap: var(--space-2);
      justify-items: start;
      padding: var(--space-3);
      border: 1px solid var(--rule);
      border-radius: var(--r-ctl);
      background: var(--sunk);
    }
    .lockbox.held {
      border-color: var(--warn);
      background: var(--warn-soft);
    }
    .say {
      margin: 0;
      color: var(--ink);
    }
    .field {
      justify-self: stretch;
    }
    .fix {
      min-height: var(--control-h);
    }
    @media (pointer: coarse), (max-width: 767.98px) {
      .fix {
        min-height: var(--touch-min);
      }
    }
  `,
})
export class LockboxNote {
  protected readonly state = inject(LabLockboxState);

  /** The last day the run would read. */
  readonly end = input.required<string>();
  readonly idPrefix = input('lab');
  /** An admin's reason to open the lockbox, as typed. */
  readonly reason = input('');
  readonly capped = input(false);
  readonly practiceEnd = input<string | null>(null);
  /** False for a strategy made of blocks: its final check opens those months, once. */
  readonly canOpen = input(true);
  /** The day before the lockbox, clicked from "End on <date>". */
  readonly fix = output<string>();
  readonly reasonChange = output<string>();

  protected readonly shown = computed(() => this.state.reaches(this.end()) || this.pastPractice());
  private readonly pastPractice = computed(() => {
    const last = this.practiceEnd();
    return !!last && this.end() > last;
  });
  protected readonly opened = computed(() => this.state.isAdmin() && !!this.reason().trim());
  protected readonly held = computed(() => !this.capped() && !this.opened());
  private readonly safeEnd = computed(() => this.state.safeEnd() ?? '');

  protected readonly fixLabel = computed(() => t('End on {date}', { date: this.safeEnd() }));

  protected readonly sentence = computed(() => {
    const months = this.state.months();
    const start = this.state.start() ?? this.end();
    if (this.opened())
      return t(
        'This run reads the lockbox, the last {months} months from {start}. Stonks records your reason.',
        {
          months,
          start,
        },
      );
    if (this.capped() && this.practiceEnd())
      return t(
        'Tests of this strategy end on {date}, the end of its practice window. Later months are kept back for the final check.',
        { date: this.practiceEnd()! },
      );
    if (this.capped())
      return t(
        'Lab runs end on {date}, the day before the lockbox: the last {months} months from {start}, kept for a final check. The backtest keeps your dates.',
        { date: this.safeEnd(), months, start },
      );
    return t(
      'This window reaches into the lockbox: the last {months} months from {start}. Lab runs and sweeps never read them, so a final check sees data nobody tuned on.',
      { months, start },
    );
  });

  protected useSafeEnd(): void {
    const end = this.safeEnd();
    if (end) this.fix.emit(end);
  }
}
