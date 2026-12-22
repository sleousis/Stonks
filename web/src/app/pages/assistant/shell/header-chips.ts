import { ChangeDetectionStrategy, Component, computed, inject, input, output } from '@angular/core';

import { MODEL_PORT, OPEN_PHASES } from '../contracts';
import { COPY as CHAT_COPY } from '../chat/copy';
import { MODEL_COPY } from '../chat/model-copy';

import { ModeStamp } from '../../../shared/ui/mode-stamp';
import { ContextMeter } from './context-meter';
import { COPY, copy, hhmm } from './copy';
import type { AssistantStatus, ChatSummary } from './models';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { msg, t } from '../../../core/i18n/translate';
import { personZone } from '../../../core/format/format';

export type ChipSheet = 'envelope' | 'skill' | 'portfolio' | 'model' | 'tools' | 'more';
export type ChipRemoval = 'skill' | 'portfolio' | 'thinking';

/** The envelope chip's words (C-ENV-1, C-ENV-2, C-ENV-3). */
export function envelopeText(
  status: AssistantStatus | null,
  researchOnly: boolean,
  timeZone: string,
): string {
  const env = status?.envelope;
  if (env?.mode === 'frozen' && env.frozenUntil) {
    return copy.envPaused(hhmm(Date.parse(env.frozenUntil), timeZone), env.reason ?? '');
  }
  return researchOnly ? COPY['C-ENV-1'] : COPY['C-ENV-2'];
}

/**
 * The chat's header chips (CHAT-CONV-23, CHAT-SAFE-6): envelope, skill (or
 * No skill), portfolio with its PAPER or LIVE stamp, the model (read only,
 * with capability badges), Thinking, and the context meter. Each chip opens
 * its sheet in one tap. On phones the model chip and the meter move to the
 * More sheet, and the meter returns to the row above 70% (spec 9.8). While
 * the keyboard is open the row is one summary chip.
 */
@Component({
  selector: 'app-header-chips',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, ModeStamp, ContextMeter],
  host: { '[attr.data-compact]': 'compact() || null' },
  template: `
    @if (compact()) {
      <button
        type="button"
        class="chip"
        (click)="opened.emit('more')"
        [attr.aria-label]="'Chat settings: {summary}' | t: { summary: summary() }"
      >
        <span class="text">{{ summary() }}</span>
      </button>
    } @else if (phoneRow()) {
      <!-- A phone's one row: what the assistant may do stays in sight, the rest sits behind More. -->
      <div class="compact-row">
        <button
          type="button"
          class="chip env"
          [attr.data-tone]="envTone()"
          [attr.aria-label]="'What the assistant can do: {text}' | t: { text: envText() }"
          (click)="opened.emit('envelope')"
        >
          <span class="text">{{ envText() }}</span>
        </button>
        <button
          type="button"
          class="chip more"
          [attr.aria-label]="'Chat settings: {summary}' | t: { summary: restSummary() }"
          (click)="opened.emit('more')"
        >
          <svg viewBox="0 0 20 20" aria-hidden="true">
            <circle cx="5" cy="10" r="1.5" />
            <circle cx="10" cy="10" r="1.5" />
            <circle cx="15" cy="10" r="1.5" />
          </svg>
        </button>
      </div>
    } @else {
      <ul class="chips" [attr.aria-label]="'This chat' | t">
        <li>
          <button
            type="button"
            class="chip env"
            [attr.data-tone]="envTone()"
            [attr.aria-label]="'What the assistant can do: {text}' | t: { text: envText() }"
            (click)="opened.emit('envelope')"
          >
            <span class="text">{{ envText() }}</span>
          </button>
        </li>
        <li>
          <button
            type="button"
            class="chip"
            [class.unset]="!chat()?.skillName"
            [class.gone]="!!chat()?.skillDeleted"
            [attr.aria-label]="'Skill: {name}' | t: { name: skillText() }"
            (click)="opened.emit('skill')"
          >
            <span class="text">{{ skillText() }}</span>
          </button>
          @if (chat()?.skillName; as skill) {
            <button
              type="button"
              class="remove"
              [attr.aria-label]="'Remove skill {name}' | t: { name: skill }"
              (click)="removed.emit('skill')"
            >
              <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M6 6l8 8M14 6l-8 8" /></svg>
            </button>
          }
        </li>
        @if (chat()?.portfolioName; as name) {
          <li>
            <button
              type="button"
              class="chip"
              [class.gone]="chat()?.portfolioGone"
              [attr.aria-label]="
                chat()?.portfolioGone
                  ? ('Portfolio: {name}, no longer exists' | t: { name })
                  : chat()?.portfolioLive
                    ? ('Portfolio: {name}, LIVE' | t: { name })
                    : ('Portfolio: {name}, PAPER' | t: { name })
              "
              (click)="opened.emit('portfolio')"
            >
              <span class="text">{{ name }}</span>
              @if (chat()?.portfolioGone) {
                <span class="gone-note">{{ goneWords }}</span>
              } @else {
                <app-mode-stamp [live]="!!chat()?.portfolioLive" />
              }
            </button>
            <button
              type="button"
              class="remove"
              [attr.aria-label]="'Unpin portfolio {name}' | t: { name }"
              (click)="removed.emit('portfolio')"
            >
              <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M6 6l8 8M14 6l-8 8" /></svg>
            </button>
          </li>
        }
        @if (modelText(); as model) {
          <li class="wide-only">
            <button
              type="button"
              class="chip"
              [attr.data-phase]="modelPhase()"
              (click)="openModel()"
            >
              <!-- The name is the visible text (label in name, WCAG 2.5.3). -->
              <span class="visually-hidden">{{ 'Model:' | t }} </span>
              <span class="text">{{ model }}</span>
              @for (b of badges(); track b) {
                <span class="badge"> {{ b | t }}</span>
              }
            </button>
          </li>
        }
        @if (thinkingOn()) {
          <li class="wide-only">
            <button
              type="button"
              class="chip"
              (click)="opened.emit('tools')"
              [attr.aria-label]="'Thinking is on' | t"
            >
              <span class="text">{{ thinking }}</span>
            </button>
            <button
              type="button"
              class="remove"
              [attr.aria-label]="'Turn Thinking off' | t"
              (click)="removed.emit('thinking')"
            >
              <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M6 6l8 8M14 6l-8 8" /></svg>
            </button>
          </li>
        }
        @if (contextPct() !== null) {
          <li class="meter" [class.wide-only]="(contextPct() ?? 0) <= 70">
            <app-context-meter
              [percent]="contextPct() ?? 0"
              [summarizing]="summarizing()"
              (summarize)="summarize.emit()"
            />
          </li>
        }
        <li>
          <button
            type="button"
            class="chip more"
            [attr.aria-label]="'More chat settings' | t"
            (click)="opened.emit('more')"
          >
            <svg viewBox="0 0 20 20" aria-hidden="true">
              <circle cx="5" cy="10" r="1.5" />
              <circle cx="10" cy="10" r="1.5" />
              <circle cx="15" cy="10" r="1.5" />
            </svg>
          </button>
        </li>
      </ul>
    }
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: block;
      min-width: 0;
    }
    .compact-row {
      display: flex;
      align-items: center;
      gap: var(--space-1);
      min-width: 0;
    }
    .compact-row .env {
      min-width: var(--touch-min);
    }
    .compact-row .more {
      flex: none;
    }
    .chips {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .chip {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      max-width: 22rem;
      min-height: 32px;
      padding: 0 12px;
      border: 1px solid var(--rule-control);
      border-radius: var(--r-pill);
      background: var(--raise);
      color: var(--ink);
      font: inherit;
      font-size: var(--text-sm);
      cursor: pointer;
      transition: background var(--dur-fast) var(--ease-out);
    }
    .chip:hover {
      background: var(--sunk);
    }
    .chips li:has(> .remove) {
      display: inline-flex;
      align-items: center;
    }
    .chips li:has(> .remove) .chip {
      border-top-right-radius: 0;
      border-bottom-right-radius: 0;
      border-right: 0;
    }
    .remove {
      display: inline-grid;
      place-items: center;
      width: 32px;
      min-height: 32px;
      padding: 0;
      border: 1px solid var(--rule-control);
      border-radius: 0 var(--r-pill) var(--r-pill) 0;
      background: var(--raise);
      color: var(--ink-2);
      cursor: pointer;
    }
    .remove:hover {
      background: var(--sunk);
      color: var(--ink);
    }
    .remove svg {
      width: 14px;
      height: 14px;
      stroke: currentColor;
      stroke-width: 1.8;
      stroke-linecap: round;
      fill: none;
    }
    .chip.unset {
      color: var(--ink-2);
    }
    .chip.gone {
      border-style: dashed;
    }
    .chip.gone .text {
      color: var(--muted);
      text-decoration: line-through;
    }
    .gone-note {
      color: var(--ink-2);
      font-size: var(--text-xs);
      white-space: nowrap;
    }
    .chip.env[data-tone='warn'] {
      border-color: var(--warn);
    }
    .text {
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      min-width: 0;
    }
    .badge {
      padding: 0 6px;
      border-radius: var(--r-tag);
      background: var(--sunk);
      color: var(--ink-2);
      font-size: var(--text-2xs);
    }
    .more {
      padding: 0 8px;
    }
    .more svg {
      width: 16px;
      height: 16px;
      fill: currentColor;
    }
    @media (pointer: coarse) {
      .chip {
        min-height: var(--touch-min);
      }
      .more {
        min-width: var(--touch-min);
        justify-content: center;
      }
    }
    @include bp.phone {
      .chips {
        flex-wrap: nowrap;
        overflow-x: auto;
        scrollbar-width: none;
      }
      .chip {
        min-height: var(--touch-min);
        max-width: 14rem;
      }
      .more {
        min-width: var(--touch-min);
        justify-content: center;
      }
      .wide-only {
        display: none;
      }
    }
  `,
})
export class HeaderChips {
  /** A pinned portfolio deleted or archived since (CHAT-LIST-11). */
  protected readonly goneWords = CHAT_COPY['C-TOOL-14'];
  readonly status = input<AssistantStatus | null>(null);
  readonly chat = input<ChatSummary | null>(null);
  readonly researchOnly = input(true);
  readonly contextPct = input<number | null>(null);
  readonly timeZone = input(personZone());
  readonly compact = input(false);
  /** The phone header's one row (F17): what the assistant may do, then More. */
  readonly phoneRow = input(false);
  readonly summarizing = input(false);
  readonly opened = output<ChipSheet>();
  /** A chip's remove button: skill off, portfolio unpinned, Thinking off (CHAT-CONV-23). */
  readonly removed = output<ChipRemoval>();
  readonly summarize = output<void>();

  protected readonly thinking = COPY['C-HEAD-4'];
  private readonly model = inject(MODEL_PORT);
  /** The chat's model, a running switch's phase, or a pick after this answer (CHAT-MODEL-3, -9). */
  protected readonly modelText = computed(() => {
    const models = this.model.models();
    if (!models.length) return this.status()?.model ?? null;
    const key = this.chat()?.id ?? 'new';
    const label = (id: string | null) => models.find((m) => m.id === id)?.label ?? id;
    const after = this.model.afterAnswer()[key];
    if (after) return MODEL_COPY.afterAnswer(label(after) ?? after);
    const sw = this.model.current();
    if (sw && OPEN_PHASES.includes(sw.status)) {
      if (sw.status === 'unloading') return MODEL_COPY.unloading(sw.fromLabel ?? '');
      if (sw.status === 'warming') return MODEL_COPY.warming(sw.toLabel);
      return MODEL_COPY.loading(sw.toLabel);
    }
    const def = this.model.defaultId();
    const picked = this.model.lockToDefault() ? def : (this.chat()?.model ?? def);
    return label(picked);
  });
  protected readonly modelPhase = computed(() => {
    const sw = this.model.current();
    return sw && OPEN_PHASES.includes(sw.status) ? sw.status : null;
  });

  protected openModel(): void {
    if (this.model.models().length > 1) this.model.requestOpen();
    else this.opened.emit('model');
  }
  protected readonly envText = computed(() =>
    envelopeText(this.status(), this.researchOnly(), this.timeZone()),
  );
  protected readonly envTone = computed(() =>
    this.status()?.envelope.mode === 'frozen' ? 'warn' : null,
  );
  /** A deleted skill reads as such, so the chip never claims one that is gone (CHAT-SKILL-12). */
  protected readonly skillText = computed(() => {
    const c = this.chat();
    if (c?.skillDeleted) return COPY['C-HEAD-1-GONE'];
    return c?.skillName ?? COPY['C-HEAD-1'];
  });
  protected readonly thinkingOn = computed(
    () => !!this.chat()?.thinking && !!this.status()?.capabilities.thinking,
  );
  protected readonly badges = computed(() => {
    const caps = this.status()?.capabilities;
    const out: string[] = [];
    if (caps?.tools) out.push(msg('Tools'));
    if (caps?.vision) out.push(msg('Images'));
    if (caps?.thinking) out.push(msg('Thinking'));
    return out;
  });
  /** The phone row's More: the envelope already shows beside it. */
  protected readonly restSummary = computed(() => this.summaryParts().slice(1).join(' · '));
  protected readonly summary = computed(() => this.summaryParts().join(' · '));
  private readonly summaryParts = computed(() => {
    const parts = [this.envText(), this.skillText()];
    const name = this.chat()?.portfolioName;
    if (name && this.chat()?.portfolioGone) parts.push(`${name} ${this.goneWords}`);
    else if (name) parts.push(`${name} ${this.chat()?.portfolioLive ? t('LIVE') : t('PAPER')}`);
    return parts;
  });
}
