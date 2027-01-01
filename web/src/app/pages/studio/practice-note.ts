import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  linkedSignal,
  output,
  signal,
} from '@angular/core';

import type { FlowChecksView } from '../../api/models';
import { StudioService } from '../../api/studio.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { DOUBTS } from '../../shared/lab-results/test-check-note';
import { dayAfter } from '../lab/lockbox';

/**
 * How often a strategy was checked and where its practice window ends
 * (REQ-FLOW-HONEST-15, -16): the count with its copies, the person's own
 * count over a year, the months an earlier test already saw, and the move
 * of the practice end, which only goes forward.
 */
@Component({
  selector: 'app-practice-note',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `
    @let c = checks();
    <div class="note">
      @if (c.practice_end; as end) {
        <p>
          <strong>{{ 'Practice window ends on {date}' | t: { date: end } }}.</strong>
          {{
            'Every test of this strategy stops there. Later months are kept back for one final check.'
              | t
          }}
        </p>
      }
      <p>{{ counts() }}</p>
      @if (earlier(); as text) {
        <p class="earlier">{{ text }}</p>
      }
      @if (c.seen_until; as seen) {
        <p class="seen">
          <strong>{{ 'Already looked at these months' | t }}.</strong>
          {{ seenText(seen) }}
        </p>
      }
      @if (c.names_chosen || doubts().length) {
        <p class="names">
          @if (c.names_chosen) {
            <strong>{{ 'Chosen knowing what happened later' | t }}.</strong>
            {{ namesText() }}
          }
          @if (doubts().length) {
            {{ 'The final check on the months kept back would not be clean today.' | t }}
            {{ doubts().join(' ') }}
          }
        </p>
      }
      <details>
        <summary>
          <span class="disclosure-chev" aria-hidden="true"></span>{{ 'How checks are counted' | t }}
        </summary>
        <ul>
          <li>
            {{
              'Each new result you see is one check. The same test again, or a test that failed, adds none.'
                | t
            }}
          </li>
          <li>{{ 'Copies, new names and deleted drafts keep the count.' | t }}</li>
          <li>
            {{
              'Stonks knows the same rules when you type them again. It cannot tell when you type them again with one number changed, so count those yourself.'
                | t
            }}
          </li>
        </ul>
        @if (c.moves?.length) {
          <p>{{ 'Moves of the practice end' | t }}</p>
          <ul>
            @for (m of c.moves; track m.moved_at) {
              <li>
                {{
                  '{day}: from {from} to {to}'
                    | t: { day: m.moved_at.slice(0, 10), from: m.from_day, to: m.to_day }
                }}
              </li>
            }
          </ul>
        }
        @if (latest(); as max) {
          <div class="move">
            <div class="field">
              <label for="t-practice-end">{{ 'Move the practice end to' | t }}</label>
              <input
                id="t-practice-end"
                class="input"
                type="date"
                aria-describedby="t-practice-end-hint"
                [min]="min()"
                [max]="max"
                [value]="day()"
                (change)="day.set($any($event.target).value)"
              />
            </div>
            <button type="button" class="btn" [disabled]="!valid() || busy()" (click)="move()">
              {{ 'Move forward' | t }}
            </button>
          </div>
          <p class="hint" id="t-practice-end-hint">
            {{
              'From {from} to {to}. It only moves forward, and the months it frees count as seen.'
                | t: { from: min(), to: max }
            }}
          </p>
        }
      </details>
    </div>
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: block;
      min-width: 0;
    }
    .note {
      display: grid;
      gap: var(--space-2);
      padding: var(--space-3);
      border: 1px solid var(--rule);
      border-radius: var(--r-ctl);
      background: var(--sunk);
      font-size: var(--text-sm);
      overflow-wrap: anywhere;
    }
    p,
    ul {
      margin: 0;
      max-width: var(--measure);
    }
    ul {
      padding-left: var(--space-4);
    }
    details > * + * {
      margin-top: var(--space-2);
    }
    summary {
      cursor: pointer;
      display: flex;
      align-items: center;
      gap: var(--space-1);
      min-height: var(--control-h);
      color: var(--ink-2);
      @include bp.coarse {
        min-height: var(--touch-min);
      }
    }
    .move {
      display: flex;
      flex-wrap: wrap;
      align-items: flex-end;
      gap: var(--space-2);
    }
    .hint {
      font-size: var(--text-xs);
      color: var(--muted);
    }
  `,
})
export class PracticeNote {
  private readonly studio = inject(StudioService);
  private readonly confirm = inject(ConfirmService);

  readonly draftId = input.required<string>();
  readonly checks = input.required<FlowChecksView>();
  /** The practice end moved: the counts as they are now. */
  readonly moved = output<FlowChecksView>();

  /** The latest day it can move to, when it can move at all. */
  protected readonly latest = computed(() => {
    const { practice_end: end, practice_end_latest: latest } = this.checks();
    return end && latest && latest > end ? latest : null;
  });
  protected readonly min = computed(() => dayAfter(this.checks().practice_end ?? ''));
  protected readonly day = linkedSignal(() => this.latest() ?? '');
  protected readonly valid = computed(
    () => this.day() >= this.min() && this.day() <= (this.latest() ?? ''),
  );
  protected readonly busy = signal(false);

  protected readonly counts = computed(() => {
    const { n_checks: own, n_checks_person: all, n_checks_before: before } = this.checks();
    return (
      t('Checks of this strategy so far: {n}.', { n: own }) +
      (before ? ' ' + t('Checks its maker did before you copied it: {n}.', { n: before }) : '') +
      ' ' +
      t('Checks of all your strategies in the last 12 months: {n}.', { n: all }) +
      ' ' +
      t('The more you check, the likelier a good result is luck.')
    );
  });

  /** Why a final check would not be clean, but for the months seen: their own line says that. */
  protected readonly doubts = computed(() =>
    (this.checks().lockbox_doubts ?? [])
      .filter((d) => d !== 'months_seen')
      .map((d) => t(DOUBTS[d])),
  );
  protected readonly namesText = computed(() => {
    const day = this.checks().names_chosen_on;
    const made = day ? `${t('List made on {date}.', { date: day })} ` : '';
    return (
      made + t('You know today which stocks did well, so a good result says less than it seems.')
    );
  });

  /** What a strategy that came as a file says of its life before (REQ-FLOW-HONEST-15). */
  protected readonly earlier = computed(() => {
    const { earlier_unknown: unknown, earlier_checks: n = 0 } = this.checks();
    if (unknown) {
      return t(
        'Earlier checks unknown. It came from a file that does not say how often it was checked, so count on more luck than the figures show.',
      );
    }
    if (!n) return '';
    return n === 1
      ? t('It was checked 1 time before it came to you, and that counts too.')
      : t('It was checked {n} times before it came to you, and those count too.', { n });
  });

  protected seenText(seen: string): string {
    const from = this.checks().clean_from;
    const until = t('An earlier test read up to {date}.', { date: seen });
    return from
      ? `${until} ${t('A clean final check needs 12 months of new data, from {date} on.', { date: from })}`
      : until;
  }

  protected async move(): Promise<void> {
    const day = this.day();
    if (!this.valid() || this.busy()) return;
    const ok = await this.confirm.confirm({
      title: t('Move the practice end to {date}?', { date: day }),
      message: t(
        'Tests of this strategy then read up to that day. You cannot move it back, and those months are no longer new for the final check.',
      ),
      confirmLabel: t('Move forward'),
    });
    if (!ok) return;
    this.busy.set(true);
    try {
      this.moved.emit(await this.studio.movePracticeEnd(this.draftId(), day));
    } catch {
      // Toasted by the interceptor with the server's words.
    } finally {
      this.busy.set(false);
    }
  }
}
