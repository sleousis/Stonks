import { ChangeDetectionStrategy, Component, inject, resource, signal } from '@angular/core';

import type { PublishCheckView, PublishingView } from '../../api/models';
import { RecordsService } from '../../api/records.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { isoDay } from '../../core/format/format';
import { errorMessage } from '../../core/http/api-error';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { DayPipe } from '../../shared/format.pipes';
import { BusyButton } from '../../shared/ui/busy-button';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';
import { BLOCKER_WORDS } from './publish-words';

type Kind = 'legal_check' | 'data_agreement';

interface CheckCopy {
  kind: Kind;
  title: string;
  why: string;
  noteHint: string;
}

const CHECKS: readonly CheckCopy[] = [
  {
    kind: 'legal_check',
    title: msg('Legal check'),
    why: msg(
      'Someone who knows the law where you live says whether you may show results in public.',
    ),
    noteHint: msg('Who gave the answer and where you keep it. Only admins see it.'),
  },
  {
    kind: 'data_agreement',
    title: msg('Data vendor agreement'),
    why: msg('Without a written yes from the data vendor, no public page shows an index line.'),
    noteHint: msg('What they wrote and where you keep it. Only admins see it.'),
  },
];

/**
 * The install's gate for public records, for admins (REQ-LEAD-PUB-10): the
 * legal check, the data vendor's agreement and the publish switch. The
 * switch publishes nothing. Each record still waits for its own owner.
 */
@Component({
  selector: 'app-publishing-gate-card',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, StatusPill, ErrorState, LoadingState, TranslatePipe, DayPipe],
  template: `
    <section class="page-section" aria-labelledby="publishing-title">
      <div class="section-head">
        <h3 id="publishing-title">{{ 'Public records' | t }}</h3>
        @if (gate.hasValue()) {
          <app-status-pill
            [status]="gate.value().open ? 'active' : 'disabled'"
            [tone]="gate.value().open ? 'info' : 'neutral'"
            [label]="(gate.value().open ? 'Publishing is on' : 'Publishing is off') | t"
          />
        }
      </div>
      <div class="section-body stack">
        @if (gate.error(); as err) {
          <app-error-state
            [title]="'Could not load the publishing settings' | t"
            [error]="err"
            (retry)="gate.reload()"
          />
        } @else if (!gate.hasValue()) {
          <app-loading-state [label]="'Loading the publishing settings' | t" [rows]="2" />
        } @else {
          @let g = gate.value();
          <p>
            {{
              'While this is on, a person may publish their own sealed record. Nobody can do it for them, and turning it on publishes nothing.'
                | t
            }}
          </p>
          @if (g.blockers.length) {
            <div class="waits">
              <p>
                {{
                  (g.switch_on
                    ? 'It is closed again until this is done:'
                    : 'It cannot be turned on yet:'
                  ) | t
                }}
              </p>
              <ul>
                @for (b of g.blockers; track b.code) {
                  <li>{{ blockerWords[b.code] | t }}</li>
                }
              </ul>
            </div>
          }
          <button
            type="button"
            class="switch-control"
            role="switch"
            [attr.aria-checked]="g.switch_on"
            [disabled]="busy() || (!g.switch_on && g.blockers.length > 0)"
            (click)="flip(g)"
          >
            <span>{{ 'People may publish their records' | t }}</span>
            <span class="track" aria-hidden="true"><span class="thumb"></span></span>
          </button>
          @if (failed(); as e) {
            <p class="error" role="alert">{{ e }}</p>
          }
          <div class="checks">
            @for (c of checks; track c.kind) {
              <section class="one" [attr.aria-labelledby]="'check-' + c.kind">
                <h4 [id]="'check-' + c.kind">{{ c.title | t }}</h4>
                <p class="muted">{{ c.why | t }}</p>
                @if (found(g, c.kind); as f) {
                  <p>
                    <strong>{{ outcome(c.kind, f) }}</strong>,
                    <span class="num">{{ f.done_on | day }}</span>.
                    @if (f.note) {
                      <span class="note">{{ f.note }}</span>
                    }
                  </p>
                } @else {
                  <p>{{ 'Nothing recorded yet.' | t }}</p>
                }
                <details>
                  <summary>
                    {{ (found(g, c.kind) ? 'Record a new answer' : 'Record the answer') | t }}
                  </summary>
                  <form
                    novalidate
                    (submit)="$event.preventDefault(); record(c.kind, $any($event.target))"
                  >
                    <div class="field">
                      <label [for]="c.kind + '-day'">{{ 'Date' | t }}</label>
                      <input
                        class="input"
                        type="date"
                        name="day"
                        required
                        [id]="c.kind + '-day'"
                        [max]="today"
                        [value]="today"
                      />
                    </div>
                    <fieldset class="answer">
                      <legend>{{ 'Answer' | t }}</legend>
                      <label class="check">
                        <input type="radio" name="passed" value="yes" />
                        <span>{{ 'Yes' | t }}</span>
                      </label>
                      <label class="check">
                        <input type="radio" name="passed" value="no" />
                        <span>{{ 'No' | t }}</span>
                      </label>
                    </fieldset>
                    <div class="field">
                      <label [for]="c.kind + '-note'">{{ 'Note' | t }}</label>
                      <input
                        class="input"
                        name="note"
                        maxlength="500"
                        autocomplete="off"
                        [id]="c.kind + '-note'"
                        [attr.aria-describedby]="c.kind + '-note-hint'"
                      />
                      <span class="hint" [id]="c.kind + '-note-hint'">{{ c.noteHint | t }}</span>
                    </div>
                    @if (formError() === c.kind) {
                      <p class="error" role="alert">
                        {{ 'Give the date, the answer and a note.' | t }}
                      </p>
                    }
                    <button class="btn" type="submit" [appBusy]="busy()">
                      {{ 'Save the answer' | t }}
                    </button>
                  </form>
                </details>
              </section>
            }
          </div>
          <p class="muted small">
            {{
              'The folder and the address of the public files are set in the config file, under records.publish.'
                | t
            }}
          </p>
        }
      </div>
    </section>
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    .stack,
    .waits,
    .one,
    form {
      display: grid;
      gap: var(--space-3);
      min-width: 0;
    }
    .one,
    .waits {
      gap: var(--space-2);
      align-content: start;
    }
    p,
    ul {
      max-width: var(--measure);
      margin: 0;
    }
    ul {
      padding-left: 1.1em;
    }
    h4 {
      margin: 0;
      font-size: var(--text-md);
    }
    .checks {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(min(100%, 300px), 1fr));
      gap: var(--space-4) var(--space-6);
      margin-top: var(--space-2);
      padding-top: var(--space-4);
      border-top: 1px solid var(--rule);
    }
    .switch-control {
      justify-content: space-between;
      width: 100%;
      max-width: 420px;
      color: var(--ink);
      font-size: inherit;
      text-align: left;
    }
    summary {
      display: flex;
      align-items: center;
      min-height: var(--touch-min);
      color: var(--accent);
      font-weight: var(--weight-label);
      cursor: pointer;
    }
    form {
      max-width: 420px;
      justify-items: start;
      padding-bottom: var(--space-3);
    }
    form .field {
      width: 100%;
    }
    .answer {
      display: flex;
      flex-wrap: wrap;
      gap: 0 var(--space-5);
      min-width: 0;
      margin: 0;
      padding: 0;
      border: 0;
    }
    .answer legend {
      padding: 0;
      color: var(--ink-2);
      font-size: var(--text-compact);
      font-weight: var(--weight-label);
    }
    .note {
      display: block;
      color: var(--ink-2);
      overflow-wrap: anywhere;
    }
    .small {
      font-size: var(--text-sm);
    }
    .error {
      color: var(--down);
    }
  `,
})
export class PublishingGateCard {
  private readonly api = inject(RecordsService);
  private readonly confirm = inject(ConfirmService);
  private readonly toast = inject(ToastService);

  protected readonly gate = resource({ loader: () => this.api.publishing() });
  protected readonly checks = CHECKS;
  protected readonly blockerWords = BLOCKER_WORDS;
  protected readonly today = isoDay();

  protected readonly busy = signal(false);
  protected readonly failed = signal<string | null>(null);
  protected readonly formError = signal<Kind | null>(null);

  protected found(g: PublishingView, kind: Kind): PublishCheckView | null {
    return g[kind];
  }

  protected outcome(kind: Kind, check: PublishCheckView): string {
    if (kind === 'legal_check') return check.passed ? t('Passed') : t('Not passed');
    return check.passed ? t('Agreed') : t('Not agreed');
  }

  protected async flip(g: PublishingView): Promise<void> {
    if (!g.switch_on) {
      const go = await this.confirm.confirm({
        title: msg('Let people publish their records?'),
        message: msg('Each person decides for their own record, and sees the exact files first.'),
        confirmLabel: msg('Turn it on'),
      });
      if (!go) return;
    }
    await this.run(() => this.api.setSwitch(!g.switch_on));
  }

  protected async record(kind: Kind, form: HTMLFormElement): Promise<void> {
    const data = new FormData(form);
    const day = String(data.get('day') ?? '');
    const passed = data.get('passed');
    const note = String(data.get('note') ?? '').trim();
    if (!day || !passed || !note) {
      this.formError.set(kind);
      return;
    }
    this.formError.set(null);
    const saved = await this.run(() =>
      this.api.addCheck({ kind, done_on: day, passed: passed === 'yes', note }),
    );
    if (saved) this.toast.success(t('The answer is recorded.'));
  }

  private async run(work: () => Promise<PublishingView>): Promise<boolean> {
    this.busy.set(true);
    this.failed.set(null);
    try {
      this.gate.set(await work());
      return true;
    } catch (err) {
      this.failed.set(errorMessage(err));
      return false;
    } finally {
      this.busy.set(false);
    }
  }
}
