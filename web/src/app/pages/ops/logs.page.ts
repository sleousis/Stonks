import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  linkedSignal,
  resource,
  signal,
} from '@angular/core';

import { type AppLogLevel, AppLogsService } from '../../api/app-logs.service';
import type { AppLogLine, AppLogsView } from '../../api/models';
import { formatDateTime } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { UpdatedAgo, autoRefresh } from '../../shared/auto-refresh';
import { PageHeader } from '../../shared/ui/page-header';
import { Segmented, type SegmentOption } from '../../shared/ui/segmented';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { type PillTone, StatusPill } from '../../shared/ui/status-pill';
import { logTitle } from './log-words';

/** The log reloads this often while the tab is visible. */
export const LOGS_REFRESH_MS = 30_000;

type LevelFilter = 'all' | 'warning' | 'error';

const LEVEL_WORDS: Record<AppLogLevel, string> = {
  debug: msg('Debug'),
  info: msg('Info'),
  warning: msg('Warning'),
  error: msg('Error'),
};
const LEVEL_TONES: Record<AppLogLevel, PillTone> = {
  debug: 'neutral',
  info: 'neutral',
  warning: 'warn',
  error: 'negative',
};

/**
 * System > Logs (REQ-OPS-OBS-8): the app's last 500 log lines for admins,
 * newest first, by level and by run. Each line says what happened in words
 * (REQ-OPS-OBS-22) and opens in place to its code, its other fields and its traceback. The server redacts secrets and emails before a
 * line leaves it. `?run=` opens the page on one run, tick, job or request.
 */
@Component({
  selector: 'app-logs-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    PageHeader,
    UpdatedAgo,
    Segmented,
    StatusPill,
    EmptyState,
    ErrorState,
    LoadingState,
    TranslatePipe,
  ],
  template: `
    <app-page-header [title]="'Logs' | t" [description]="standfirst()">
      <app-updated-ago [at]="auto.updatedAt()" />
      <button actions type="button" class="btn" (click)="auto.refresh()">
        {{ 'Refresh' | t }}
      </button>
    </app-page-header>

    <form class="filters" [attr.aria-label]="'Filter the log' | t" (submit)="apply($event)">
      <app-segmented [label]="'Level' | t" [options]="levels" [(value)]="level" />
      <div class="field">
        <label for="log-run">{{ 'Run, job or request id' | t }}</label>
        <div class="run">
          <input
            id="log-run"
            class="input"
            type="search"
            maxlength="120"
            autocomplete="off"
            autocapitalize="off"
            spellcheck="false"
            [value]="typed()"
            (input)="typed.set($any($event.target).value)"
          />
          <button type="submit" class="btn">{{ 'Filter' | t }}</button>
        </div>
      </div>
    </form>

    @if (logs.error() && !shown()) {
      <app-error-state
        [title]="'Could not load the log' | t"
        [error]="logs.error()"
        (retry)="logs.reload()"
      />
    } @else if (!shown()) {
      <app-loading-state [label]="'Reading the log' | t" [rows]="6" />
    } @else {
      @let lines = shown()!.lines;
      @if (logs.error()) {
        <p class="callout" data-tone="warn" role="status">
          {{ 'The log did not reload. These lines are from the last time it did.' | t }}
        </p>
      }
      @if (!lines.length) {
        @if (filtered()) {
          <app-empty-state
            [title]="'No lines match' | t"
            [message]="'Try another level or id. The log starts again when the app restarts.' | t"
          >
            <button type="button" class="btn" (click)="reset()">{{ 'Show all' | t }}</button>
          </app-empty-state>
        } @else {
          <app-empty-state
            [title]="'No log lines yet' | t"
            [message]="'Lines show here as the app works.' | t"
          />
        }
      } @else {
        <ul class="lines" [attr.aria-label]="'Log lines' | t">
          @for (line of lines; track line.number) {
            <li>
              <details>
                <summary>
                  <span class="disclosure-chev" aria-hidden="true"></span>
                  <span class="when num-text">{{ when(line) }}</span>
                  <app-status-pill
                    [status]="line.level"
                    [tone]="tones[line.level]"
                    [label]="words[line.level] | t"
                  />
                  <span class="event">{{ title(line.event) }}</span>
                </summary>
                <dl>
                  <div>
                    <dt>{{ 'Code' | t }}</dt>
                    <dd>{{ line.event }}</dd>
                  </div>
                  @if (line.run_id; as id) {
                    <div>
                      <dt>{{ 'Id' | t }}</dt>
                      <dd>
                        <button type="button" class="link" (click)="only(id)">{{ id }}</button>
                      </dd>
                    </div>
                  }
                  @for (f of fieldsOf(line); track f[0]) {
                    <div>
                      <dt>{{ f[0] }}</dt>
                      <dd>{{ f[1] }}</dd>
                    </div>
                  }
                </dl>
                @if (line.exception) {
                  <pre tabindex="0" [attr.aria-label]="'Error trace' | t">{{ line.exception }}</pre>
                }
              </details>
            </li>
          }
        </ul>
      }
    }
    <p class="hint">
      {{ 'Secrets, emails and chat ids show as ***. Only admins see this page.' | t }}
    </p>
  `,
  styles: `
    @use 'breakpoints' as bp;
    .filters {
      display: flex;
      flex-wrap: wrap;
      align-items: end;
      gap: var(--space-4);
      padding: var(--space-4) 0;
    }
    .field {
      flex: 1 1 16rem;
      max-width: 28rem;
    }
    .run {
      display: flex;
      gap: var(--space-2);
      .input {
        flex: 1;
        min-width: 0;
      }
    }
    .lines {
      margin: 0;
      padding: 0;
      list-style: none;
      li {
        border-top: 1px solid var(--rule);
      }
    }
    summary {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2) var(--space-3);
      padding: var(--space-2) 0;
      cursor: pointer;
      list-style: none;
      &::-webkit-details-marker {
        display: none;
      }
      @include bp.phone {
        min-height: var(--touch-min);
      }
    }
    .when {
      color: var(--muted);
      font-size: var(--text-sm);
    }
    .event {
      flex: 1 1 14rem;
      min-width: 0;
      overflow-wrap: anywhere;
    }
    dl {
      display: grid;
      gap: var(--space-1);
      margin: 0 0 var(--space-3);
      padding-left: var(--space-4);
      font-size: var(--text-sm);
    }
    dl > div {
      display: grid;
      grid-template-columns: minmax(6rem, 10rem) minmax(0, 1fr);
      gap: var(--space-3);
    }
    dt {
      color: var(--muted);
      overflow-wrap: anywhere;
    }
    dd {
      margin: 0;
      overflow-wrap: anywhere;
    }
    .link {
      padding: 0;
      border: 0;
      background: none;
      color: var(--accent);
      font: inherit;
      text-align: left;
      text-decoration: underline;
      cursor: pointer;
      overflow-wrap: anywhere;
      @include bp.phone {
        min-height: var(--touch-min);
      }
    }
    pre {
      max-height: 24rem;
      margin: 0 0 var(--space-3);
      padding: var(--space-3);
      overflow: auto;
      border: 1px solid var(--rule);
      border-radius: var(--r-control);
      background: var(--sunk);
      font-family: var(--font-mono);
      font-size: var(--text-xs);
      white-space: pre-wrap;
      overflow-wrap: anywhere;
    }
    .hint {
      margin-top: var(--space-3);
      color: var(--muted);
      font-size: var(--text-sm);
    }
  `,
})
export class LogsPage {
  private readonly api = inject(AppLogsService);

  /** `?run=`: open on one run, tick, job or request. */
  readonly run = input<string | undefined>();

  protected readonly words = LEVEL_WORDS;
  protected readonly tones = LEVEL_TONES;
  protected readonly levels: SegmentOption<LevelFilter>[] = [
    { value: 'all', label: msg('All') },
    { value: 'warning', label: msg('Warnings and errors') },
    { value: 'error', label: msg('Errors') },
  ];

  protected readonly level = signal<LevelFilter>('all');
  /** What the box says, and the id the list is filtered by. */
  protected readonly typed = linkedSignal(() => this.run() ?? '');
  protected readonly runId = linkedSignal(() => (this.run() ?? '').trim());
  protected readonly filtered = computed(() => this.level() !== 'all' || !!this.runId());

  protected readonly logs = resource({
    params: () => ({ level: this.level(), runId: this.runId() }),
    loader: ({ params }) =>
      this.api.read(params.level === 'all' ? null : params.level, params.runId),
  });
  /** The last lines that loaded: they stay while the next ones load. */
  protected readonly shown = linkedSignal<AppLogsView | null, AppLogsView | null>({
    source: () => (this.logs.hasValue() ? this.logs.value() : null),
    computation: (next, previous) => next ?? previous?.value ?? null,
  });
  protected readonly auto = autoRefresh(() => [this.logs], { everyMs: LOGS_REFRESH_MS });

  protected readonly standfirst = computed(() => {
    const view = this.shown();
    if (!view) return t('What the app wrote to its log, newest first.');
    const n = view.lines.length;
    const since = formatDateTime(view.since);
    return n === 1
      ? t('1 line, newest first. The app started at {since}.', { since })
      : t('{n} lines, newest first. The app started at {since}.', { n, since });
  });

  protected readonly title = logTitle;

  protected when(line: AppLogLine): string {
    return line.at ? formatDateTime(line.at) : '';
  }

  protected fieldsOf(line: AppLogLine): [string, string][] {
    return Object.entries(line.fields);
  }

  protected apply(event: Event): void {
    event.preventDefault();
    this.runId.set(this.typed().trim());
  }

  protected only(id: string): void {
    this.typed.set(id);
    this.runId.set(id);
  }

  protected reset(): void {
    this.level.set('all');
    this.only('');
  }
}
