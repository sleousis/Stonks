import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';

import type { TurnView } from '../../../api/models';
import { formatDateTime } from '../../../core/format/format';
import { Sheet } from '../../../shared/ui/sheet';
import { EmptyState, ErrorState, LoadingState } from '../../../shared/ui/states';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { msg, t } from '../../../core/i18n/translate';

/** A tool's name in words: the catalog label when known, else its name spelled out. */
export function toolWords(name: string, labels: ReadonlyMap<string, string> = new Map()): string {
  const known = labels.get(name);
  if (known) return known;
  const words = name.replace(/[_-]+/g, ' ').trim();
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : t('Use a tool');
}

/** A turn's outcome in words. */
export function turnStatusText(status: string): string {
  switch (status) {
    case 'done':
      return t('Answered');
    case 'paused':
      return t('Waited for your yes');
    case 'running':
      return t('Still running');
    case 'timeout':
      return t('Ran out of time');
    case 'max_steps':
      return t('Stopped after too many steps');
    case 'model_error':
      return t('The model server failed');
    case 'tools_unavailable':
      return t('The tools could not load');
    default:
      return t('Stopped');
  }
}

/** "Model llama3.1, prompt v2, 3 steps, 1 order draft". */
export function turnMeta(turn: TurnView): string {
  const parts = [
    t('Model {model}', { model: turn.model }),
    t('prompt {version}', { version: turn.prompt_version }),
  ];
  parts.push(t(turn.steps === 1 ? msg('{n} step') : msg('{n} steps'), { n: turn.steps }));
  const drafts = turn.draft_ids.length;
  if (drafts)
    parts.push(t(drafts === 1 ? msg('{n} order draft') : msg('{n} order drafts'), { n: drafts }));
  return parts.join(', ');
}

export interface TraceRow {
  tool: string;
  outcome: string;
}

/**
 * One trace entry of a turn: which tool and how it ended. Metadata only
 * (CHAT-OBS-2): no arguments and no results, which can hold your data.
 */
export function traceRow(
  entry: Record<string, unknown>,
  labels?: ReadonlyMap<string, string>,
): TraceRow {
  const tool = typeof entry['tool'] === 'string' ? entry['tool'] : 'tool';
  let outcome: string;
  if (typeof entry['pending_action'] === 'string') outcome = t('Asked for your yes');
  else if (entry['ok'] === true)
    outcome = entry['confirmed'] === true ? t('Ran after your yes') : t('Ran');
  else outcome = t('Failed');
  return { tool: toolWords(tool, labels), outcome };
}

/**
 * The trace of a conversation: for each turn, the model and prompt version
 * it used, how it ended, and every tool it called and how that call ended. Opened from the conversation header.
 */
@Component({
  selector: 'app-trace-sheet',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, Sheet, LoadingState, EmptyState, ErrorState],
  template: `
    <app-sheet [open]="open()" [wide]="true" labelledBy="trace-title" (dismiss)="closed.emit()">
      <div class="sheet-form trace">
        <h2 id="trace-title">{{ 'How the assistant got there' | t }}</h2>
        @if (error(); as err) {
          <app-error-state
            [title]="'Could not load the trace' | t"
            [error]="err"
            (retry)="retry.emit()"
          />
        } @else if (turns() === null) {
          <app-loading-state [label]="'Loading the trace' | t" [rows]="3" />
        } @else if (rows().length === 0) {
          <app-empty-state
            [title]="'No turns yet' | t"
            [message]="'Each answer you get is recorded here, with every tool it used.' | t"
          />
        } @else {
          <ol class="turns">
            @for (t of rows(); track t.id) {
              <li class="turn">
                <p class="turn-head">
                  <span class="num">{{ t.started }}</span>
                  <span>{{ t.status }}</span>
                </p>
                <p class="muted meta">{{ t.meta }}</p>
                @if (t.calls.length === 0) {
                  <p class="muted">{{ 'No tools used.' | t }}</p>
                } @else {
                  <ol class="calls">
                    @for (c of t.calls; track $index) {
                      <li>
                        <strong>{{ c.tool }}</strong> <span class="muted">{{ c.outcome }}</span>
                      </li>
                    }
                  </ol>
                }
              </li>
            }
          </ol>
        }
        <div class="sheet-actions">
          <button type="button" class="btn" (click)="closed.emit()">{{ 'Close' | t }}</button>
        </div>
      </div>
    </app-sheet>
  `,
  styles: `
    .trace {
      max-height: calc(100dvh - 64px);
      overflow: auto;
    }
    .turns,
    .calls {
      display: grid;
      gap: var(--space-3);
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .turn {
      padding: var(--space-3);
      border-radius: var(--r-ctl);
      background: var(--sunk);
    }
    .turn-head {
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      gap: var(--space-2);
      font-weight: var(--weight-semibold);
    }
    .meta {
      margin: var(--space-1) 0 var(--space-2);
      font-size: var(--text-sm);
    }
    .calls li {
      padding-left: var(--space-3);
      border-left: 2px solid var(--rule-control);
      font-size: var(--text-sm);
      min-width: 0;
    }
  `,
})
export class TraceSheet {
  readonly open = input.required<boolean>();
  /** null while loading. */
  readonly turns = input<readonly TurnView[] | null>(null);
  readonly error = input<unknown>(null);
  /** Tool labels from the catalog, by tool name. */
  readonly labels = input<ReadonlyMap<string, string>>(new Map());
  readonly closed = output<void>();
  readonly retry = output<void>();

  protected readonly rows = computed(() =>
    [...(this.turns() ?? [])].reverse().map((t) => ({
      id: t.id,
      started: formatDateTime(t.started_at),
      status: turnStatusText(t.status),
      meta: turnMeta(t),
      calls: t.trace.map((e) => traceRow(e, this.labels())),
    })),
  );
}
