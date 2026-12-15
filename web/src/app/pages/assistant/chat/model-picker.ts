import {
  ChangeDetectionStrategy,
  Component,
  type ElementRef,
  computed,
  effect,
  inject,
  input,
  signal,
  untracked,
  viewChild,
} from '@angular/core';

import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { ATTACHMENTS_PORT, MODEL_PORT, type ModelChoice, OPEN_PHASES } from '../contracts';
import { ChatSession } from './chat-session';
import { MODEL_COPY } from './model-copy';

export interface PickerRow {
  id: string;
  label: string;
  hint: string;
  /** The state line: Loaded, About 9 s to load, Not installed, ... (CHAT-MODEL-31). */
  state: string;
  current: boolean;
  disabled: boolean;
  /** A line under the row: no images, no research (CHAT-MODEL-29, -30). */
  warning: string | null;
  /** What the model can do: Tools, Images, Thinking (CHAT-CONV-15). */
  badges: string[];
}

/** The picker's rows. Pure, for the spec. */
export function pickerRows(
  models: readonly ModelChoice[],
  currentId: string | null,
  opts: { locked: boolean; defaultId: string | null; hasImage: boolean },
): PickerRow[] {
  const visionModel = models.find((m) => m.supportsVision)?.label ?? null;
  return models.map((m) => {
    const locked = opts.locked && m.id !== opts.defaultId;
    const state = locked ? MODEL_COPY.locked : m.stateText;
    let warning: string | null = null;
    if (opts.hasImage && !m.supportsVision)
      warning = MODEL_COPY.noVision(m.label, visionModel !== m.label ? visionModel : null);
    else if (!m.research) warning = MODEL_COPY.noResearch(m.label);
    return {
      id: m.id,
      label: m.label,
      hint: m.hint,
      state,
      current: m.id === currentId,
      disabled:
        m.id !== currentId && (locked || m.state === 'not_installed' || m.state === 'load_failed'),
      warning,
      badges: modelBadges(m),
    };
  });
}

/**
 * The capability badges of one model (CHAT-CONV-15). Every model in the
 * catalogue calls tools, since the chat runs on them, so Tools is always
 * there. Images and Thinking follow what the server says the model can do.
 */
export function modelBadges(m: ModelChoice): string[] {
  const out = [MODEL_COPY.badgeTools];
  if (m.supportsVision) out.push(MODEL_COPY.badgeImages);
  if (m.supportsThinking) out.push(MODEL_COPY.badgeThinking);
  return out;
}

/**
 * The model picker in the composer bar (CHAT-MODEL-9, -26, -27, -29, -31):
 * the chat's model on a button, and a list of the catalog's models with a
 * one-line hint and each model's state. A popover above the button on a
 * wide screen, a bottom sheet on a phone. Picking during an answer waits for
 * the answer ("X after this answer"), or Stop and switch.
 */
@Component({
  selector: 'app-model-picker',
  imports: [TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '(document:keydown.escape)': 'onEscape($event)' },
  template: `
    @if (rows().length > 1) {
      <button
        #trigger
        type="button"
        class="trigger"
        aria-haspopup="dialog"
        [attr.aria-expanded]="open()"
        [attr.aria-controls]="id"
        [attr.aria-label]="'Model: {name}' | t: { name: triggerText() }"
        (click)="toggle()"
      >
        <span class="name">{{ triggerText() }}</span>
        <svg viewBox="0 0 12 12" width="10" height="10" aria-hidden="true">
          <path
            d="M2.5 4.5 6 8l3.5-3.5"
            fill="none"
            stroke="currentColor"
            stroke-width="1.6"
            stroke-linecap="round"
            stroke-linejoin="round"
          />
        </svg>
      </button>
      @if (open()) {
        <!-- eslint-disable-next-line @angular-eslint/template/click-events-have-key-events, @angular-eslint/template/interactive-supports-focus -->
        <div class="scrim" (click)="close()"></div>
        <div
          class="panel"
          role="dialog"
          [id]="id"
          [attr.aria-labelledby]="id + '-t'"
          (focusout)="onFocusOut($event)"
        >
          <h3 class="title" [id]="id + '-t'">{{ title }}</h3>
          <div
            class="list"
            role="radiogroup"
            tabindex="-1"
            [attr.aria-labelledby]="id + '-t'"
            (keydown)="onArrow($event)"
          >
            @for (r of rows(); track r.id; let first = $first) {
              <button
                type="button"
                class="row"
                role="radio"
                [attr.aria-checked]="r.current"
                [attr.aria-disabled]="r.disabled ? 'true' : null"
                [attr.data-model]="r.id"
                [attr.data-autofocus]="r.current || null"
                (click)="choose(r)"
              >
                <span class="mark" aria-hidden="true">
                  @if (r.current) {
                    <svg viewBox="0 0 16 16" width="14" height="14">
                      <path
                        d="M3.5 8.5 6.5 11.5 12.5 4.5"
                        fill="none"
                        stroke="currentColor"
                        stroke-width="2"
                        stroke-linecap="round"
                        stroke-linejoin="round"
                      />
                    </svg>
                  }
                </span>
                <span class="body">
                  <span class="label">{{ r.label }}</span>
                  @if (r.hint) {
                    <span class="hint">{{ r.hint }}</span>
                  }
                  <span class="badges">
                    @for (b of r.badges; track b) {
                      <span class="badge">{{ b }}</span>
                    }
                  </span>
                  <span class="state" [class.bad]="r.disabled">{{ r.state }}</span>
                  @if (r.warning) {
                    <span class="warning">{{ r.warning }}</span>
                  }
                </span>
              </button>
            }
          </div>
          @if (sharedLine(); as l) {
            <p class="line">{{ l }}</p>
          }
          @if (model.busyMessage(); as b) {
            <p class="line">{{ b }}</p>
          }
          @if (pendingLabel(); as p) {
            <div class="pending">
              <p class="line">{{ afterText(p) }}</p>
              <button type="button" class="stop" (click)="stopAndSwitch()">{{ stopWord }}</button>
            </div>
          }
        </div>
      }
    }
  `,
  styles: `
    :host {
      position: relative;
      display: inline-flex;
      min-width: 0;
    }
    .trigger {
      display: inline-flex;
      align-items: center;
      gap: var(--space-1);
      min-height: 32px;
      min-width: 0;
      max-width: min(14rem, 100%);
      padding: 0 var(--space-2) 0 var(--space-3);
      border: 1px solid var(--rule);
      border-radius: var(--r-pill);
      background: transparent;
      color: var(--ink-2);
      font: inherit;
      font-size: var(--text-xs);
      cursor: pointer;
    }
    .trigger:hover {
      background: var(--hover);
      color: var(--ink);
    }
    .trigger[aria-expanded='true'] {
      border-color: var(--accent);
      color: var(--accent);
    }
    .name {
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .trigger:focus-visible,
    .row:focus-visible,
    .stop:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    @media (pointer: coarse) {
      .trigger {
        min-height: var(--touch-min);
      }
    }
    @media (max-width: 480px) {
      .trigger {
        padding: 0 var(--space-1) 0 var(--space-2);
      }
    }
    .scrim {
      position: fixed;
      inset: 0;
      z-index: var(--z-menu);
      background: transparent;
    }
    .panel {
      position: absolute;
      bottom: calc(100% + var(--space-2));
      left: 0;
      z-index: calc(var(--z-menu) + 1);
      width: min(22rem, calc(100vw - 2 * var(--space-4)));
      padding: var(--space-3);
      border: 1px solid var(--rule-control);
      border-radius: var(--r-sheet);
      background: var(--raise);
      box-shadow: var(--shadow-overlay);
    }
    .title {
      margin: 0 0 var(--space-2);
      color: var(--ink);
      font-size: var(--text-sm);
      font-weight: var(--weight-title);
    }
    .list {
      display: grid;
      gap: var(--space-1);
    }
    .row {
      display: grid;
      grid-template-columns: 1.25rem 1fr;
      gap: var(--space-2);
      width: 100%;
      min-height: var(--touch-min);
      padding: var(--space-2);
      border: 1px solid transparent;
      border-radius: var(--r-ctl);
      background: transparent;
      color: var(--ink);
      font: inherit;
      text-align: left;
      cursor: pointer;
    }
    .row:hover {
      background: var(--hover);
    }
    .row[aria-checked='true'] {
      border-color: var(--accent-line);
      background: var(--accent-soft);
    }
    .row[aria-disabled='true'] {
      cursor: not-allowed;
    }
    .row[aria-disabled='true'] .label,
    .row[aria-disabled='true'] .hint {
      color: var(--muted);
    }
    .mark {
      padding-top: 2px;
      color: var(--accent);
    }
    .body {
      display: grid;
      gap: 2px;
      min-width: 0;
    }
    .label {
      font-size: var(--text-sm);
      font-weight: var(--weight-label);
    }
    .hint,
    .badges {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-1);
    }
    .badge {
      padding: 0 var(--space-1);
      border: 1px solid var(--rule);
      border-radius: var(--r-tag);
      color: var(--ink-2);
      font-size: var(--text-xs);
    }
    .state {
      color: var(--ink-2);
      font-size: var(--text-xs);
    }
    .state.bad {
      color: var(--down);
    }
    .warning {
      color: var(--warn);
      font-size: var(--text-xs);
    }
    .line {
      margin: var(--space-2) 0 0;
      color: var(--ink-2);
      font-size: var(--text-xs);
    }
    .pending {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
      margin-top: var(--space-2);
    }
    .pending .line {
      flex: 1;
      margin: 0;
    }
    .stop {
      min-height: var(--touch-min);
      padding: 0 var(--space-3);
      border: 1px solid var(--rule-control);
      border-radius: var(--r-ctl);
      background: var(--raise);
      color: var(--ink);
      font: inherit;
      font-size: var(--text-sm);
      cursor: pointer;
    }
    /* A phone gets a bottom sheet (CHAT-MODEL-31). */
    @media (max-width: 599.98px) {
      .scrim {
        background: var(--scrim);
      }
      .panel {
        position: fixed;
        inset: auto 0 0 0;
        width: auto;
        max-height: 80vh;
        overflow-y: auto;
        padding: var(--space-4) var(--space-4) max(var(--space-4), env(safe-area-inset-bottom));
        border-radius: var(--r-sheet) var(--r-sheet) 0 0;
      }
    }
  `,
})
export class ModelPicker {
  /** The composer's draft key, for the image check (CHAT-MODEL-29). */
  readonly draftKey = input('new');
  protected readonly model = inject(MODEL_PORT);
  private readonly session = inject(ChatSession);
  private readonly attachments = inject(ATTACHMENTS_PORT);
  private readonly trigger = viewChild<ElementRef<HTMLButtonElement>>('trigger');

  protected readonly id = `model-picker-${Math.random().toString(36).slice(2, 8)}`;
  protected readonly title = MODEL_COPY.pickerTitle;
  protected readonly stopWord = MODEL_COPY.stopAndSwitch;
  readonly open = signal(false);

  private readonly key = computed(() => this.session.state().conversationId ?? this.draftKey());
  protected readonly pendingId = computed(() => this.model.afterAnswer()[this.key()] ?? null);
  protected readonly pendingLabel = computed(() => {
    const id = this.pendingId();
    return id ? (this.model.models().find((m) => m.id === id)?.label ?? id) : null;
  });
  private readonly hasImage = computed(() =>
    this.attachments
      .chips(this.draftKey())()
      .some((c) => c.kind === 'image'),
  );
  readonly rows = computed(() =>
    pickerRows(this.model.models(), this.pendingId() ?? this.session.modelId(), {
      locked: this.model.lockToDefault(),
      defaultId: this.model.defaultId(),
      hasImage: this.hasImage(),
    }),
  );
  /** The trigger's words: the chat's model, a running switch, or a pick after this answer. */
  readonly triggerText = computed(() => {
    const p = this.pendingLabel();
    if (p) return MODEL_COPY.afterAnswer(p);
    const id = this.session.modelId();
    return this.model.models().find((m) => m.id === id)?.label ?? id ?? '';
  });
  /** CHAT-MODEL-26: someone else uses the loaded model, without naming them. */
  protected readonly sharedLine = computed(() => {
    const loaded = this.model.loadedLabel();
    if (!this.model.othersUsing() || !loaded) return null;
    const target = this.model.models().find((m) => m.id !== this.model.loaded());
    return MODEL_COPY.othersUsing(loaded, target?.estimateS ?? null);
  });

  constructor() {
    // The header chip opens the picker (CHAT-MODEL-31).
    let seen = untracked(() => this.model.openRequests());
    effect(() => {
      const n = this.model.openRequests();
      if (n === seen) return;
      seen = n;
      untracked(() => this.show());
    });
  }

  protected toggle(): void {
    if (this.open()) this.close();
    else this.show();
  }

  /** Where focus was when the list opened, for a close while the button is hidden. */
  private opener: HTMLElement | null = null;

  private show(): void {
    this.opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    this.open.set(true);
    queueMicrotask(() => {
      const panel = document.getElementById(this.id);
      const first =
        panel?.querySelector<HTMLElement>('[data-autofocus="true"]') ??
        panel?.querySelector<HTMLElement>('.row');
      first?.focus();
    });
  }

  close(): void {
    if (!this.open()) return;
    this.open.set(false);
    const button = this.trigger()?.nativeElement;
    // Under 480 px the button is hidden and More opened the list (spec 5.6).
    const hidden = !button || getComputedStyle(button).display === 'none';
    (hidden ? this.opener : button)?.focus();
    this.opener = null;
  }

  /** Up and Down move between the models, as in any radio group. */
  protected onArrow(e: KeyboardEvent): void {
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
    const rows = Array.from(
      document.getElementById(this.id)?.querySelectorAll<HTMLElement>('.row') ?? [],
    );
    const at = rows.indexOf(document.activeElement as HTMLElement);
    if (!rows.length) return;
    e.preventDefault();
    const step = e.key === 'ArrowDown' ? 1 : -1;
    rows[(at + step + rows.length) % rows.length].focus();
  }

  /** Tabbing out of the list closes it, so no open popover is left behind. */
  protected onFocusOut(e: FocusEvent): void {
    const next = e.relatedTarget as Node | null;
    const panel = document.getElementById(this.id);
    if (!next || panel?.contains(next) || next === this.trigger()?.nativeElement) return;
    this.open.set(false);
  }

  protected onEscape(e: Event): void {
    if (!this.open()) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    this.close();
  }

  protected async choose(r: PickerRow): Promise<void> {
    if (r.disabled) return;
    this.close();
    const sw = this.model.current();
    const runningSwitch = !!sw && OPEN_PHASES.includes(sw.status);
    if (r.current && !this.pendingId() && !runningSwitch) return;
    await this.session.setModel(r.id);
  }

  protected afterText(label: string): string {
    return MODEL_COPY.afterAnswer(label);
  }

  protected async stopAndSwitch(): Promise<void> {
    const id = this.pendingId();
    this.close();
    if (id) await this.session.setModel(id, true);
  }
}
