import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';

import { AssistantService } from '../../../api/assistant.service';
import type {
  AssistantStatusView,
  CaseDetailView,
  CaseView,
  EvalCandidateView,
} from '../../../api/models';
import { ConfirmService } from '../../../core/confirm/confirm.service';
import { formatDateTime } from '../../../core/format/format';
import { errorMessage } from '../../../core/http/api-error';
import { msg, t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { ToastService } from '../../../core/notify/toast.service';
import { PageHeader } from '../../../shared/ui/page-header';
import { GuardedSection } from '../../../shared/ui/guarded-section';
import { EmptyState, ErrorState, LoadingState } from '../../../shared/ui/states';
import { StatusPill } from '../../../shared/ui/status-pill';
import type { AssistantMetrics, WarmStart } from '../shell/models';

/** "12.5%", or a dash when there is nothing to divide. */
export function pct(v: number | null | undefined): string {
  return v === null || v === undefined ? '–' : `${(v * 100).toFixed(1)}%`;
}

export function secs(v: number | null): string {
  return v === null ? '–' : `${v.toFixed(1)} s`;
}

/** How fast a loaded model starts to answer, next to the goal (CHAT-PERF-14). */
export function warmWords(model: string, prompt: string, w: WarmStart): string {
  const said = t(
    '{model}, {prompt}: once loaded, half the answers start within {p50} and 19 in 20 within {p95}. The goal is 3 s and 8 s.',
    { model, prompt, p50: secs(w.p50S), p95: secs(w.p95S) },
  );
  return w.onGoal === null
    ? `${said} ${t('Too few answers to judge yet: {n} so far.', { n: w.answers })}`
    : said;
}

/** "32,768 tokens", or a dash. */
export function tokens(v: number | null | undefined): string {
  return v === null || v === undefined ? '–' : t('{n} tokens', { n: v.toLocaleString('en-US') });
}

/** Who said a line of a shared answer, in words. */
const ROLE_WORDS: Readonly<Record<string, string>> = {
  user: msg('Person'),
  assistant: msg('Assistant'),
  tool: msg('Tool result'),
  system: msg('Setup'),
};

export function roleWords(role: string): string {
  const known = ROLE_WORDS[role];
  return known ? t(known) : role;
}

/** A shared answer's state in words. */
const CASE_WORDS: Readonly<Record<string, string>> = {
  new: msg('Not reviewed'),
  stripped: msg('Cleaned'),
  promoted: msg('In the checks'),
  dismissed: msg('Set aside'),
};

export function caseWords(status: string): string {
  const known = CASE_WORDS[status];
  return known ? t(known) : status;
}

/**
 * The model's check, in words (CHAT-OBS-9): checked since the last update,
 * or not, with when it was last checked and how it scored.
 */
export function evalWords(s: AssistantStatusView): string {
  const e = s.eval;
  if (!e?.lastRunAt) return t('This model has never been checked.');
  const when = formatDateTime(e.lastRunAt);
  const score = pct(e.passRate);
  return e.verified
    ? t('Checked on {when}: {score} of the checks passed.', { when, score })
    : t('This version has not passed the check. The last one, on {when}, passed {score}.', {
        when,
        score,
      });
}

/**
 * The pill next to those words. "Passed" is only for a full score: a model
 * can be checked, and no worse than before, with some checks missed.
 */
export function evalPill(s: AssistantStatusView): { status: string; label: string } {
  if (!s.eval?.verified) return { status: 'warn', label: t('Needs a check') };
  return s.eval.passRate === 1
    ? { status: 'pass', label: t('Passed its checks') }
    : { status: 'not_yet', label: t('Missed some checks') };
}

/**
 * How the assistant is doing, for admins. By model and prompt version,
 * every usage figure sits next to the thumbs-down rate and the share of
 * unverified figures, so a faster model that answers worse shows at once
 * (CHAT-OBS-5). Above it, the model the chat runs on now: whether it
 * answers, is loaded, fits the GPU, its real context and its last check
 * (CHAT-OBS-9, CHAT-OBS-12). Below it, the models that were checked, best
 * first, to pick the default from (CHAT-OBS-8), and the answers people
 * shared for review, to read and add to the checks (CHAT-OBS-6).
 * Aggregates only; a shared answer is shown because its owner shared it.
 */
@Component({
  selector: 'app-assistant-metrics-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    TranslatePipe,
    PageHeader,
    GuardedSection,
    LoadingState,
    ErrorState,
    EmptyState,
    StatusPill,
  ],
  template: `
    <app-page-header
      [title]="'Assistant quality' | t"
      backPath="/assistant"
      [backLabel]="'Assistant' | t"
      [description]="
        'Speed and use next to how often answers were marked wrong or unchecked. No chat text is shown.'
          | t
      "
    />

    <section *appSection class="page-section" aria-labelledby="model-title">
      <div class="section-head">
        <h2 id="model-title">{{ 'The model now' | t }}</h2>
      </div>
      @if (statusError(); as err) {
        <app-error-state
          [title]="'Could not read the model' | t"
          [error]="err"
          (retry)="loadStatus()"
        />
      } @else if (!status()) {
        <app-loading-state [label]="'Reading the model' | t" [rows]="2" />
      } @else if (!status()!.configured) {
        <app-empty-state
          [title]="'No model is set up' | t"
          [message]="'Set the model server in the assistant settings first.' | t"
        />
      } @else {
        @let s = status()!;
        <dl class="facts" data-testid="model-facts">
          <div>
            <dt>{{ 'Model' | t }}</dt>
            <dd class="num">{{ s.model }}</dd>
          </div>
          <div>
            <dt>{{ 'Model server' | t }}</dt>
            <dd>
              <app-status-pill
                [status]="s.reachable ? 'ok' : 'error'"
                [label]="s.reachable ? ('Responds' | t) : ('Does not respond' | t)"
              />
            </dd>
          </div>
          <div>
            <dt>{{ 'In memory' | t }}</dt>
            <dd>
              @if (s.loaded) {
                {{ 'Loaded' | t }}
              } @else {
                {{ 'Loads on the first message' | t }}
              }
            </dd>
          </div>
          <div>
            <dt>{{ 'On the graphics card' | t }}</dt>
            <dd class="num">{{ pct(s.gpuShare) }}</dd>
          </div>
          <div>
            <dt>{{ 'Room for the chat' | t }}</dt>
            <dd class="num">{{ tokens(s.effectiveContext) }}</dd>
          </div>
        </dl>
        <p class="check" data-testid="model-check">
          <app-status-pill [status]="evalPill(s).status" [label]="evalPill(s).label" />
          <span>{{ evalWords(s) }}</span>
        </p>
      }
    </section>

    <section *appSection class="page-section" aria-labelledby="figures-title">
      <div class="section-head">
        <h2 id="figures-title">{{ 'Answers in the last 30 days' | t }}</h2>
      </div>
      @if (error(); as err) {
        <app-error-state
          [title]="'Could not load the figures' | t"
          [error]="err"
          (retry)="load()"
        />
      } @else if (!metrics()) {
        <app-loading-state [label]="'Loading the figures' | t" [rows]="4" />
      } @else if (!metrics()!.rows.length) {
        <app-empty-state
          [title]="'No answers yet' | t"
          [message]="'Figures appear after the first answers.' | t"
        />
      } @else {
        <div class="table-wrap" role="group" tabindex="0" aria-labelledby="figures-title">
          <table class="table">
            <caption class="visually-hidden">
              {{
                'Assistant figures by model and prompt version' | t
              }}
            </caption>
            <thead>
              <tr>
                <th scope="col">{{ 'Model' | t }}</th>
                <th scope="col">{{ 'Prompt' | t }}</th>
                <th scope="col" class="num">{{ 'Answers' | t }}</th>
                <th scope="col" class="num">{{ 'First words' | t }}</th>
                <th scope="col" class="num">{{ 'Words per second' | t }}</th>
                <th scope="col" class="num">{{ 'Thumbs down' | t }}</th>
                <th scope="col" class="num">{{ 'Unverified' | t }}</th>
              </tr>
            </thead>
            <tbody>
              @for (r of metrics()!.rows; track r.model + r.promptVersion) {
                <tr>
                  <th scope="row" class="num">{{ r.model }}</th>
                  <td class="num">{{ r.promptVersion }}</td>
                  <td class="num">{{ r.turns }}</td>
                  <td class="num">{{ secs(r.medianTtftS) }}</td>
                  <td class="num">{{ r.tokensPerS === null ? '–' : r.tokensPerS.toFixed(1) }}</td>
                  <td class="num">{{ pct(r.thumbsDownRate) }}</td>
                  <td class="num">{{ pct(r.unverifiedShare) }}</td>
                </tr>
              }
            </tbody>
          </table>
        </div>
        @for (r of metrics()!.rows; track r.model + r.promptVersion) {
          @if (r.warm?.answers) {
            <!-- Against the goal of CHAT-PERF-14: 3 s for half the answers, 8 s for 19 in 20. -->
            <p class="check" data-testid="speed-goal">
              @if (r.warm!.onGoal !== null) {
                <app-status-pill
                  [status]="r.warm!.onGoal ? 'pass' : 'warn'"
                  [label]="r.warm!.onGoal ? ('Fast enough' | t) : ('Slower than the goal' | t)"
                />
              }
              <span>{{ warmWords(r.model, r.promptVersion, r.warm!) }}</span>
            </p>
          }
        }
      }
    </section>

    @if (people().length) {
      <section *appSection class="page-section people" aria-labelledby="people-title">
        <div class="section-head">
          <h2 id="people-title">{{ 'Use by person' | t }}</h2>
        </div>
        <p class="lead">
          {{
            'Counts from the last 30 days. Chat text is never shown here. An answer reaches you only when its owner shares it for review.'
              | t
          }}
        </p>
        <div class="table-wrap" role="group" tabindex="0" aria-labelledby="people-title">
          <table class="table">
            <caption class="visually-hidden">
              {{
                'Assistant use by person, counts only' | t
              }}
            </caption>
            <thead>
              <tr>
                <th scope="col">{{ 'Person' | t }}</th>
                <th scope="col" class="num">{{ 'Tool calls' | t }}</th>
                <th scope="col" class="num">{{ 'Changes made' | t }}</th>
                <th scope="col" class="num">{{ 'Refused calls' | t }}</th>
                <th scope="col" class="num">{{ 'Planted instructions' | t }}</th>
                <th scope="col" class="num">{{ 'Freezes' | t }}</th>
                <th scope="col" class="num">{{ 'Shared for review' | t }}</th>
              </tr>
            </thead>
            <tbody>
              @for (p of people(); track p.userId) {
                <tr>
                  <th scope="row">{{ p.name }}</th>
                  <td class="num">{{ p.toolCalls }}</td>
                  <td class="num">{{ p.writes }}</td>
                  <td class="num">{{ p.refused }}</td>
                  <td class="num" [class.flagged]="p.injectionFlags > 0">
                    {{ p.injectionFlags }}
                  </td>
                  <td class="num" [class.flagged]="p.freezes > 0">{{ p.freezes }}</td>
                  <td class="num">{{ p.sharedCases }}</td>
                </tr>
              }
            </tbody>
          </table>
        </div>
      </section>
    }

    <section *appSection class="page-section" aria-labelledby="default-title">
      <div class="section-head">
        <h2 id="default-title">{{ 'Default model' | t }}</h2>
      </div>
      <p class="muted lead">
        {{
          'Each model here was put through the same checks. Only a model that does no worse than the default can replace it, and the best of those comes first.'
            | t
        }}
      </p>
      @if (candidatesError(); as err) {
        <app-error-state
          [title]="'Could not load the checked models' | t"
          [error]="err"
          (retry)="loadCandidates()"
        />
      } @else if (!candidates()) {
        <app-loading-state [label]="'Loading the checked models' | t" [rows]="2" />
      } @else if (!candidates()!.length) {
        <app-empty-state
          [title]="'No model has been checked yet' | t"
          [message]="'Run the checks against a model from the server, then come back.' | t"
        />
      } @else {
        <div class="table-wrap" role="group" tabindex="0" aria-labelledby="default-title">
          <table class="table" data-testid="candidates">
            <caption class="visually-hidden">
              {{
                'Checked models, best first' | t
              }}
            </caption>
            <thead>
              <tr>
                <th scope="col">{{ 'Model' | t }}</th>
                <th scope="col" class="num">{{ 'Checks passed' | t }}</th>
                <th scope="col" class="num">{{ 'Tool use right' | t }}</th>
                <th scope="col">{{ 'Checked on' | t }}</th>
                <th scope="col">
                  <span class="visually-hidden">{{ 'Action' | t }}</span>
                </th>
              </tr>
            </thead>
            <tbody>
              @for (c of candidates()!; track c.model) {
                <tr>
                  <th scope="row" class="num">{{ c.model }}</th>
                  <td class="num">{{ pct(c.passRate) }}</td>
                  <td class="num">{{ pct(c.toolCallValidity) }}</td>
                  <td class="num">{{ when(c.runAt) }}</td>
                  <td class="action">
                    @if (c.current) {
                      <app-status-pill status="active" [label]="'Default' | t" />
                    } @else if (!c.passes) {
                      <span class="muted">{{ 'Below the default' | t }}</span>
                    } @else {
                      <button
                        type="button"
                        class="btn"
                        [disabled]="busy() === c.model"
                        (click)="makeDefault(c)"
                      >
                        {{ 'Make default' | t }}
                      </button>
                    }
                  </td>
                </tr>
              }
            </tbody>
          </table>
        </div>
      }
    </section>

    <section *appSection class="page-section" aria-labelledby="cases-title">
      <div class="section-head">
        <h2 id="cases-title">{{ 'Shared for review' | t }}</h2>
      </div>
      <p class="muted lead">
        {{
          'Answers someone marked wrong and chose to share. Read one, then add it to the checks: names and account numbers are taken out first.'
            | t
        }}
      </p>
      @if (casesError(); as err) {
        <app-error-state
          [title]="'Could not load the shared answers' | t"
          [error]="err"
          (retry)="loadCases()"
        />
      } @else if (!cases()) {
        <app-loading-state [label]="'Loading the shared answers' | t" [rows]="2" />
      } @else if (!cases()!.length) {
        <app-empty-state
          [title]="'Nothing shared yet' | t"
          [message]="'When someone shares an answer they marked wrong, it shows here.' | t"
        />
      } @else {
        <ul class="cases" data-testid="cases">
          @for (c of cases()!; track c.id) {
            <li class="case">
              <div class="case-head">
                <span class="num">{{ when(c.createdAt) }}</span>
                <app-status-pill
                  [status]="c.status === 'promoted' ? 'done' : 'pending'"
                  [label]="caseWords(c.status)"
                />
                <span class="grow"></span>
                <button
                  type="button"
                  class="btn btn-ghost"
                  [attr.aria-expanded]="open() === c.id"
                  [attr.aria-controls]="'case-' + c.id"
                  (click)="toggle(c)"
                >
                  @if (open() === c.id) {
                    {{ 'Hide' | t }}
                  } @else {
                    {{ 'Read' | t }}
                  }
                </button>
                @if (c.status !== 'promoted') {
                  <button
                    type="button"
                    class="btn"
                    [disabled]="busy() === c.id"
                    (click)="promote(c)"
                  >
                    {{ 'Add to the checks' | t }}
                  </button>
                }
              </div>
              @if (open() === c.id) {
                <div class="case-body" [id]="'case-' + c.id">
                  @if (detail(); as d) {
                    <p class="muted meta">{{ caseMeta(d) }}</p>
                    <ol class="lines">
                      @for (m of d.messages; track $index) {
                        <li>
                          <strong>{{ roleWords(m.role) }}</strong>
                          @if (m.content) {
                            <span class="text">{{ m.content }}</span>
                          }
                          @if (m.toolCalls?.length) {
                            <span class="muted">{{
                              'Used: {tools}' | t: { tools: m.toolCalls!.join(', ') }
                            }}</span>
                          }
                        </li>
                      }
                    </ol>
                  } @else if (detailError(); as err) {
                    <app-error-state
                      [title]="'Could not open this answer' | t"
                      [error]="err"
                      (retry)="toggle(c, true)"
                    />
                  } @else {
                    <app-loading-state [label]="'Opening the answer' | t" [rows]="2" />
                  }
                </div>
              }
            </li>
          }
        </ul>
      }
    </section>
  `,
  styles: `
    .page-section + .page-section {
      margin-block-start: var(--space-7);
    }
    /* Positioned, so the hidden words in a heading scroll with their table
       and cannot widen the page on a phone. */
    .table-wrap {
      position: relative;
      overflow-x: auto;
    }
    .flagged {
      color: var(--warn);
      font-weight: var(--weight-bold);
    }
    .facts {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(10rem, 1fr));
      gap: var(--space-3) var(--space-5);
      margin: 0;
    }
    .facts div {
      display: grid;
      gap: 2px;
      min-inline-size: 0;
    }
    dt {
      color: var(--muted);
      font-size: var(--text-xs);
    }
    dd {
      margin: 0;
      overflow-wrap: anywhere;
    }
    .check {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
      align-items: center;
      margin: var(--space-4) 0 0;
      max-inline-size: 70ch;
    }
    .lead {
      margin: 0 0 var(--space-4);
      max-inline-size: 70ch;
    }
    .action {
      text-align: end;
      white-space: nowrap;
    }
    .action .btn {
      min-block-size: 44px;
    }
    .cases,
    .lines {
      display: grid;
      gap: var(--space-3);
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .case {
      padding: var(--space-3);
      border: 1px solid var(--line);
      border-radius: var(--r-ctl);
    }
    .case-head {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
      align-items: center;
    }
    .case-head .btn {
      min-block-size: 44px;
    }
    .grow {
      flex: 1;
    }
    .case-body {
      margin-block-start: var(--space-3);
    }
    .meta {
      margin: 0 0 var(--space-3);
      font-size: var(--text-xs);
    }
    .lines li {
      display: grid;
      gap: 2px;
    }
    .text {
      white-space: pre-wrap;
      overflow-wrap: anywhere;
      max-inline-size: 70ch;
    }
  `,
})
export class AssistantMetricsPage {
  private readonly api = inject(AssistantService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);
  protected readonly metrics = signal<AssistantMetrics | null>(null);
  protected readonly error = signal<unknown>(null);
  protected readonly people = computed(() => this.metrics()?.people ?? []);
  protected readonly status = signal<AssistantStatusView | null>(null);
  protected readonly statusError = signal<unknown>(null);
  protected readonly candidates = signal<EvalCandidateView[] | null>(null);
  protected readonly candidatesError = signal<unknown>(null);
  protected readonly cases = signal<CaseView[] | null>(null);
  protected readonly casesError = signal<unknown>(null);
  protected readonly open = signal<string | null>(null);
  protected readonly detail = signal<CaseDetailView | null>(null);
  protected readonly detailError = signal<unknown>(null);
  /** The model or case an action runs for now. */
  protected readonly busy = signal<string | null>(null);
  protected readonly pct = pct;
  protected readonly secs = secs;
  protected readonly warmWords = warmWords;
  protected readonly tokens = tokens;
  protected readonly evalWords = evalWords;
  protected readonly evalPill = evalPill;
  protected readonly roleWords = roleWords;
  protected readonly caseWords = caseWords;

  constructor() {
    void this.load();
    void this.loadStatus();
    void this.loadCandidates();
    void this.loadCases();
  }

  protected when(iso: string): string {
    return formatDateTime(iso);
  }

  protected caseMeta(d: CaseDetailView): string {
    const parts = [t('Model {model}', { model: d.model ?? '–' })];
    if (d.promptVersion) parts.push(t('prompt {version}', { version: d.promptVersion }));
    if (d.skillId) {
      parts.push(
        d.skillVersion
          ? t('skill {skill} version {n}', { skill: d.skillId, n: d.skillVersion })
          : t('skill {skill}', { skill: d.skillId }),
      );
    }
    return parts.join(', ');
  }

  async load(): Promise<void> {
    this.error.set(null);
    try {
      this.metrics.set(await this.api.metrics());
    } catch (err) {
      this.error.set(err);
    }
  }

  async loadStatus(): Promise<void> {
    this.statusError.set(null);
    try {
      this.status.set(await this.api.status());
    } catch (err) {
      this.statusError.set(err);
    }
  }

  async loadCandidates(): Promise<void> {
    this.candidatesError.set(null);
    try {
      this.candidates.set(await this.api.evalCandidates());
    } catch (err) {
      this.candidatesError.set(err);
    }
  }

  async loadCases(): Promise<void> {
    this.casesError.set(null);
    try {
      this.cases.set(await this.api.cases());
    } catch (err) {
      this.casesError.set(err);
    }
  }

  protected async toggle(c: CaseView, again = false): Promise<void> {
    if (this.open() === c.id && !again) {
      this.open.set(null);
      return;
    }
    this.open.set(c.id);
    this.detail.set(null);
    this.detailError.set(null);
    try {
      this.detail.set(await this.api.caseDetail(c.id));
    } catch (err) {
      this.detailError.set(err);
    }
  }

  protected async promote(c: CaseView): Promise<void> {
    this.busy.set(c.id);
    try {
      await this.api.promoteCase(c.id);
      this.toasts.success(t('Added to the checks, with names and account numbers taken out.'));
      await this.loadCases();
    } catch (err) {
      this.toasts.error(errorMessage(err), t('Could not add it to the checks'));
    } finally {
      this.busy.set(null);
    }
  }

  protected async makeDefault(c: EvalCandidateView): Promise<void> {
    const ok = await this.confirm.confirm({
      title: t('Make {model} the default?', { model: c.model }),
      message: t(
        'New chats use this model from now on. Chats that picked their own model keep it.',
      ),
      confirmLabel: t('Make default'),
    });
    if (!ok) return;
    this.busy.set(c.model);
    try {
      await this.api.setDefaultModel(c.model);
      this.toasts.success(t('{model} is the default model now.', { model: c.model }));
      await Promise.all([this.loadCandidates(), this.loadStatus()]);
    } catch (err) {
      this.toasts.error(errorMessage(err), t('Could not change the default model'));
    } finally {
      this.busy.set(null);
    }
  }
}
