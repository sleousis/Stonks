import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';

import { ChatSession } from './chat-session';
import { COPY } from './copy';
import type { Plan, PlanItem } from './live-events';
import { ViewPrefs } from './view-prefs';

/** At most this many rows show: the active one and two on each side (spec 4.7). */
export const PLAN_WINDOW = 5;

/** The rows to show and how many are left out (C-PLAN-2). */
export function planWindow(items: readonly PlanItem[]): { rows: PlanItem[]; hidden: number } {
  if (items.length <= PLAN_WINDOW) return { rows: [...items], hidden: 0 };
  let active = items.findIndex((i) => i.status === 'active');
  if (active < 0)
    active = Math.max(
      0,
      items.findIndex((i) => i.status === 'pending'),
    );
  let start = Math.max(0, active - 2);
  start = Math.min(start, items.length - PLAN_WINDOW);
  const rows = items.slice(start, start + PLAN_WINDOW);
  return { rows, hidden: items.length - rows.length };
}

/** Pinned while its turn runs, and after it while items are left (spec 4.7). */
export function planShows(plan: Plan | null, runningRunId: string | null): boolean {
  if (!plan?.items.length) return false;
  if (runningRunId && plan.runId === runningRunId) return true;
  return plan.items.some((i) => i.status === 'pending' || i.status === 'active');
}

/**
 * The plan the model keeps for a task of three or more steps (spec 4.7,
 * stonks.plan). It sits in the dock above the queue. With no plan event
 * there is no card; steps then show in the status line.
 */
@Component({
  selector: 'app-plan-card',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (plan(); as p) {
      <section class="card" [attr.aria-label]="header()">
        <button
          type="button"
          class="head"
          [attr.aria-expanded]="prefs.planOpen()"
          aria-controls="plan-rows"
          (click)="prefs.togglePlan()"
        >
          <span class="chev" [class.turned]="prefs.planOpen()" aria-hidden="true">
            <svg viewBox="0 0 12 12" width="12" height="12"><path d="M4.5 3 7.5 6 4.5 9" /></svg>
          </span>
          <span class="title">{{ header() }}</span>
        </button>
        @if (prefs.planOpen()) {
          <ul id="plan-rows" class="rows" role="list">
            @for (item of shown(); track item.id) {
              <li class="row" [attr.data-status]="item.status">
                <span class="glyph" aria-hidden="true">
                  <svg viewBox="0 0 12 12" width="12" height="12">
                    @switch (item.status) {
                      @case ('done') {
                        <path class="stroke" d="M2.5 6.4 5 8.8 9.6 3.4" />
                      }
                      @case ('active') {
                        <circle class="dot" cx="6" cy="6" r="3" />
                      }
                      @default {
                        <circle class="stroke" cx="6" cy="6" r="3.5" />
                      }
                    }
                  </svg>
                </span>
                <span class="visually-hidden">{{ statusWord(item) }}</span>
                <span class="text">{{ item.text }}</span>
                @if (item.status === 'skipped') {
                  <span class="skip">· {{ skippedWord }}</span>
                }
              </li>
            }
          </ul>
          @if (hidden() > 0) {
            <button type="button" class="more" [attr.aria-expanded]="false" (click)="all.set(true)">
              {{ moreText() }}
            </button>
          }
        }
      </section>
    }
  `,
  styles: `
    :host {
      display: block;
    }
    .card {
      margin: 0 0 var(--space-2);
      padding: var(--space-1) var(--space-3) var(--space-2);
      border: 1px solid var(--rule);
      border-radius: var(--r-sheet);
      background: var(--raise);
    }
    .head,
    .more {
      display: flex;
      align-items: center;
      gap: var(--space-2);
      min-height: 32px;
      padding: 0;
      border: 0;
      background: transparent;
      color: var(--ink);
      font: inherit;
      font-size: var(--text-sm);
      font-variant-numeric: tabular-nums;
      cursor: pointer;
    }
    .more {
      color: var(--muted);
      font-size: var(--text-xs);
      padding-left: calc(12px + var(--space-2));
    }
    .head:focus-visible,
    .more:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
      border-radius: var(--r-tag);
    }
    @media (pointer: coarse) {
      .head,
      .more {
        min-height: var(--touch-min);
      }
    }
    .title {
      font-family: var(--font-body);
    }
    .chev {
      display: inline-grid;
      place-items: center;
      width: 12px;
      color: var(--muted);
      transition: transform var(--dur-fast) var(--ease-out);
    }
    .chev.turned {
      transform: rotate(90deg);
    }
    .chev svg,
    .stroke {
      fill: none;
      stroke: currentColor;
      stroke-width: 1.5;
      stroke-linecap: round;
      stroke-linejoin: round;
    }
    .rows {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .row {
      display: flex;
      align-items: baseline;
      gap: var(--space-2);
      padding: 2px 0;
      color: var(--ink);
      font-size: var(--text-sm);
      overflow-wrap: anywhere;
    }
    .glyph {
      display: inline-grid;
      flex: none;
      place-items: center;
      width: 12px;
      color: var(--muted);
      transform: translateY(1px);
    }
    .dot {
      fill: currentColor;
    }
    [data-status='active'] .glyph {
      color: var(--accent);
      animation: pulse 1.2s ease-in-out infinite;
    }
    [data-status='done'] .text {
      color: var(--muted);
      text-decoration: line-through;
      text-decoration-color: var(--rule-control);
    }
    [data-status='skipped'] .text,
    .skip {
      color: var(--muted);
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
    @media (prefers-reduced-motion: reduce) {
      [data-status='active'] .glyph {
        animation: none;
      }
      .chev {
        transition: none;
      }
    }
  `,
})
export class PlanCard {
  private readonly session = inject(ChatSession);
  protected readonly prefs = inject(ViewPrefs);
  protected readonly all = signal(false);
  protected readonly skippedWord = COPY['C-PLAN-3'];

  protected readonly plan = computed(() => {
    const p = this.session.plan();
    const run = this.session.state().run?.runId ?? null;
    return planShows(p, run) ? p : null;
  });
  protected readonly header = computed(() => {
    const items = this.plan()?.items ?? [];
    return COPY['C-PLAN-1'](items.filter((i) => i.status === 'done').length, items.length);
  });
  private readonly window = computed(() => planWindow(this.plan()?.items ?? []));
  protected readonly shown = computed(() =>
    this.all() ? (this.plan()?.items ?? []) : this.window().rows,
  );
  protected readonly hidden = computed(() => (this.all() ? 0 : this.window().hidden));
  protected readonly moreText = computed(() => COPY['C-PLAN-2'](this.hidden()));

  protected statusWord(item: PlanItem): string {
    switch (item.status) {
      case 'done':
        return COPY['C-PLAN-done'];
      case 'active':
        return COPY['C-PLAN-active'];
      case 'skipped':
        return COPY['C-PLAN-3'];
      default:
        return COPY['C-PLAN-pending'];
    }
  }
}
