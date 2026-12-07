import { ChangeDetectionStrategy, Component, computed, input, signal } from '@angular/core';

import type { Grounding } from '../../../../api/assistant-events';
import type { AnswerInfo as AnswerFacts } from '../chat-state';
import { COPY } from '../copy';
import { dayMonth, shortTime } from '../message-time';

export interface AnswerInfoView {
  lines: string[];
  stale: string | null;
}

/** What the answer's info popover says: data range, staleness, what was not checked, memory claims. */
/** What shaped the answer (CHAT-SAFE-30) and its speed (CHAT-OBS-3). */
export function shapedBy(f: AnswerFacts | null): string[] {
  if (!f) return [];
  const lines: string[] = [];
  if (f.model) lines.push(`Model: ${f.model}`);
  if (f.skill)
    lines.push(`Skill: ${f.skill}${f.skillVersion ? `, version ${f.skillVersion}` : ''}`);
  if (f.instructionsVersion) lines.push(`Your instructions, version ${f.instructionsVersion}`);
  if (f.attachments?.length) lines.push(`Attachments: ${f.attachments.join(', ')}`);
  if (f.tools?.length) lines.push(`Tools: ${f.tools.join(', ')}`);
  const speed: string[] = [];
  if (f.tokensPerSecond) speed.push(`${Math.round(f.tokensPerSecond)} tok/s`);
  if (f.firstTokenMs) speed.push(`first token ${(f.firstTokenMs / 1000).toFixed(1)} s`);
  if (f.totalTokens) speed.push(`${f.totalTokens.toLocaleString('en-GB')} tokens`);
  if (speed.length) lines.push(speed.join(', '));
  return lines;
}

export function answerInfo(
  g: Grounding | null,
  facts: AnswerFacts | null,
  timeZone: string,
  now: number,
): AnswerInfoView {
  const lines: string[] = shapedBy(facts);
  if (!g) return { lines, stale: null };
  if (g.asOf)
    lines.push(
      COPY['C-GRND-10'](dayMonth(g.asOf.oldest, timeZone), dayMonth(g.asOf.newest, timeZone)),
    );
  const verified = g.figures.filter((f) => f.status === 'verified').length;
  if (g.figures.length)
    lines.push(`${verified} of ${g.figures.length} figures checked against Stonks data`);
  for (const n of g.notChecked) lines.push(COPY['C-GRND-5'](n.what, n.reason));
  if (g.memoryClaims.length)
    lines.push(`${COPY['C-GRND-14']}: ${g.memoryClaims.map((m) => m.text).join(', ')}`);
  let stale: string | null = null;
  if (g.stale?.kind === 'prices')
    stale = COPY['C-GRND-6'](g.stale.day ?? '', g.stale.sessions ?? 1);
  if (g.stale?.kind === 'broker_sync' && g.stale.at) {
    const mins = Math.max(1, Math.round((now - g.stale.at) / 60000));
    stale = COPY['C-GRND-13'](
      shortTime(g.stale.at, timeZone),
      mins < 90 ? `${mins} min ago` : `${Math.round(mins / 60)} h ago`,
    );
  }
  return { lines, stale };
}

/** The answer's "i" button with its sources and limits (spec 9.4 grounding). */
@Component({
  selector: 'app-answer-info',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (view().stale; as s) {
      <p class="stale">{{ s }}</p>
    }
    <button
      type="button"
      class="info"
      [attr.aria-expanded]="open()"
      aria-label="About this answer"
      (click)="open.set(!open())"
    >
      <span aria-hidden="true">i</span>
    </button>
    @if (open()) {
      <ul class="pop">
        @for (l of view().lines; track $index) {
          <li>{{ l }}</li>
        } @empty {
          <li>No figures in this answer.</li>
        }
      </ul>
    }
  `,
  styles: `
    :host {
      display: block;
    }
    .stale {
      margin: var(--space-2) 0 0;
      color: var(--warn-ink, var(--ink-2));
      font-size: var(--text-sm);
    }
    .info {
      display: inline-grid;
      place-items: center;
      width: 24px;
      height: 24px;
      border: 1px solid var(--rule);
      border-radius: 50%;
      background: transparent;
      color: var(--ink-2);
      font: inherit;
      font-family: var(--font-mono);
      font-size: var(--text-xs);
      cursor: pointer;
    }
    .info:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    @media (pointer: coarse) {
      .info {
        width: var(--touch-min);
        height: var(--touch-min);
      }
    }
    .pop {
      margin: var(--space-2) 0 0;
      padding: var(--space-3) var(--space-4);
      border: 1px solid var(--rule);
      border-radius: var(--r-sheet);
      background: var(--raise);
      color: var(--ink-2);
      font-size: var(--text-sm);
      list-style: none;
    }
    .pop li + li {
      margin-top: var(--space-1);
    }
  `,
})
export class AnswerInfo {
  readonly grounding = input<Grounding | null>(null);
  readonly facts = input<AnswerFacts | null>(null);
  readonly timeZone = input('Europe/Berlin');
  readonly now = input(0);
  protected readonly open = signal(false);
  protected readonly view = computed(() =>
    answerInfo(this.grounding(), this.facts(), this.timeZone(), this.now()),
  );
}
