import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  Injector,
  afterNextRender,
  computed,
  effect,
  inject,
  input,
  linkedSignal,
  resource,
  untracked,
} from '@angular/core';
import { NgTemplateOutlet } from '@angular/common';
import { toSignal } from '@angular/core/rxjs-interop';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';

import { ConnectionsService } from '../../api/connections.service';
import { LiveService } from '../../api/live.service';
import { SubscriptionsService } from '../../api/subscriptions.service';
import { SessionService } from '../../core/auth/session.service';
import { formatMoney } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { liveReads } from '../../shared/live-reads';
import {
  type LiveStage,
  STAGES,
  STAGE_WORDS,
  stageStep,
  stageWords,
} from '../../shared/live-stages';
import { DayPipe } from '../../shared/format.pipes';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { HelpTip } from '../../shared/ui/help-tip';
import { ModeStamp } from '../../shared/ui/mode-stamp';
import { PageHeader } from '../../shared/ui/page-header';
import { StatusPill } from '../../shared/ui/status-pill';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { RiskLimitsPanel } from '../../shared/ui/risk-limits-panel';
import { withTestLabels } from '../connections/connection-labels';
import {
  type GoingLiveStep,
  STATE_WORDS,
  type StepState,
  atBroker,
  goingLiveSteps,
} from './going-live-steps';
import { BrokerNotes } from './broker-notes';
import { LiveRecordCard } from './live-record-card';
import { LiveSettings, type SettingsChange } from './live-settings';
import { lastPreview } from './preview-memory';
import { SealedRecordsCard } from './sealed-records-card';

/**
 * Going live: one page per portfolio for the whole road from paper to real
 * money (F52, F3). The stage ladder, one list of steps with one count and
 * one next step (U-15: the server's gates and the console's own steps, all
 * listed even before a broker is linked, F34; finished ones fold), then
 * three folds: the real-money record, the real-money settings of a
 * portfolio at a broker (stage, allocation, account profile, buying power,
 * safeguards, options, preview: once `/profile/live/:id`), and the person's
 * own risk limits. Each step says whether it is done and who
 * acts, and links to its section here or to the page where it is done
 * (the broker connection, Today). Brass and the LIVE stamp show only once
 * the portfolio is at a Real money stage.
 *
 * `?portfolio=` picks the portfolio; else the one on screen.
 */
@Component({
  selector: 'app-going-live-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    GuardedSection,
    NgTemplateOutlet,
    DayPipe,
    RouterLink,
    PageHeader,
    ModeStamp,
    HelpTip,
    StatusPill,
    EmptyState,
    ErrorState,
    LoadingState,
    BrokerNotes,
    LiveRecordCard,
    LiveSettings,
    SealedRecordsCard,
    RiskLimitsPanel,
    TranslatePipe,
  ],
  template: `
    <app-page-header [title]="'Going live' | t" [description]="standfirst()">
      @if (stageLoaded()) {
        <app-mode-stamp [live]="realMoney()" />
      }
    </app-page-header>

    @if (ctx.state() === 'failed') {
      <app-error-state
        [title]="'Could not load your portfolios' | t"
        [error]="null"
        (retry)="ctx.load(true)"
      />
    } @else if (ctx.state() !== 'ready' && ctx.state() !== 'missing') {
      <app-loading-state [label]="'Loading your portfolios' | t" [rows]="4" />
    } @else if (notYours()) {
      <app-empty-state
        [title]="'No access' | t"
        [message]="'This is not there any more, or it belongs to someone else.' | t"
      >
        <a class="btn" routerLink="/">{{ 'Go to Today' | t }}</a>
      </app-empty-state>
    } @else if (!picked()) {
      <app-empty-state
        [title]="'No portfolio yet' | t"
        [message]="
          'Open a paper portfolio and follow a strategy on it first. This page then shows the way to real money.'
            | t
        "
      >
        <a class="btn btn-primary" routerLink="/welcome" [queryParams]="{ step: 'portfolio' }">{{
          'Open a portfolio' | t
        }}</a>
      </app-empty-state>
    } @else {
      @let p = picked()!;
      <div class="section-stack">
        <div class="lead">
          @if (ctx.options().length > 1) {
            <div class="field picker">
              <label for="gl-portfolio">{{ 'Portfolio' | t }}</label>
              <select
                id="gl-portfolio"
                class="input"
                [value]="p.id"
                (change)="pick($any($event.target).value)"
              >
                @for (o of ctx.options(); track o.id) {
                  <option [value]="o.id" [selected]="o.id === p.id">{{ o.name }}</option>
                }
              </select>
            </div>
          }
          <!-- The stage ladder: four stages on one track. The current one in
               accent, the real-money stages in brass. -->
          <section *appSection class="path" aria-labelledby="path-title">
            <h2 id="path-title" class="visually-hidden">{{ 'Stage ladder' | t }}</h2>
            <ol class="stages">
              @for (st of stagePath(); track st.id) {
                <li
                  [attr.data-state]="st.state"
                  [class.live]="st.live"
                  [attr.aria-current]="st.state === 'current' ? 'step' : null"
                >
                  <span class="node" aria-hidden="true"></span>
                  <span class="stage-label">{{ st.label | t }}</span>
                  <span class="stage-means">{{ st.means | t }}</span>
                </li>
              }
            </ol>
          </section>
          <p class="rule-line">
            {{
              'Real money moves only at the two Real money stages, and only for follows set to Approve each trade or Automatic. Alerts only and Paper need no broker.'
                | t
            }}
            <app-help-tip term="Portfolio stage" />
          </p>
        </div>

        <!-- The checklist ------------------------------------------------------>
        <section *appSection class="page-section" aria-labelledby="steps-title">
          <header class="section-head">
            <h2 id="steps-title">{{ 'Steps' | t }}</h2>
            <div class="progress">
              <span class="num-text" aria-live="polite">{{
                '{done} of {total} done' | t: { done: doneCount(), total: steps().length }
              }}</span>
              <span
                class="bar"
                role="progressbar"
                [attr.aria-label]="'Steps done' | t"
                aria-valuemin="0"
                [attr.aria-valuemax]="steps().length"
                [attr.aria-valuenow]="doneCount()"
              >
                <span
                  [style.width.%]="steps().length ? (doneCount() / steps().length) * 100 : 0"
                ></span>
              </span>
            </div>
          </header>

          @if (readError(); as err) {
            <app-error-state
              [title]="'Could not check every step' | t"
              [error]="err"
              (retry)="retryReads()"
            />
          }

          @if (path.isLoading() && !path.hasValue()) {
            <app-loading-state [label]="'Checking every step' | t" [rows]="4" />
          }
          @if (doneSteps().length) {
            <details class="done-steps">
              <summary>
                <span class="disclosure-chev" aria-hidden="true"></span>
                {{
                  doneSteps().length === 1
                    ? ('1 step done' | t)
                    : ('{n} steps done' | t: { n: doneSteps().length })
                }}
              </summary>
              <ol class="steps" [class.live]="realMoney()" [attr.aria-label]="'Steps done' | t">
                @for (s of doneSteps(); track s.key) {
                  <ng-container
                    [ngTemplateOutlet]="row"
                    [ngTemplateOutletContext]="{ $implicit: s }"
                  />
                }
              </ol>
            </details>
          }
          @if (openSteps().length) {
            <ol
              class="steps open-steps"
              [class.live]="realMoney()"
              [attr.aria-label]="'Steps to go' | t"
            >
              @for (s of openSteps(); track s.key) {
                <ng-container
                  [ngTemplateOutlet]="row"
                  [ngTemplateOutletContext]="{ $implicit: s }"
                />
              }
            </ol>
          }
          @if (path.hasValue() && path.value().first_real_order; as day) {
            <p class="first-order" data-testid="first-real-order">
              {{ 'Earliest first real order' | t }}
              <strong class="num">{{ day | day }}</strong>
            </p>
          }
          @if (path.hasValue() && path.value().owner_steps?.length) {
            <app-broker-notes
              [portfolioId]="p.id"
              [notes]="path.value().owner_steps!"
              (saved)="path.set($event)"
              (failed)="path.reload()"
            />
          }
        </section>

        <ng-template #row let-step>
          @let s = numberedStep(step);
          <li
            class="step"
            [attr.data-state]="s.state"
            [attr.data-step]="s.key"
            [class.next]="next() === s.key"
            [attr.aria-current]="next() === s.key ? 'step' : null"
          >
            <span class="mark" aria-hidden="true">
              @if (s.state === 'done') {
                <svg
                  viewBox="0 0 16 16"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="2"
                  stroke-linecap="round"
                  stroke-linejoin="round"
                >
                  <path d="m3.5 8.5 3 3 6-7" />
                </svg>
              } @else if (s.state === 'locked') {
                <svg
                  viewBox="0 0 16 16"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="1.6"
                  stroke-linecap="round"
                  stroke-linejoin="round"
                >
                  <rect x="3.5" y="7" width="9" height="6.5" rx="1.5" />
                  <path d="M5.5 7V5.2a2.5 2.5 0 0 1 5 0V7" />
                </svg>
              } @else {
                {{ s.n }}
              }
            </span>
            <div class="body">
              <h3 class="title">
                <span class="visually-hidden">{{ 'Step {n}:' | t: { n: s.n } }} </span>{{ s.title }}
              </h3>
              <p class="detail">{{ s.detail }}</p>
              @if (s.due) {
                <p class="detail">
                  {{ 'Earliest' | t }} <span class="num">{{ s.due | day }}</span>
                </p>
              }
            </div>
            <app-status-pill
              class="state"
              [attr.data-state]="s.state"
              [status]="pillKeys[s.state]"
              [label]="(next() === s.key ? nextWord : stateWords[s.state]) | t"
            />
            @if (s.link; as l) {
              <a
                class="btn"
                [class.btn-primary]="next() === s.key"
                [routerLink]="l.path"
                [fragment]="l.fragment"
                [queryParams]="l.query ?? null"
                (click)="l.fragment && reveal(l.fragment)"
                >{{ l.label
                }}<span class="visually-hidden"> {{ 'for {step}' | t: { step: s.title } }}</span></a
              >
            }
          </li>
        </ng-template>

        <!-- The real-money record next to its test (Gap 1, REQ-LEAD-GAP-2). -->
        <div class="folds">
          <details
            class="fold"
            id="record-fold"
            [open]="recordOpen()"
            (toggle)="recordOpen.set($any($event.target).open)"
          >
            <summary>
              <span class="disclosure-chev" aria-hidden="true"></span>
              <span>
                <strong>{{ 'Real-money record' | t }}</strong>
                <span class="hint">{{ 'Its real results next to its test.' | t }}</span>
              </span>
            </summary>
            <app-live-record-card id="record" [portfolioId]="p.id" />
            <!-- Declared, sealed records and publishing one (REQ-LEAD-PUB-1). -->
            <app-sealed-records-card id="sealed-records" [portfolioId]="p.id" />
          </details>

          <!-- Real-money settings of a portfolio at a broker (was /profile/live/:id). -->
          @if (brokerId(); as id) {
            <details
              class="fold"
              id="settings-fold"
              [open]="settingsOpen()"
              (toggle)="settingsOpen.set($any($event.target).open)"
            >
              <summary>
                <span class="disclosure-chev" aria-hidden="true"></span>
                <span>
                  <strong>{{ 'Real-money settings' | t }}</strong>
                  @if (settingsNow(); as now) {
                    <span class="now">{{ now }}</span>
                  }
                  <span class="hint">{{
                    'Stage, allocation, account profile, stops, safeguards and preview.' | t
                  }}</span>
                </span>
              </summary>
              <app-live-settings [id]="id" (changed)="onSettingsChange($event)" />
            </details>
          }

          <!-- The person's own limits (was Settings, Risk limits). -->
          <details
            class="fold"
            id="limits-fold"
            [open]="limitsOpen()"
            (toggle)="limitsOpen.set($any($event.target).open)"
          >
            <summary>
              <span class="disclosure-chev" aria-hidden="true"></span>
              <span>
                <strong>{{ 'Your own limits' | t }}</strong>
                <span class="hint">{{
                  'Stricter than the shared ones, for all your portfolios.' | t
                }}</span>
              </span>
            </summary>
            <div id="limits" class="limits">
              <app-risk-limits-panel />
            </div>
          </details>
        </div>
      </div>
    }
  `,
  styles: `
    @use 'breakpoints' as bp;

    :host {
      display: block;
      min-width: 0;
    }

    .lead {
      display: grid;
      gap: var(--space-4);
    }
    .picker {
      max-width: 20rem;
    }
    .rule-line {
      max-width: 72ch;
      color: var(--ink-2);
      font-size: var(--text-sm);
    }

    /* Stage ladder: a horizontal stepper on one 2px track. */
    .stages {
      display: grid;
      grid-auto-columns: minmax(0, 1fr);
      grid-auto-flow: column;
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .stages li {
      position: relative;
      display: grid;
      align-content: start;
      gap: var(--space-1);
      min-width: 0;
      padding-right: var(--space-3);
    }
    .stages li::before {
      content: '';
      position: absolute;
      top: 7px;
      left: 16px;
      right: 0;
      height: 2px;
      background: var(--rule);
    }
    .stages li:last-child::before {
      display: none;
    }
    .stages li[data-state='done']::before {
      background: var(--ink);
    }
    .node {
      position: relative;
      width: 16px;
      height: 16px;
      margin-bottom: var(--space-2);
      border: 2px solid var(--rule-control);
      border-radius: 50%;
      background: var(--bg);
    }
    li[data-state='done'] .node {
      border-color: var(--ink);
      background: var(--ink);
    }
    li[data-state='current'] .node {
      border-color: var(--accent);
      background: var(--accent);
      box-shadow: 0 0 0 4px var(--accent-soft);
    }
    /* Real-money stages: brass ring, a brass fill once reached. */
    li.live .node {
      border-color: var(--brass-fill);
    }
    li.live[data-state='done'] .node,
    li.live[data-state='current'] .node {
      border-color: var(--brass-fill);
      background: var(--brass-fill);
      box-shadow: 0 0 0 4px var(--brass-soft);
    }
    .stage-label {
      font-size: var(--text-md);
      font-weight: var(--weight-semibold);
    }
    li[data-state='todo'] .stage-label {
      color: var(--muted);
      font-weight: var(--weight-label);
    }
    li[data-state='current'] .stage-label {
      color: var(--accent);
    }
    li.live:not([data-state='todo']) .stage-label {
      color: var(--brass);
    }
    .stage-means {
      max-width: 28ch;
      color: var(--muted);
      font-size: var(--text-xs);
      line-height: 1.4;
    }
    @include bp.phone {
      /* Five stages do not fit side by side: the track runs down the page. */
      .stages {
        grid-auto-columns: auto;
        grid-auto-flow: row;
      }
      .stages li {
        grid-template-columns: 16px minmax(0, 1fr);
        column-gap: var(--space-3);
        align-items: center;
        padding: 0 0 var(--space-3);
      }
      .stages li:last-child {
        padding-bottom: 0;
      }
      .stages li::before {
        top: 18px;
        right: auto;
        bottom: 0;
        left: 7px;
        width: 2px;
        height: auto;
      }
      .node {
        margin: 0;
      }
      .stage-means {
        display: none;
      }
      .stage-label {
        font-size: var(--text-sm);
      }
    }

    /* Steps done: the count and a short meter, in the section head. */
    .progress {
      display: inline-flex;
      align-items: center;
      gap: var(--space-3);
      color: var(--ink-2);
      font-size: var(--text-sm);
      font-weight: var(--weight-medium);
    }
    .bar {
      display: block;
      width: 96px;
      height: 6px;
      border-radius: var(--r-pill);
      background: var(--sunk);
      overflow: hidden;
    }
    .bar span {
      display: block;
      height: 100%;
      background: var(--up);
      transition: width var(--dur-menu) var(--ease-out);
    }
    /* The steps: rows with a hairline between, no box. One subgrid, so every
       pill and every button lines up down the list. */
    .steps {
      display: grid;
      grid-template-columns: 28px minmax(0, 1fr) auto auto;
      column-gap: var(--space-4);
      margin: 0;
      padding: 0;
      list-style: none;

      @include bp.phone {
        grid-template-columns: 28px minmax(0, 1fr);
        column-gap: var(--space-3);
      }
    }
    .step {
      display: grid;
      grid-column: 1 / -1;
      grid-template-columns: subgrid;
      align-items: center;
      row-gap: var(--space-2);
      padding: var(--space-4) 0;
      border-bottom: 1px solid var(--rule);

      @include bp.phone {
        align-items: start;
      }
    }
    .step:last-child {
      border-bottom: 0;
    }
    /* The step number in a small sunk squircle; a filled check once done. */
    .mark {
      display: inline-grid;
      place-items: center;
      width: 28px;
      height: 28px;
      border-radius: var(--r-ctl);
      background: var(--sunk);
      color: var(--ink-2);
      font-family: var(--font-mono);
      font-size: var(--text-xs);
      font-weight: var(--weight-semibold);
      font-variant-numeric: tabular-nums slashed-zero;

      svg {
        width: 14px;
        height: 14px;
      }
    }
    .step[data-state='done'] .mark {
      background: var(--up-soft);
      color: var(--up);
    }
    /* A step that waits for a broker reads quieter, never hidden (F34). */
    .step[data-state='locked'] .mark {
      background: none;
      border: 1px dashed var(--rule-control);
      color: var(--muted);
    }
    .step[data-state='locked'] .title {
      color: var(--ink-2);
    }
    .body {
      display: grid;
      gap: 2px;
      min-width: 0;
    }
    .title {
      font-size: var(--text-body);
      font-weight: var(--weight-semibold);
      letter-spacing: normal;
      overflow-wrap: anywhere;
    }
    .detail {
      max-width: 68ch;
      color: var(--ink-2);
      font-size: var(--text-sm);
      overflow-wrap: anywhere;
    }
    .step[data-state='locked'] .detail {
      color: var(--muted);
    }
    .state {
      grid-column: 3;
      justify-self: end;

      @include bp.phone {
        grid-column: 2;
        justify-self: start;
      }
    }
    .step .btn {
      grid-column: 4;
      justify-content: center;
      white-space: nowrap;

      @include bp.phone {
        grid-column: 2;
        justify-self: stretch;
      }
    }
    /* Brass only where real money moves: the done steps of a Real money portfolio. */
    .steps.live .step[data-state='done'] .mark {
      background: var(--brass-soft);
      color: var(--brass);
    }
    /* The next step: a cobalt marker, one per list. */
    .step.next .mark {
      background: var(--accent-soft);
      color: var(--accent);
    }
    .done-steps > summary,
    .fold > summary {
      display: flex;
      align-items: center;
      gap: var(--space-2);
      min-height: var(--touch-min);
      padding-block: var(--space-2);
      list-style: none;
      cursor: pointer;

      &::-webkit-details-marker {
        display: none;
      }
    }
    .done-steps {
      border-bottom: 1px solid var(--rule);
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .fold {
      border-top: 1px solid var(--rule);

      strong {
        display: block;
        font-size: var(--text-md);
      }
      .now,
      .hint {
        display: block;
        color: var(--muted);
        font-size: var(--text-sm);
      }
      .now {
        color: var(--ink-2);
      }
      &[open] > summary {
        margin-bottom: var(--space-3);
      }
    }
    .first-order {
      padding-block: var(--space-3);
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .limits,
    app-live-settings {
      display: block;
      min-width: 0;
    }
  `,
})
export class GoingLivePage {
  protected readonly ctx = inject(PortfolioContextService);
  private readonly session = inject(SessionService);
  private readonly live = inject(LiveService);
  private readonly connectionsApi = inject(ConnectionsService);
  private readonly subscriptionsApi = inject(SubscriptionsService);
  private readonly router = inject(Router);

  /** `?portfolio=`: the portfolio to check. */
  readonly portfolio = input<string>();

  protected readonly stateWords = STATE_WORDS;
  /** Each step state as a status pill: Done a positive receipt, the rest neutral. */
  protected readonly pillKeys: Record<StepState, string> = {
    done: 'done',
    todo: 'not_yet',
    admin: 'waiting_admin',
    blocked: 'waiting',
    locked: 'waiting',
    checking: 'running',
  };

  private readonly chosen = linkedSignal(() => this.portfolio() ?? null);
  /** The link names a portfolio that is not among yours: never show another instead. */
  protected readonly notYours = computed(() => {
    const id = this.chosen();
    return !!id && !this.ctx.options().some((p) => p.id === id);
  });
  protected readonly picked = computed(() => {
    if (this.notYours()) return null;
    const id = this.chosen();
    const list = this.ctx.options();
    return (id ? list.find((p) => p.id === id) : undefined) ?? this.ctx.current();
  });
  /** The picked portfolio's id when it is at a broker: its real-money settings show. */
  protected readonly brokerId = computed(() => {
    const p = this.picked();
    return p && atBroker(p) ? p.id : undefined;
  });

  private readonly gateways = resource({ loader: () => this.live.gateways() });
  private readonly providers = resource({
    loader: async () => withTestLabels(await this.connectionsApi.providers()),
  });
  private readonly connections = resource({ loader: () => this.connectionsApi.list() });
  private readonly follows = resource({ loader: () => this.subscriptionsApi.list() });
  private readonly stage = resource({
    params: () => (this.brokerId() ? { id: this.brokerId()! } : undefined),
    loader: ({ params }) => this.live.stage(params.id),
  });
  private readonly report = resource({
    params: () => (this.brokerId() ? { id: this.brokerId()! } : undefined),
    loader: ({ params }) => this.live.gateReport(params.id),
  });
  private readonly allocation = resource({
    params: () => (this.brokerId() ? { id: this.brokerId()! } : undefined),
    loader: ({ params }) => this.live.allocation(params.id),
  });
  private readonly profile = resource({
    params: () => (this.brokerId() ? { id: this.brokerId()! } : undefined),
    loader: ({ params }) => this.live.profile(params.id),
  });
  /** Every gate between paper and real money, checked by the server now. */
  protected readonly path = resource({
    params: () => (this.picked() ? { id: this.picked()!.id } : undefined),
    loader: ({ params }) => this.live.path(params.id),
  });
  private readonly rules = resource({
    params: () => (this.brokerId() ? { id: this.brokerId()! } : undefined),
    loader: ({ params }) => this.live.rules(params.id),
  });

  /** The portfolio's own reads: a failed one would leave its step on Checking for good. */
  private readonly bookReads = [
    this.path,
    this.stage,
    this.report,
    this.allocation,
    this.profile,
    this.rules,
  ];
  protected readonly readError = computed(
    () => this.bookReads.map((r) => r.error()).find((e) => e != null) ?? null,
  );

  protected retryReads(): void {
    for (const r of this.bookReads) if (r.error()) r.reload();
  }

  protected readonly steps = computed(() => {
    const p = this.picked();
    if (!p) return [];
    const value = <T>(r: { hasValue(): boolean; value(): T; error(): unknown }): T | undefined =>
      r.hasValue() ? r.value() : undefined;
    return goingLiveSteps({
      portfolio: p,
      path: value(this.path),
      isAdmin: this.session.me()?.role === 'admin',
      gateways: value(this.gateways) ?? (this.gateways.error() ? EMPTY_GATEWAYS : undefined),
      connections: value(this.connections) ?? (this.connections.error() ? [] : undefined),
      providers: value(this.providers) ?? (this.providers.error() ? [] : undefined),
      report: value(this.report),
      allocation: value(this.allocation),
      profile: this.profile.hasValue() ? this.profile.value() : undefined,
      rules: value(this.rules),
      follows: value(this.follows) ?? (this.follows.error() ? [] : undefined),
      previewedAt: lastPreview(p.id),
    });
  });

  protected readonly doneCount = computed(
    () => this.steps().filter((s) => s.state === 'done').length,
  );
  /** The steps with their place in the whole list, so a fold never renumbers them. */
  private readonly numbered = computed(() => this.steps().map((s, i) => ({ ...s, n: i + 1 })));
  protected readonly doneSteps = computed(() => this.numbered().filter((s) => s.state === 'done'));
  protected readonly openSteps = computed(() => this.numbered().filter((s) => s.state !== 'done'));
  /** The one next step (U-15): the first that is yours to do. */
  protected readonly next = computed(
    () => this.steps().find((s) => s.state === 'todo')?.key ?? null,
  );
  /** A template's context has no type of its own: this gives the row its one. */
  protected readonly numberedStep = (s: GoingLiveStep & { n: number }) => s;
  protected readonly nextWord = msg('Next step');
  protected readonly stageLoaded = computed(() => !!this.brokerId() && this.stage.hasValue());
  /** Real money moves at this portfolio's stage: only then brass and LIVE. */
  protected readonly realMoney = computed(
    () => this.stageLoaded() && (this.stage.value()?.real_money ?? false),
  );
  /** The stages of its path with where this portfolio stands: a paper portfolio sits at Simulated. */
  protected readonly stagePath = computed(() => {
    const now: LiveStage = this.stageLoaded()
      ? ((this.stage.value()?.stage as LiveStage | undefined) ?? 'sim_paper')
      : 'sim_paper';
    const path = this.stageLoaded()
      ? ((this.stage.value()?.path as LiveStage[] | undefined) ?? STAGES)
      : STAGES;
    const at = stageStep(now, path);
    return path.map((id, i) => ({
      id,
      label: STAGE_WORDS[id].label,
      means: STAGE_WORDS[id].means,
      live: STAGE_WORDS[id].live,
      state: i < at ? 'done' : i === at ? 'current' : 'todo',
    }));
  });
  /** The standfirst, from the portfolio: "Main is at Broker paper. 3 of 7 steps done." */
  protected readonly standfirst = computed(() => {
    const p = this.picked();
    if (!p || !this.steps().length) {
      return t('Every step from paper to real money for one portfolio, and its settings.');
    }
    const done = t('{done} of {total} steps done.', {
      done: this.doneCount(),
      total: this.steps().length,
    });
    const stage = this.stageLabel();
    return stage
      ? `${t('{name} is at {stage}.', { name: p.name, stage })} ${done}`
      : `${t('{name} trades on paper.', { name: p.name })} ${done}`;
  });
  protected readonly stageLabel = computed(() =>
    this.stageLoaded() ? t(stageWords(this.stage.value()?.stage ?? '').label) : null,
  );

  /** Everything below the steps folds, and opens for a link that leads inside. */
  private readonly fragment = toSignal(inject(ActivatedRoute).fragment, { initialValue: null });
  private readonly foldAsked = computed(() => foldOf(this.fragment()));
  protected readonly settingsOpen = linkedSignal(() => this.foldAsked() === 'settings');
  /** The settings in one line, so the fold says what is set while it is closed. */
  protected readonly settingsNow = computed(() => {
    const stage = this.stageLabel();
    const a = this.allocation.hasValue() ? this.allocation.value() : null;
    if (!stage || !a) return null;
    if (a.amount == null) return t('{stage}. No allocation set.', { stage });
    const amount = formatMoney(a.amount, {
      currency: a.currency ?? this.picked()?.base_currency,
    });
    return t('{stage}. Allocation {amount}.', { stage, amount });
  });
  protected readonly recordOpen = linkedSignal(() => this.foldAsked() === 'record');
  protected readonly limitsOpen = linkedSignal(() => this.foldAsked() === 'limits');

  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly injector = inject(Injector);

  /** The link this page has already gone to. */
  private arrived: string | null = null;

  constructor() {
    void this.ctx.load();
    liveReads('follows', () => [this.follows, this.path]);
    // Arriving with a fragment: its section renders only after the reads, and
    // the steps above it push it down. Once per link, so a later read of the
    // steps never moves the page.
    effect(() => {
      const id = this.fragment();
      if (id === this.arrived || !(this.path.hasValue() || this.path.error())) return;
      if (id && foldOf(id) === 'settings' && !this.stageLoaded()) return;
      this.arrived = id;
      if (id) untracked(() => this.reveal(id));
    });
  }

  /** Open the fold a section is in, then go to it. */
  protected reveal(id: string): void {
    const fold = foldOf(id);
    if (fold === 'settings') this.settingsOpen.set(true);
    if (fold === 'record') this.recordOpen.set(true);
    if (fold === 'limits') this.limitsOpen.set(true);
    afterNextRender(
      () => {
        const el = this.host.nativeElement.querySelector<HTMLElement>(`#${CSS.escape(id)}`);
        if (!el) return;
        el.scrollIntoView?.({ block: 'start' });
        el.tabIndex = -1;
        el.focus({ preventScroll: true });
      },
      { injector: this.injector },
    );
  }

  protected pick(id: string): void {
    this.chosen.set(id);
    void this.router.navigate([], { queryParams: { portfolio: id }, replaceUrl: true });
  }

  /** A setting changed below: the steps read it again. */
  protected onSettingsChange(change: SettingsChange): void {
    if (change.kind === 'stage') {
      // The stage card announces the stage on its first load too: only a move reads again.
      if (this.stage.hasValue() && this.stage.value().stage === change.stage) return;
      this.stage.reload();
      this.path.reload();
      this.report.reload();
      this.rules.reload();
    } else {
      if (change.kind === 'allocation') this.allocation.reload();
      if (change.kind === 'profile') this.profile.reload();
      this.path.reload();
      this.report.reload();
      this.rules.reload();
    }
  }
}

/** The fold a section of this page sits in. The steps are never folded away. */
function foldOf(id: string | null): 'record' | 'limits' | 'settings' | null {
  if (!id || id === 'steps-title') return null;
  if (id === 'sealed-records') return 'record';
  return id === 'record' || id === 'limits' ? id : 'settings';
}

const EMPTY_GATEWAYS = { configured: false, gateways: [], portfolios: [] };
