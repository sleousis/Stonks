import { ChangeDetectionStrategy, Component, computed, input, signal } from '@angular/core';

import type { Grounding } from '../../../../api/assistant-events';
import type { AnswerInfo as AnswerFacts } from '../chat-state';
import { COPY } from '../copy';
import { dayMonth, shortTime } from '../message-time';
import { TranslatePipe } from '../../../../core/i18n/translate.pipe';
import { t } from '../../../../core/i18n/translate';
import { activeFormat, personZone } from '../../../../core/format/format';

export interface AnswerInfoView {
  lines: string[];
  stale: string | null;
}

/** What the answer's info popover says: data range, staleness, what was not checked, memory claims. */
/** What shaped the answer (CHAT-SAFE-30) and its speed (CHAT-OBS-3). */
export function shapedBy(f: AnswerFacts | null): string[] {
  if (!f) return [];
  const lines: string[] = [];
  if (f.model) lines.push(t('Model: {model}', { model: f.model }));
  if (f.skill)
    lines.push(
      f.skillVersion
        ? t('Skill: {name}, version {v}', { name: f.skill, v: f.skillVersion })
        : t('Skill: {name}', { name: f.skill }),
    );
  if (f.instructionsVersion)
    lines.push(t('Your instructions, version {v}', { v: f.instructionsVersion }));
  if (f.attachments?.length)
    lines.push(t('Attachments: {names}', { names: f.attachments.join(', ') }));
  if (f.tools?.length) lines.push(t('Tools: {names}', { names: f.tools.join(', ') }));
  const speed: string[] = [];
  if (f.tokensPerSecond) speed.push(t('{n} tok/s', { n: Math.round(f.tokensPerSecond) }));
  if (f.firstTokenMs) speed.push(t('first token {s} s', { s: (f.firstTokenMs / 1000).toFixed(1) }));
  if (f.totalTokens)
    speed.push(t('{n} tokens', { n: f.totalTokens.toLocaleString(activeFormat().locale) }));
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
    lines.push(
      t('{verified} of {total} figures checked against Stonks data', {
        verified,
        total: g.figures.length,
      }),
    );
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
      mins < 90 ? t('{n} min ago', { n: mins }) : t('{n} h ago', { n: Math.round(mins / 60) }),
    );
  }
  return { lines, stale };
}

/** The answer's "i" button with its sources and limits (spec 9.4 grounding). */
@Component({
  imports: [TranslatePipe],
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
      [attr.aria-label]="'About this answer' | t"
      (click)="open.set(!open())"
    >
      <span aria-hidden="true">i</span>
    </button>
    @if (open()) {
      <ul class="pop">
        @for (l of view().lines; track $index) {
          <li>{{ l }}</li>
        } @empty {
          <li>{{ 'No figures in this answer.' | t }}</li>
        }
      </ul>
    }
  `,
  styles: `
    /* Its parts join the answer's figures line (.meta): the button sits
       after the note, the stale line above it and the list under it. */
    :host {
      display: contents;
    }
    .stale {
      flex-basis: 100%;
      order: -1;
      margin: 0;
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
      flex-basis: 100%;
      margin: 0;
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
  readonly timeZone = input(personZone());
  readonly now = input(0);
  protected readonly open = signal(false);
  protected readonly view = computed(() =>
    answerInfo(this.grounding(), this.facts(), this.timeZone(), this.now()),
  );
}
