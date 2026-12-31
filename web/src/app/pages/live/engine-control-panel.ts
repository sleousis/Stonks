import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';

import type { EngineControlView, EngineEventView } from '../../api/models';
import { StreamService } from '../../api/stream.service';
import { formatDateTime } from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { FirstView } from '../../shared/first-view';
import { Sheet } from '../../shared/ui/sheet';
import { ErrorState, LoadingState } from '../../shared/ui/states';

const REASON_MIN = 3;
const REASON_MAX = 500;

type LoadState = 'loading' | 'ready' | 'failed';
type Action = 'start' | 'stop';

/**
 * Intraday engine > Engine control (admins, REQ-ADV-PROC-7, REQ-ADV-IMON-12):
 * start and stop the engine with a reason, see how close it is to the crash
 * limit, and read its history (every start, stop, crash, flatten and halt
 * with the time, who and why). The API refuses what is not allowed.
 */
@Component({
  selector: 'app-engine-control-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, Sheet, ErrorState, LoadingState],
  template: `
    <section class="panel page-section" aria-labelledby="engine-control-title">
      <header class="section-head">
        <h2 id="engine-control-title">{{ 'Engine control' | t }}</h2>
      </header>
      <div class="section-body">
        @if (state() === 'failed') {
          <app-error-state
            [title]="'Could not load the engine control' | t"
            [error]="loadError"
            (retry)="load()"
          />
        } @else if (state() === 'loading') {
          <app-loading-state [label]="'Loading the engine control' | t" [rows]="2" />
        } @else if (view(); as v) {
          <dl class="figures">
            <div>
              <dt>{{ 'Switch' | t }}</dt>
              <dd>{{ v.enabled ? ('On' | t) : ('Off' | t) }}</dd>
            </div>
            <div>
              <dt>{{ 'Process' | t }}</dt>
              <dd class="process">{{ v.running ? ('Running' | t) : ('Not running' | t) }}</dd>
            </div>
            <div>
              <dt>{{ 'Latest run' | t }}</dt>
              <dd>{{ latestRun(v) }}</dd>
            </div>
            <div>
              <dt>{{ 'Recent crashes' | t }}</dt>
              <dd class="num">{{ v.recent_crashes }} / {{ v.crash_limit }}</dd>
            </div>
          </dl>
          @if (v.crash_limit_reached) {
            <p class="banner callout" data-tone="loss" role="status">
              {{
                'The engine crashed too often and will not start. Find the cause, clear its halts in Stop and resume, and start it again once the crash window has passed.'
                  | t
              }}
            </p>
          }
          <div class="actions">
            <button type="button" class="btn" [disabled]="!canStart()" (click)="open('start')">
              {{ 'Start engine' | t }}
            </button>
            <button
              type="button"
              class="btn btn-danger"
              [disabled]="!v.running"
              (click)="open('stop')"
            >
              {{ 'Stop engine' | t }}
            </button>
          </div>

          <h3 class="sub">{{ 'History' | t }}</h3>
          @if (events().length === 0) {
            <p class="muted">{{ 'No engine events yet.' | t }}</p>
          } @else {
            <ul class="events">
              @for (e of events(); track e.id) {
                <li class="event" [attr.data-kind]="e.kind">
                  <span class="kind">{{ kindText(e.kind) }}</span>
                  <time class="num muted" [attr.datetime]="e.at">{{ when(e.at) }}</time>
                  <span class="actor">{{ e.actor }}</span>
                  @if (e.book_id) {
                    <span class="muted">{{ e.book_id }}</span>
                  }
                  <span class="reason">{{ e.reason }}</span>
                </li>
              }
            </ul>
            @if (olderFrom(); as before) {
              <button type="button" class="btn btn-compact" (click)="loadOlder(before)">
                {{ 'Show older' | t }}
              </button>
            }
          }
        }
      </div>
    </section>

    <app-sheet
      [open]="!!action()"
      labelledBy="engine-control-sheet-title"
      describedBy="engine-control-sheet-message"
      (dismiss)="close()"
    >
      @if (action(); as a) {
        <form
          id="engine-control-form"
          class="sheet-form"
          (submit)="$event.preventDefault(); submit()"
          novalidate
        >
          <h2 id="engine-control-sheet-title">
            {{ a === 'start' ? ('Start the engine?' | t) : ('Stop the engine?' | t) }}
          </h2>
          <p id="engine-control-sheet-message" class="sheet-message">
            {{
              a === 'start'
                ? ('The engine starts for today and trades its books until the close. Your name and reason go into its history.'
                  | t)
                : ('The engine stops at its next event. Working day orders of paper books expire and every book is reconciled. Your name and reason go into its history.'
                  | t)
            }}
          </p>
          <div class="field">
            <label for="engine-control-reason">{{ 'Reason' | t }}</label>
            <textarea
              id="engine-control-reason"
              class="input"
              rows="2"
              [attr.maxlength]="reasonMax"
              [value]="reason()"
              (input)="reason.set($any($event.target).value)"
            ></textarea>
          </div>
          <div class="sheet-actions">
            <button type="button" class="btn" (click)="close()">{{ 'Cancel' | t }}</button>
            <button
              type="submit"
              class="btn"
              [class.btn-danger]="a === 'stop'"
              [disabled]="!canSubmit()"
              [attr.aria-busy]="busy()"
            >
              {{ a === 'start' ? ('Start engine' | t) : ('Stop engine' | t) }}
            </button>
          </div>
        </form>
      }
    </app-sheet>
  `,
  styles: `
    /* It stands below the page's section stack, so it brings the gap itself. */
    :host {
      display: block;
      margin-top: var(--section-gap);
    }
    .figures {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(8rem, 1fr));
      gap: var(--space-2);
      margin: 0 0 var(--space-3);
    }
    .figures dt {
      font-size: var(--text-xs);
    }
    .figures dd {
      margin: 0;
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
      margin-bottom: var(--space-3);
    }
    .actions .btn,
    .btn-compact {
      min-height: 44px;
    }
    .sub {
      font-size: var(--text-sm);
      font-weight: var(--weight-semibold);
    }
    .events {
      margin: 0 0 var(--space-2);
      padding: 0;
      list-style: none;
    }
    .event {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
      padding: var(--space-2) 0;
      border-bottom: 1px solid var(--rule);
      font-size: var(--text-sm);
      overflow-wrap: anywhere;
    }
    .kind {
      font-weight: var(--weight-semibold);
    }
    .reason {
      flex-basis: 100%;
    }
  `,
})
export class EngineControlPanel {
  private readonly api = inject(StreamService);
  private readonly toasts = inject(ToastService);

  protected readonly reasonMax = REASON_MAX;
  protected readonly loadError = new Error(t('Check your connection and try again.'));
  protected readonly state = signal<LoadState>('loading');
  protected readonly view = signal<EngineControlView | null>(null);
  protected readonly events = signal<EngineEventView[]>([]);
  protected readonly olderFrom = signal<number | null>(null);

  protected readonly action = signal<Action | null>(null);
  protected readonly reason = signal('');
  protected readonly busy = signal(false);
  protected readonly canStart = computed(() => {
    const v = this.view();
    return !!v && v.enabled && !v.running && !v.crash_limit_reached;
  });
  protected readonly canSubmit = computed(
    () => !this.busy() && this.reason().trim().length >= REASON_MIN,
  );

  constructor() {
    // The page above holds its first screen until this has answered (REQ-UX-PAGE-8).
    inject(FirstView, { optional: true })?.wait({ status: this.state });
    void this.load();
  }

  async load(): Promise<void> {
    if (this.state() !== 'ready') this.state.set('loading');
    try {
      const [view, history] = await Promise.all([
        this.api.engineControl(),
        this.api.engineHistory(),
      ]);
      this.view.set(view);
      this.events.set(history.items);
      this.olderFrom.set(history.next_before_id ?? null);
      this.state.set('ready');
    } catch {
      this.state.set('failed');
    }
  }

  protected async loadOlder(before: number): Promise<void> {
    try {
      const more = await this.api.engineHistory(before);
      this.events.update((list) => [...list, ...more.items]);
      this.olderFrom.set(more.next_before_id ?? null);
    } catch {
      // The error interceptor already showed the API's message.
    }
  }

  protected latestRun(v: EngineControlView): string {
    const run = v.latest_run;
    if (!run) return t('None yet');
    return `${this.statusText(run.status)}, ${formatDateTime(run.started_at)}`;
  }

  protected when(at: string): string {
    return formatDateTime(at);
  }

  protected kindText(kind: string): string {
    switch (kind) {
      case 'start':
        return t('Started');
      case 'stop':
        return t('Stopped');
      case 'start_request':
        return t('Start asked');
      case 'stop_request':
        return t('Stop asked');
      case 'crash':
        return t('Crashed');
      case 'crash_limit':
        return t('Crash limit');
      case 'flatten':
        return t('Flattened');
      case 'halt':
        return t('Halted');
      default:
        return kind;
    }
  }

  private statusText(status: string): string {
    switch (status) {
      case 'running':
        return t('Running');
      case 'stopped':
        return t('Stopped');
      case 'failed':
        return t('Failed');
      case 'crashed':
        return t('Crashed');
      default:
        return status;
    }
  }

  protected open(a: Action): void {
    this.reason.set('');
    this.action.set(a);
  }

  protected close(): void {
    this.action.set(null);
  }

  protected async submit(): Promise<void> {
    const a = this.action();
    if (!a || !this.canSubmit()) return;
    this.busy.set(true);
    try {
      const reason = this.reason().trim();
      if (a === 'start') {
        await this.api.startEngine(reason);
        this.toasts.success(t('The engine is starting.'));
      } else {
        await this.api.stopEngine(reason);
        this.toasts.success(t('The engine is stopping.'));
      }
      this.close();
      await this.load();
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
    }
  }
}
