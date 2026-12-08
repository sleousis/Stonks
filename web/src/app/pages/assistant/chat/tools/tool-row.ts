import { ChangeDetectionStrategy, Component, computed, input, output, signal } from '@angular/core';

import type { ToolStatus } from '../../../../api/assistant-events';
import { CodeBlock } from '../../../../shared/markdown/code-block';
import type { ToolRow } from '../chat-state';
import { COPY } from '../copy';
import { elapsed } from '../status-line';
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

/**
 * One tool call as a tape row (CHAT-TOOL-1 to CHAT-TOOL-5, CHAT-PHONE-7):
 * status glyph and word, label, Reads or Changes data badge, duration and a
 * chevron, collapsed to one line until tapped. A running row has Stop, which
 * stops the turn (CHAT-TOOL-2). A change line stays visible when collapsed
 * (CHAT-TOOL-15). Raw JSON shows only in Details (CHAT-TOOL-3).
 */
@Component({
  selector: 'app-tool-row',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, CodeBlock],
  template: `
    <div class="row" [attr.data-status]="status()" [attr.data-tool-call]="row().id">
      <button
        type="button"
        class="head"
        [attr.aria-expanded]="open()"
        [attr.aria-controls]="'tool-' + row().id"
        (click)="open.set(!open())"
      >
        <span class="glyph" aria-hidden="true">
          <svg viewBox="0 0 12 12" width="12" height="12">
            @switch (status()) {
              @case ('done') {
                <path d="M2 6.5 5 9 10 3" fill="none" stroke="currentColor" stroke-width="1.6" />
              }
              @case ('running') {
                <circle
                  cx="6"
                  cy="6"
                  r="4"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="1.6"
                  stroke-dasharray="3 2"
                />
              }
              @case ('waiting') {
                <circle cx="6" cy="6" r="4" fill="none" stroke="currentColor" stroke-width="1.6" />
              }
              @case ('not_run') {
                <path d="M2.5 6h7" stroke="currentColor" stroke-width="1.6" />
              }
              @case ('cancelled') {
                <path d="M2.5 6h7" stroke="currentColor" stroke-width="1.6" />
              }
              @default {
                <path d="M3 3l6 6M9 3 3 9" stroke="currentColor" stroke-width="1.6" />
              }
            }
          </svg>
        </span>
        <span class="word">{{ word() }}</span>
        <span class="label">{{ label() }}</span>
        <span class="badge" [attr.data-badge]="badge()">{{
          badge() === 'changes' ? changesWord : readsWord
        }}</span>
        <span class="dur" aria-hidden="true">{{ duration() }}</span>
        <span class="chev" aria-hidden="true">{{ open() ? '▾' : '▸' }}</span>
      </button>
      @if (status() === 'running' && turnRunning()) {
        <button
          type="button"
          class="stop"
          [attr.aria-label]="'Stop the answer' | t"
          (click)="stop.emit()"
        >
          {{ 'Stop' | t }}
        </button>
      }
    </div>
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
        @if (row().result !== null) {
          <p class="dlabel">{{ 'Result' | t }}</p>
          <app-code-block lang="json" [text]="full() ?? result()" [closed]="true" />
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
          @if (fullError()) {
            <p class="reason">{{ 'Cannot load the full result. Try again.' | t }}</p>
          }
        }
      </div>
    }
  `,
  styles: `
    :host {
      display: block;
      border-bottom: 1px solid var(--rule);
      animation: print var(--dur-fast, 150ms) var(--ease-out, ease-out);
    }
    @keyframes print {
      from {
        opacity: 0;
        background: var(--accent-soft);
      }
    }
    @media (prefers-reduced-motion: reduce) {
      :host {
        animation: none;
      }
    }
    .row {
      display: flex;
      align-items: center;
      min-width: 0;
    }
    .head {
      display: flex;
      flex: 1;
      align-items: center;
      gap: var(--space-2);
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
    .stop:focus-visible,
    .ghost:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    @media (pointer: coarse) {
      .head,
      .stop,
      .ghost {
        min-height: var(--touch-min);
      }
    }
    .glyph {
      display: inline-grid;
      place-items: center;
      color: var(--ink-2);
    }
    [data-status='done'] .glyph {
      color: var(--up);
    }
    [data-status='failed'] .glyph,
    [data-status='timed_out'] .glyph {
      color: var(--down);
    }
    .word {
      color: var(--ink-2);
      white-space: nowrap;
    }
    .label {
      flex: 1;
      min-width: 0;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .badge {
      padding: 1px 6px;
      border: 1px solid var(--rule);
      border-radius: var(--r-pill);
      color: var(--ink-2);
      font-size: var(--text-2xs);
      white-space: nowrap;
    }
    .badge[data-badge='changes'] {
      border-color: var(--rule-control);
      color: var(--ink);
      font-weight: var(--weight-label);
    }
    .dur {
      color: var(--muted);
      font-family: var(--font-mono);
      font-size: var(--text-2xs);
      font-variant-numeric: tabular-nums;
      white-space: nowrap;
    }
    .chev {
      width: 1em;
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .stop,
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
    .stop:hover,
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
  `,
})
export class ToolRowView {
  readonly row = input.required<ToolRow>();
  readonly turnRunning = input(false);
  /** Server time, ticking while the turn runs. */
  readonly now = input(0);
  readonly stop = output<void>();
  readonly undo = output<string>();
  /** Loads the full result when the model saw a trimmed one (CHAT-TOOL-4). */
  readonly fetchFull = input<((toolCallId: string) => Promise<string | null>) | null>(null);

  protected readonly open = signal(false);
  protected readonly full = signal<string | null>(null);
  protected readonly loadingAll = signal(false);
  protected readonly fullError = signal(false);
  protected readonly readsWord = COPY['C-TOOL-1'];
  protected readonly changesWord = COPY['C-TOOL-2'];
  protected readonly externalWord = COPY['C-TOOL-21'];

  protected readonly status = computed(() => toolStatus(this.row()));
  protected readonly word = computed(() => t(STATUS_WORD[this.status()]));
  protected readonly label = computed(
    () => this.row().meta?.label || fallbackLabel(this.row().name),
  );
  protected readonly badge = computed(() => this.row().meta?.badge ?? 'reads');
  protected readonly reason = computed(() => reasonLine(this.row()));
  protected readonly args = computed(() => pretty(this.row().args) || '{}');
  protected readonly result = computed(() => pretty(this.row().result));
  protected readonly duration = computed(() => {
    const r = this.row();
    if (r.meta?.durationMs !== undefined) return `${(r.meta.durationMs / 1000).toFixed(1)} s`;
    if (this.status() === 'running') return elapsed(Math.max(0, this.now() - r.startedAt));
    return r.endedAt !== null ? `${((r.endedAt - r.startedAt) / 1000).toFixed(1)} s` : '';
  });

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
