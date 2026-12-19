import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  Injector,
  afterNextRender,
  computed,
  inject,
  input,
  signal,
} from '@angular/core';

import { t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { INTERVALS, intervalWord } from '../rule-spec';
import { FlowEditor } from './flow-editor';
import { say } from './flow-model';

/**
 * What a strategy says about itself above the map and the step list: how
 * long each candle is, and what it does in the trader's own words. Both
 * views share it, so each can change everything (REQ-FLOW-STEP-1).
 */
@Component({
  selector: 'app-flow-head',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `
    <div class="field">
      <label for="flow-interval">{{ 'Each candle is' | t }}</label>
      <select
        id="flow-interval"
        class="input"
        [disabled]="readonly()"
        (change)="setInterval($any($event.target).value)"
      >
        @for (iv of intervals; track iv) {
          <option [value]="iv" [selected]="iv === interval()">{{ intervalWord(iv) }}</option>
        }
        @if (!intervals.includes($any(interval()))) {
          <option [value]="interval()" selected>{{ intervalWord(interval()) }}</option>
        }
      </select>
    </div>
    @if (clock(); as c) {
      <!-- When it decides and when it trades, the same in a test and the daily run (REQ-FLOW-TIME-5). -->
      <p class="clock">
        <svg class="clock-mark" viewBox="0 0 12 12" aria-hidden="true">
          <circle cx="6" cy="6" r="4.75" />
          <path d="M6 3.25V6l1.9 1.2" />
        </svg>
        <span>{{ c }}</span>
      </p>
    }
    @if (describing() || doc()?.description) {
      <div class="field">
        <label for="flow-description">
          {{ 'What it does, in your words' | t }}
          <span class="optional">{{ 'optional' | t }}</span>
        </label>
        <textarea
          id="flow-description"
          class="input"
          rows="2"
          maxlength="2000"
          [readonly]="readonly()"
          [value]="doc()?.description ?? ''"
          (change)="setDescription($any($event.target).value)"
        ></textarea>
      </div>
    } @else if (!readonly()) {
      <button type="button" class="btn btn-ghost btn-compact describe" (click)="startDescribing()">
        {{ 'Describe it in your words' | t }}
      </button>
    }
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: grid;
      grid-template-columns: minmax(0, 1fr);
      gap: var(--space-3);
      min-width: 0;
      @include bp.from-tablet {
        grid-template-columns: minmax(10rem, 14rem) minmax(0, 1fr);
        align-items: end;
      }
    }
    .describe {
      justify-self: start;
    }
    .describe,
    .field:has(textarea) {
      @include bp.from-tablet {
        grid-column: 1 / -1;
      }
    }
    .clock {
      display: flex;
      align-items: center;
      gap: var(--space-2);
      min-height: var(--input-h);
      color: var(--ink-2);
      font-size: var(--text-sm);
      @include bp.from-tablet {
        grid-row: 1;
        grid-column: 2;
      }
    }
    .clock-mark {
      flex: none;
      width: 14px;
      height: 14px;
      fill: none;
      stroke: currentColor;
      stroke-width: 1.25;
      stroke-linecap: round;
    }
    textarea {
      min-height: var(--input-h);
      padding: var(--space-2) var(--space-3);
      resize: vertical;
    }
    .optional {
      margin-left: var(--space-1);
      color: var(--muted);
      font-weight: var(--weight-regular);
    }
  `,
})
export class FlowHead {
  private readonly editor = inject(FlowEditor);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly injector = inject(Injector);

  readonly readonly = input(false);

  protected readonly doc = this.editor.document;
  protected readonly intervals: readonly string[] = INTERVALS;
  protected readonly intervalWord = intervalWord;
  protected readonly interval = computed(() => this.doc()?.decides?.interval ?? '1d');
  /** "Decides after the close, trades at the next open.", from the server. */
  protected readonly clock = computed(() => say(this.editor.flow()?.clock));
  /** The description field shows once there is one, or a person asks for it. */
  protected readonly describing = signal(false);

  protected setInterval(interval: string): void {
    if (interval === this.interval()) return;
    void this.editor.apply([{ op: 'set_interval', interval }], {
      label: t('how long each candle is'),
    });
  }

  protected startDescribing(): void {
    this.describing.set(true);
    afterNextRender(
      () => this.host.nativeElement.querySelector<HTMLElement>('#flow-description')?.focus(),
      { injector: this.injector },
    );
  }

  protected setDescription(text: string): void {
    void this.editor.apply([{ op: 'set_text', description: text }], {
      label: t('the description'),
      join: 'description',
    });
  }
}
