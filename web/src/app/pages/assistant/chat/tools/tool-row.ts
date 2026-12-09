import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  output,
  signal,
} from '@angular/core';

import type { ToolStatus } from '../../../../api/assistant-events';
import { CodeBlock } from '../../../../shared/markdown/code-block';
import type { LiveToolMeta, ToolRow } from '../chat-state';
import { COPY } from '../copy';
import { LiveClock, formatDuration } from '../live-clock';
import { ViewPrefs } from '../view-prefs';
import { TranslatePipe } from '../../../../core/i18n/translate.pipe';
import { msg, t } from '../../../../core/i18n/translate';

export const STATUS_WORD: Record<ToolStatus, string> = {
  running: msg('Running'),
  waiting: msg('Waiting'),
  done: msg('Done'),
  failed: msg('Failed'),
  timed_out: msg('Timed out'),
  cancelled: msg('Cancelled'),
  not_run: msg('Not run'),
};

/** A friendly label when the catalog sent none: "get_prices" -> "Get prices". */
export function fallbackLabel(name: string): string {
  const words = name.replace(/[_.-]+/g, ' ').trim();
  return words ? words[0].toUpperCase() + words.slice(1) : t('Tool');
}

export function pretty(json: string | null): string {
  if (json === null || json === '') return '';
  try {
    return JSON.stringify(JSON.parse(json), null, 2);
  } catch {
    return json;
  }
}

export function toolStatus(row: ToolRow): ToolStatus {
  if (row.meta) return row.meta.status;
  return row.result === null ? 'running' : 'done';
}

/** The plain reason line under a row that did not finish (C-TOOL-4 to C-TOOL-7, C-TOOL-22). */
export function reasonLine(row: ToolRow): string | null {
  const m = row.meta;
  if (!m) return null;
  switch (m.status) {
    case 'failed':
      return m.reason === 'store_busy'
        ? COPY['C-TOOL-7']
        : COPY['C-TOOL-4'](m.reason ?? t('no reason given'));
    case 'timed_out':
      return COPY['C-TOOL-5'](Math.round((m.durationMs ?? 0) / 1000));
    case 'not_run':
      return m.reason === 'moved_on'
        ? COPY['C-TOOL-22']
        : COPY['C-TOOL-6'](m.reason ?? t('not allowed'));
    default:
      return null;
  }
}

/** The muted line under a row (spec 4.5): progress while it runs, the result when done. */
export function resultLine(row: ToolRow, status: ToolStatus): string | null {
  if (status === 'running') {
    const p = row.progress;
    if (p?.message || typeof p?.pct === 'number') {
      const pct = typeof p.pct === 'number' ? `${Math.round(p.pct)}%` : null;
      return [p.message, pct].filter(Boolean).join(' · ');
    }
    return COPY['C-TOOL-23'];
  }
  if (status !== 'done') return null;
  const summary = (row.meta as LiveToolMeta | null)?.resultSummary;
  return summary || null;
}

/** A finished row's duration, or null while it runs (the live elapsed reads the ticker). */
export function finishedDuration(row: ToolRow): number | null {
  if (row.meta?.durationMs !== undefined) return row.meta.durationMs;
  return row.endedAt !== null ? Math.max(0, row.endedAt - row.startedAt) : null;
}

/**
 * One tool call as a tape row (spec 4.5, CHAT-TOOL-1 to CHAT-TOOL-5,
 * CHAT-PHONE-7): a state glyph, the catalog label, the arguments in short,
 * and the elapsed time or duration in mono. Rows that change data carry
 * "Changes data". One line under it, on a drawn elbow, says the progress or
 * the result. The whole row discloses the arguments and the result inline.
 * Stop lives only in the composer (F10). A change line stays visible when
 * collapsed (CHAT-TOOL-15). Raw JSON shows only in the details (CHAT-TOOL-3).
 */
@Component({
  selector: 'app-tool-row',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, CodeBlock],
  host: { role: 'listitem' },
  template: `
    <button
      type="button"
      class="head"
      [attr.data-status]="status()"
      [attr.data-tool-call]="row().id"
      [attr.aria-expanded]="open()"
      [attr.aria-controls]="'tool-' + row().id"
      (click)="toggle()"
    >
      <span class="glyph" aria-hidden="true">
        <svg viewBox="0 0 12 12" width="12" height="12">
          @switch (status()) {
            @case ('done') {
              <path class="stroke" d="M2.5 6.4 5 8.8 9.6 3.4" />
            }
            @case ('running') {
              <circle class="dot pulse" cx="6" cy="6" r="3" />
            }
            @case ('waiting') {
              <circle class="dot" cx="6" cy="6" r="3" />
            }
            @case ('not_run') {
              <circle class="stroke" cx="6" cy="6" r="4" />
              <path class="stroke" d="M3.3 8.7 8.7 3.3" />
            }
            @case ('cancelled') {
              <circle class="stroke" cx="6" cy="6" r="4" />
              <path class="stroke" d="M3.3 8.7 8.7 3.3" />
            }
            @default {
              <path class="stroke" d="M3 3l6 6M9 3 3 9" />
            }
          }
        </svg>
      </span>
      <span class="visually-hidden">{{ word() }}</span>
      <span class="label">{{ label() }}</span>
      @if (argsSummary(); as a) {
        <span class="args">{{ a }}</span>
      }
      @if (badge() === 'changes') {
        <span class="badge">{{ changesWord }}</span>
      }
      <span class="dur" aria-hidden="true">{{ duration() }}</span>
      <span class="visually-hidden">{{ open() ? hideWord : showWord }}</span>
    </button>
    @if (result(); as line) {
      <p class="result" [attr.data-status]="status()">
        <span class="elbow" aria-hidden="true"></span>
        <span class="rtext">{{ line }}</span>
        @if (status() === 'done' && resultDuration(); as d) {
          <span class="rdur">{{ d }}</span>
        }
      </p>
    }
    @if (row().meta?.change; as change) {
      <p class="change">
        {{ change.summary }}
        @if (change.undo && status() === 'done') {
          <button type="button" class="ghost" (click)="undo.emit(row().id)">
            {{ 'Undo' | t }}
          </button>
        }
      </p>
    }
    @if (reason(); as r) {
      <p class="reason">{{ r }}</p>
    }
    @if (row().meta?.external) {
      <p class="external">{{ externalWord }}</p>
    }
    @if (open()) {
      <div class="details" [id]="'tool-' + row().id">
        <p class="dlabel">{{ 'Arguments' | t }}</p>
        <app-code-block lang="json" [text]="args()" [closed]="true" />
        @if (row().result !== null || full() !== null) {
          <p class="dlabel">{{ 'Result' | t }}</p>
          <app-code-block lang="json" [text]="full() ?? result_()" [closed]="true" />
          @if (row().meta?.trimmed; as t) {
            @if (full() === null) {
              <p class="trim">
                {{ trimmedText(t.shownChars) }}
                <button type="button" class="ghost" [disabled]="loadingAll()" (click)="loadAll()">
                  {{ 'Show all' | t }}
                </button>
              </p>
            }
          }
        }
        @if (fullError()) {
          <p class="reason">{{ 'Cannot load the full result. Try again.' | t }}</p>
        }
      </div>
    }
  `,
  styles: `
    :host {
      display: block;
      border-bottom: 1px solid var(--rule);
      animation: print var(--dur-fast) var(--ease-out);
    }
    @keyframes print {
      from {
        opacity: 0;
      }
    }
    .head {
      display: flex;
      align-items: center;
      gap: var(--space-2);
      width: 100%;
      min-width: 0;
      min-height: 36px;
      padding: 0 var(--space-1);
      border: 0;
      background: transparent;
      color: var(--ink);
      font: inherit;
      font-size: var(--text-sm);
      text-align: left;
      cursor: pointer;
    }
    .head:hover {
      background: var(--hover);
    }
    .head:focus-visible,
    .ghost:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    @media (pointer: coarse) {
      .head,
      .ghost {
        min-height: var(--touch-min);
      }
    }
    .glyph {
      display: inline-grid;
      flex: none;
      place-items: center;
      width: 12px;
      color: var(--ink);
    }
    .glyph svg {
      overflow: visible;
    }
    .stroke {
      fill: none;
      stroke: currentColor;
      stroke-width: 1.6;
      stroke-linecap: round;
      stroke-linejoin: round;
    }
    .dot {
      fill: currentColor;
    }
    [data-status='running'] .glyph {
      color: var(--accent);
    }
    .pulse {
      animation: pulse 1.2s ease-in-out infinite;
    }
    @keyframes pulse {
      0%,
      100% {
        opacity: 1;
      }
      50% {
        opacity: 0.45;
      }
    }
    [data-status='waiting'] .glyph {
      color: var(--warn);
    }
    [data-status='failed'] .glyph,
    [data-status='timed_out'] .glyph {
      color: var(--down);
    }
    [data-status='cancelled'] .glyph,
    [data-status='not_run'] .glyph {
      color: var(--muted);
    }
    .label {
      flex: none;
      max-width: 60%;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .args {
      flex: 1;
      min-width: 0;
      overflow: hidden;
      color: var(--muted);
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .badge {
      flex: none;
      padding: 1px 6px;
      border: 1px solid var(--rule-control);
      border-radius: var(--r-pill);
      color: var(--ink);
      font-size: var(--text-2xs);
      font-weight: var(--weight-label);
      white-space: nowrap;
    }
    .dur {
      flex: none;
      margin-left: auto;
      color: var(--muted);
      font-family: var(--font-mono);
      font-size: var(--text-2xs);
      font-variant-numeric: tabular-nums;
      white-space: nowrap;
    }
    .result {
      display: flex;
      align-items: flex-start;
      gap: var(--space-2);
      margin: -2px 0 var(--space-2) var(--space-1);
      color: var(--muted);
      font-size: var(--text-xs);
      overflow-wrap: anywhere;
    }
    .elbow {
      flex: none;
      width: 12px;
      height: 0.8em;
      margin-left: 5px;
      border-bottom: 1px solid var(--rule-control);
      border-left: 1px solid var(--rule-control);
      border-bottom-left-radius: 2px;
    }
    .rtext {
      min-width: 0;
    }
    .rdur {
      font-family: var(--font-mono);
      font-variant-numeric: tabular-nums;
      white-space: nowrap;
    }
    .rdur::before {
      content: '·';
      margin-right: var(--space-2);
    }
    .ghost {
      min-height: 32px;
      padding: 0 var(--space-3);
      border: 0;
      border-radius: var(--r-ctl);
      background: transparent;
      color: var(--ink-2);
      font: inherit;
      font-size: var(--text-xs);
      cursor: pointer;
    }
    .ghost:hover {
      background: var(--hover);
      color: var(--ink);
    }
    .change,
    .reason,
    .external,
    .trim {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
      margin: 0 0 var(--space-2) calc(12px + var(--space-3));
      font-size: var(--text-sm);
      overflow-wrap: anywhere;
    }
    .change {
      color: var(--ink);
      font-weight: var(--weight-medium);
    }
    .reason {
      color: var(--down);
    }
    .external,
    .trim {
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .details {
      padding: 0 var(--space-1) var(--space-2);
      min-width: 0;
    }
    .dlabel {
      margin: var(--space-2) 0 0;
      color: var(--muted);
      font-size: var(--text-xs);
    }
    @media (max-width: 480px) {
      .label {
        max-width: 70%;
      }
    }
    @media (prefers-reduced-motion: reduce) {
      :host,
      .pulse {
        animation: none;
      }
    }
  `,
})
export class ToolRowView {
  readonly row = input.required<ToolRow>();
  readonly undo = output<string>();
  /** Loads the full result when the model saw a trimmed one (CHAT-TOOL-4). */
  readonly fetchFull = input<((toolCallId: string) => Promise<string | null>) | null>(null);

  private readonly clock = inject(LiveClock);
  private readonly prefs = inject(ViewPrefs);
  protected readonly opened = signal(false);
  protected readonly full = signal<string | null>(null);
  protected readonly loadingAll = signal(false);
  protected readonly fullError = signal(false);
  protected readonly changesWord = COPY['C-TOOL-2'];
  protected readonly externalWord = COPY['C-TOOL-21'];
  protected readonly showWord = COPY['C-TOOL-24-show'];
  protected readonly hideWord = COPY['C-TOOL-24-hide'];

  protected readonly open = computed(() => this.opened() || this.prefs.verbose());
  protected readonly status = computed(() => toolStatus(this.row()));
  protected readonly word = computed(() => t(STATUS_WORD[this.status()]));
  protected readonly label = computed(
    () => this.row().meta?.label || fallbackLabel(this.row().name),
  );
  protected readonly argsSummary = computed(
    () => (this.row().meta as LiveToolMeta | null)?.argsSummary ?? null,
  );
  protected readonly badge = computed(() => this.row().meta?.badge ?? 'reads');
  protected readonly reason = computed(() => reasonLine(this.row()));
  protected readonly args = computed(() => pretty(this.row().args) || '{}');
  protected readonly result_ = computed(() => pretty(this.row().result));
  protected readonly result = computed(() => resultLine(this.row(), this.status()));
  /** Only a running row reads the ticker (F18). */
  protected readonly duration = computed(() => {
    const done = finishedDuration(this.row());
    if (this.status() === 'running' || this.status() === 'waiting')
      return formatDuration(Math.max(0, this.clock.second() - this.row().startedAt));
    return done === null ? '' : formatDuration(done);
  });
  protected readonly resultDuration = computed(() => {
    const d = finishedDuration(this.row());
    return d === null ? null : formatDuration(d);
  });

  /** Open or close the details; the stored result is fetched on the first open (spec 4.5). */
  protected toggle(): void {
    const opening = !this.open();
    this.opened.set(opening);
    const r = this.row();
    if (opening && r.result === null && this.full() === null && this.status() === 'done')
      void this.loadAll();
  }

  protected trimmedText(shown: number): string {
    return COPY['C-TOOL-12'](shown);
  }

  async loadAll(): Promise<void> {
    const fetch = this.fetchFull();
    if (!fetch) return;
    this.loadingAll.set(true);
    this.fullError.set(false);
    const text = await fetch(this.row().id);
    this.loadingAll.set(false);
    if (text === null) this.fullError.set(true);
    else this.full.set(pretty(text));
  }
}
