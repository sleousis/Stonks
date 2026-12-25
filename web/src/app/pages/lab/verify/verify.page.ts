import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  effect,
  inject,
  input,
  resource,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import type { VerifyReportView, VerifyResultView } from '../../../api/models';
import { LabService } from '../../../api/lab.service';
import { formatDateTime, formatNumber } from '../../../core/format/format';
import { msg, t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { JobsService } from '../../../core/jobs/jobs.service';
import { ToastService } from '../../../core/notify/toast.service';
import { GuardedSection } from '../../../shared/ui/guarded-section';
import { JobProgress } from '../../../shared/ui/job-progress';
import { PageHeader } from '../../../shared/ui/page-header';
import { EmptyState, ErrorState, LoadingState } from '../../../shared/ui/states';
import { StatusPill } from '../../../shared/ui/status-pill';
import { JobFollower } from '../job-follower';
import { LabNav } from '../lab-nav';

/** A score as the console shows it: three decimals, a dash when none. */
export function verifyScore(value: number | null | undefined): string {
  return formatNumber(value, { digits: 3, fixed: true });
}

/** The change in score with its sign, a dash when either side is missing. */
export function verifyDelta(value: number | null | undefined): string {
  return formatNumber(value, { digits: 3, fixed: true, signed: true });
}

/** The pill of one check: moved, the data under it changed, or it holds. */
export function verifyVerdict(r: Pick<VerifyReportView, 'moved' | 'stale' | 'error'>): {
  status: string;
  label: string;
} {
  if (r.moved) return { status: 'stale', label: t('Moved') };
  if (r.stale) return { status: 'stale', label: t('Data changed') };
  if (r.error) return { status: 'warning', label: t('Could not check') };
  return { status: 'passed', label: t('Same score') };
}

/** What changed under one result, one plain line each. */
export function verifyChanges(r: VerifyReportView): string[] {
  const lines: string[] = [];
  const few = (names: readonly string[]) =>
    names.length > 6
      ? t('{names} and {n} more', { names: names.slice(0, 6).join(', '), n: names.length - 6 })
      : names.join(', ');
  if (r.changed_tickers.length) {
    lines.push(t('Prices changed for {names}.', { names: few(r.changed_tickers) }));
  }
  const restated = r.restated_tickers ?? [];
  if (restated.length) {
    lines.push(t('Company reports were revised for {names}.', { names: few(restated) }));
  }
  const members = r.universe_changed_tickers ?? [];
  if (r.universe_changed) {
    lines.push(
      members.length
        ? t('The list of stocks changed for {names}.', { names: few(members) })
        : t('The list of stocks changed.'),
    );
  }
  if (r.config_changed) lines.push(t('The settings changed since the run.'));
  if (r.restored_since_run) lines.push(t('The data was restored from a backup since the run.'));
  return lines;
}

/**
 * Check again (REQ-LAB-REPRO-7): rerun a saved lab result or strategy on
 * today's data from its stored record, and read the stored score, the score
 * now, whether it moved and what changed under it. A code change is said
 * first (REQ-LAB-REPRO-10). Recent checks stay listed below.
 */
@Component({
  selector: 'app-lab-verify-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    GuardedSection,
    TranslatePipe,
    RouterLink,
    PageHeader,
    LabNav,
    JobProgress,
    StatusPill,
    EmptyState,
    ErrorState,
    LoadingState,
  ],
  template: `
    <app-page-header [title]="'Lab' | t" [description]="description | t" />
    <app-lab-nav />

    <div class="lab-layout">
      <section *appSection class="panel" aria-labelledby="verify-form-title">
        <div class="panel-head">
          <h2 id="verify-form-title">{{ 'Check a result again' | t }}</h2>
        </div>
        <div class="panel-body">
          <p class="lead">
            {{
              'Reruns a saved result with the settings it chose, on the data in the lake today. A vendor that revised old prices, a new split or a changed list of stocks can move the score. Nothing trades.'
                | t
            }}
          </p>
          <form class="verify-form" (submit)="$event.preventDefault(); start()">
            <div class="field">
              <label for="verify-target">{{ 'Lab run or strategy' | t }}</label>
              <input
                id="verify-target"
                class="input num-text"
                autocomplete="off"
                spellcheck="false"
                maxlength="200"
                aria-describedby="verify-target-hint"
                [value]="typed()"
                (input)="typed.set($any($event.target).value)"
              />
              <p id="verify-target-hint" class="hint">
                {{ 'Leave it empty to check every approved strategy.' | t }}
              </p>
            </div>
            <button
              type="submit"
              class="btn btn-primary"
              [disabled]="starting() || running()"
              [attr.aria-busy]="starting() || running()"
            >
              {{ 'Check again' | t }}
            </button>
          </form>
        </div>
      </section>

      <div class="side">
        <section *appSection class="panel result-panel" aria-labelledby="verify-result-title">
          <div class="panel-head">
            <h2 id="verify-result-title">{{ 'Result' | t }}</h2>
          </div>
          <div class="panel-body result-body">
            @if (run.handle(); as h) {
              @if (!h.done() || h.status() !== 'succeeded') {
                <app-job-progress [label]="'Check again' | t" [handle]="h" />
              }
              @if (run.error(); as err) {
                <app-error-state
                  [title]="'Could not load the check' | t"
                  [error]="err"
                  (retry)="run.retry()"
                />
              } @else if (run.loading()) {
                <app-loading-state [label]="'Loading the check' | t" [rows]="4" />
              } @else if (run.result(); as res) {
                @if (res.reports.length === 0) {
                  <app-empty-state
                    [title]="'Nothing to check' | t"
                    [message]="'No approved strategy has a saved result yet.' | t"
                  />
                } @else {
                  <p class="summary" aria-live="polite">{{ summary(res) }}</p>
                  <ul class="reports">
                    @for (r of res.reports; track r.target) {
                      <li class="report">
                        @if (r.code_note) {
                          <p class="callout code-note" data-tone="warn" role="note">
                            {{ codeNote(r) }}
                          </p>
                        }
                        <div class="report-head">
                          <h3>
                            @if (r.run_id) {
                              <a
                                class="table-link num-text"
                                [routerLink]="['/lab/ledger', r.run_id]"
                                >{{ r.target }}</a
                              >
                            } @else {
                              <span class="num-text">{{ r.target }}</span>
                            }
                          </h3>
                          @let v = verdict(r);
                          <app-status-pill [status]="v.status" [label]="v.label" />
                        </div>
                        <dl class="scores">
                          <div>
                            <dt>{{ 'Saved score' | t }}</dt>
                            <dd class="num">{{ score(r.stored_score) }}</dd>
                          </div>
                          <div>
                            <dt>{{ 'Score now' | t }}</dt>
                            <dd class="num">{{ score(r.current_score) }}</dd>
                          </div>
                          <div>
                            <dt>{{ 'Change' | t }}</dt>
                            <dd class="num">{{ delta(r.score_delta) }}</dd>
                          </div>
                          <div>
                            <dt>{{ 'Allowed change' | t }}</dt>
                            <dd class="num">{{ score(r.tolerance) }}</dd>
                          </div>
                        </dl>
                        @let lines = changes(r);
                        @if (lines.length) {
                          <ul class="changes">
                            @for (line of lines; track line) {
                              <li>{{ line }}</li>
                            }
                          </ul>
                        } @else if (!r.error) {
                          <p class="muted quiet">{{ 'The data under it is the same.' | t }}</p>
                        }
                        @if (r.error) {
                          <p class="callout" data-tone="warn" role="note">
                            {{ 'Part of the check could not run: {why}.' | t: { why: r.error } }}
                          </p>
                        }
                      </li>
                    }
                  </ul>
                }
              }
            } @else {
              <app-empty-state
                [title]="'Nothing checked yet' | t"
                [message]="
                  'Name a lab run or a strategy and check it again. The saved score and the score now show here.'
                    | t
                "
              />
            }
          </div>
        </section>

        <section *appSection class="panel" aria-labelledby="verify-history-title">
          <div class="panel-head">
            <h2 id="verify-history-title">{{ 'Recent checks' | t }}</h2>
          </div>
          <div class="panel-body">
            @if (checks.error(); as err) {
              <app-error-state
                [title]="'Could not load the recent checks' | t"
                [error]="err"
                (retry)="checks.reload()"
              />
            } @else if (!checks.hasValue()) {
              <app-loading-state [label]="'Loading the recent checks' | t" [rows]="3" />
            } @else if (checks.value().checks.length === 0) {
              <app-empty-state
                [title]="'No checks yet' | t"
                [message]="'Each check you run, and the weekly one, is listed here.' | t"
              />
            } @else {
              <ol class="history">
                @for (c of checks.value().checks; track c.id) {
                  <li>
                    <span class="num when">{{ when(c.checked_at) }}</span>
                    <span class="num-text what">{{ c.report.target }}</span>
                    <span class="num move">{{
                      '{from} to {to}'
                        | t
                          : {
                              from: score(c.report.stored_score),
                              to: score(c.report.current_score),
                            }
                    }}</span>
                    @let v = verdict(c.report);
                    <app-status-pill [status]="v.status" [label]="v.label" />
                  </li>
                }
              </ol>
            }
          </div>
        </section>
      </div>
    </div>
  `,
  styleUrls: ['../lab.page.scss'],
  styles: `
    @use 'breakpoints' as bp;
    .verify-form {
      display: grid;
      gap: var(--space-4);
      justify-items: start;
    }
    .verify-form .field {
      width: 100%;
    }
    .hint {
      margin: var(--space-1) 0 0;
      color: var(--muted);
      font-size: var(--text-sm);
    }
    .result-body {
      display: grid;
      gap: var(--space-4);
    }
    .summary {
      margin: 0;
      font-weight: var(--weight-semibold);
    }
    .reports {
      display: grid;
      gap: var(--space-6);
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .report {
      display: grid;
      gap: var(--space-3);
      min-width: 0;
    }
    .report + .report {
      padding-top: var(--space-5);
      border-top: 1px solid var(--rule);
    }
    .report-head {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-2) var(--space-3);
    }
    .report-head h3 {
      margin: 0;
      min-width: 0;
      font-size: var(--text-md);
      overflow-wrap: anywhere;
    }
    .code-note {
      margin: 0;
    }
    .scores {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: var(--space-3) var(--space-5);
      margin: 0;
      @include bp.from-tablet {
        grid-template-columns: repeat(4, minmax(0, 1fr));
      }
    }
    .scores dt {
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .scores dd {
      margin: var(--space-1) 0 0;
      font-size: var(--text-lg);
    }
    .changes {
      margin: 0;
      padding-left: var(--space-5);
      color: var(--ink-2);
    }
    .changes li + li {
      margin-top: var(--space-1);
    }
    .quiet {
      margin: 0;
      font-size: var(--text-sm);
    }
    .history {
      display: grid;
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .history li {
      display: grid;
      grid-template-columns: auto minmax(0, 1fr) auto auto;
      align-items: center;
      gap: var(--space-2) var(--space-4);
      min-height: var(--row-h);
      padding: var(--space-2) 0;
      border-bottom: 1px solid var(--rule);
      @include bp.phone {
        grid-template-columns: minmax(0, 1fr) auto;
      }
    }
    .history .when {
      color: var(--muted);
      font-size: var(--text-sm);
    }
    .history .what {
      overflow-wrap: anywhere;
    }
    @include bp.phone {
      .history .when,
      .history .what {
        grid-column: 1 / -1;
      }
    }
  `,
})
export class LabVerifyPage {
  protected readonly description = msg(
    "Rerun a saved result on today's data and see whether it gives the same score.",
  );
  private readonly lab = inject(LabService);
  private readonly toasts = inject(ToastService);

  /** `?target=`: the run or strategy to check, from a run or strategy page. */
  readonly target = input<string | undefined>();
  protected readonly typed = signal('');

  protected readonly starting = signal(false);
  protected readonly run = new JobFollower<VerifyResultView>(
    inject(JobsService),
    inject(DestroyRef),
    (id) => this.lab.verifyResult(id),
  );
  protected readonly running = computed(() => {
    const h = this.run.handle();
    return h !== null && !h.done();
  });

  /** The recent checks, of the named target when one is given. */
  protected readonly checks = resource({
    params: () => ({ target: this.target() ?? null }),
    loader: ({ params }) => this.lab.verifyChecks(params.target),
  });

  constructor() {
    effect(() => this.typed.set(this.target() ?? ''));
  }

  /** A read-only rerun: it starts at once, no confirmation. */
  async start(): Promise<void> {
    const key = this.typed().trim();
    this.starting.set(true);
    let jobId: string;
    try {
      jobId = (await this.lab.startVerify({ targets: key ? [key] : [] })).id;
    } catch {
      return; // toasted by the error interceptor
    } finally {
      this.starting.set(false);
    }
    this.toasts.success(
      key
        ? t('Started checking {name} again.', { name: key })
        : t('Started checking every approved strategy again.'),
    );
    await this.run.follow(jobId);
    this.checks.reload();
  }

  protected summary(res: VerifyResultView): string {
    const moved = res.moved.length;
    if (res.checked === 1) {
      const [r] = res.reports;
      if (r.moved) return t('It moved.');
      if (r.stale) return t('The data under it changed, the score did not.');
      if (r.error) return t('It could only be checked in part.');
      return t('Same score on the data today.');
    }
    return moved === 0
      ? t('All {n} give the same score.', { n: res.checked })
      : t('{moved} of {n} moved.', { moved, n: res.checked });
  }

  /** The code note in the reader's language: "Code changed since this run: a to b". */
  protected codeNote(r: VerifyReportView): string {
    return t('Code changed since this run: {from} to {to}. It was still rerun.', {
      from: r.code_from ?? '?',
      to: r.code_to ?? '?',
    });
  }

  protected readonly verdict = verifyVerdict;
  protected readonly changes = verifyChanges;
  protected readonly score = verifyScore;
  protected readonly delta = verifyDelta;
  protected readonly when = (iso: string) => formatDateTime(iso);
}
