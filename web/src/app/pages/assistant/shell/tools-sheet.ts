import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  input,
  output,
  signal,
  untracked,
} from '@angular/core';

import { AssistantService } from '../../../api/assistant.service';
import { errorMessage } from '../../../core/http/api-error';
import { COPY, copy } from './copy';
import type { ToolCatalog } from './models';
import { PanelSheet } from './panel-sheet';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';

export interface ToolsChange {
  toolCategories?: readonly string[] | null;
  askBeforeChange?: boolean;
  thinking?: boolean;
}

/**
 * Tools for this chat (CHAT-CONV-14, CHAT-TOOL-16): each category with its
 * plain description and a switch, the research writes that run without
 * asking, the Ask before any change switch with the C-ENV-5 hint, and
 * Thinking when the model can think. A change goes up as one patch; the
 * page saves it with `updateAssistantConversation`.
 */
@Component({
  selector: 'app-tools-sheet',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, PanelSheet],
  template: `
    <app-panel-sheet [open]="open()" [title]="'Tools' | t" (dismiss)="dismiss.emit()">
      @if (state() === 'loading') {
        <p class="muted" role="status">{{ 'Loading tools' | t }}</p>
      } @else if (state() === 'error') {
        <div class="callout" data-tone="loss" role="alert">
          <p>{{ error() }}</p>
          <button type="button" class="btn btn-compact" (click)="load()">
            {{ 'Retry' | t }}
          </button>
        </div>
      } @else if (catalog(); as cat) {
        <ul class="rows">
          @for (c of cat.categories; track c.id) {
            <li class="row">
              <div class="what">
                <span class="name">{{ c.label }}</span>
                <span class="about">{{ c.description }}</span>
              </div>
              <button
                type="button"
                class="switch-control"
                role="switch"
                [attr.aria-checked]="isOn(c.id)"
                [attr.aria-label]="c.label"
                (click)="toggle(c.id)"
              >
                <span class="track"><span class="thumb"></span></span>
              </button>
            </li>
          }
        </ul>
        <div class="row ask">
          <div class="what">
            <span class="name">{{ askLabel }}</span>
            <span class="about" id="ask-hint">{{ askHint() }}</span>
          </div>
          <button
            type="button"
            class="switch-control"
            role="switch"
            aria-describedby="ask-hint"
            [attr.aria-checked]="askBeforeChange()"
            [attr.aria-label]="askLabel"
            (click)="changed.emit({ askBeforeChange: !askBeforeChange() })"
          >
            <span class="track"><span class="thumb"></span></span>
          </button>
        </div>
        @if (thinkingAvailable()) {
          <div class="row">
            <div class="what">
              <span class="name">{{ thinkingLabel }}</span>
              <span class="about">{{
                'The model thinks before it answers. Slower, often better on hard questions.' | t
              }}</span>
            </div>
            <button
              type="button"
              class="switch-control"
              role="switch"
              [attr.aria-checked]="thinking()"
              [attr.aria-label]="thinkingLabel"
              (click)="changed.emit({ thinking: !thinking() })"
            >
              <span class="track"><span class="thumb"></span></span>
            </button>
          </div>
        }
      }
    </app-panel-sheet>
  `,
  styles: `
    .rows {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-3);
      min-height: var(--row-h);
      padding: var(--space-2) 0;
      border-bottom: 1px solid var(--rule);
    }
    .ask {
      margin-top: var(--space-3);
    }
    .what {
      display: grid;
      gap: 2px;
      min-width: 0;
    }
    .name {
      font-weight: var(--weight-medium);
    }
    .about,
    .muted {
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
  `,
})
export class ToolsSheet {
  private readonly api = inject(AssistantService);

  readonly open = input(false);
  readonly conversationId = input<string | null>(null);
  /** null: every category on (the default). */
  readonly enabled = input<readonly string[] | null>(null);
  readonly askBeforeChange = input(false);
  readonly thinking = input(false);
  readonly thinkingAvailable = input(false);
  readonly changed = output<ToolsChange>();
  readonly dismiss = output<void>();

  protected readonly askLabel = COPY['C-ENV-5'];
  protected readonly thinkingLabel = COPY['C-HEAD-4'];
  protected readonly catalog = signal<ToolCatalog | null>(null);
  protected readonly state = signal<'idle' | 'loading' | 'ready' | 'error'>('idle');
  protected readonly error = signal('');
  protected readonly askHint = computed(() => copy.envAsk(this.catalog()?.researchWrites ?? []));

  constructor() {
    effect(() => {
      if (this.open()) untracked(() => void this.load());
    });
  }

  async load(): Promise<void> {
    this.state.set('loading');
    try {
      this.catalog.set(await this.api.tools(this.conversationId()));
      this.state.set('ready');
    } catch (err) {
      this.error.set(errorMessage(err));
      this.state.set('error');
    }
  }

  protected isOn(id: string): boolean {
    const on = this.enabled();
    return on === null ? true : on.includes(id);
  }

  protected toggle(id: string): void {
    const all = (this.catalog()?.categories ?? []).map((c) => c.id);
    const current = this.enabled() ?? all;
    const next = current.includes(id) ? current.filter((c) => c !== id) : [...current, id];
    this.changed.emit({ toolCategories: next.length === all.length ? null : next });
  }
}
