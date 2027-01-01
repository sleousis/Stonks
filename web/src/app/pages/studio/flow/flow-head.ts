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
    <div class="candle">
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
    @if (pace(); as p) {
      <!-- Said where the candle is chosen, before a trial (REQ-FLOW-TEST-6). -->
      <div class="pace callout" data-tone="warn" role="note">
        <p>{{ say(p.message) }}</p>
        @if (p.fix.edits.length && !readonly()) {
          <button type="button" class="btn btn-compact" (click)="useDaily()">
            {{ say(p.fix.text) }}
          </button>
        }
      </div>
    }
    @if (describing() || doc()?.description) {
      <div class="field">
        <label for="flow-description">
          {{ 'Your note about this strategy' | t }}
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
        {{ 'Add a note about it' | t }}
      </button>
    }
  `,
  styles: `
    @use 'breakpoints' as bp;
    /* One control row beside the views: the candle, when it trades, and a place
       to say it in your own words, which takes a row of its own once used. */
    :host {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2) var(--space-5);
      min-width: 0;
    }
    .candle {
      display: flex;
      align-items: center;
      gap: var(--space-2);
      min-width: 0;
      label {
        color: var(--ink-2);
        font-size: var(--text-sm);
        white-space: nowrap;
      }
      select {
        width: auto;
        min-width: 8rem;
      }
      @include bp.phone {
        flex: 1 1 100%;
        select {
          flex: 1;
        }
      }
    }
    .field:has(textarea) {
      flex: 1 1 100%;
    }
    .pace {
      display: grid;
      flex: 1 1 100%;
      gap: var(--space-2);
      p {
        max-width: var(--measure);
        font-size: var(--text-sm);
      }
      .btn {
        justify-self: start;
      }
    }
    .clock {
      display: flex;
      align-items: center;
      gap: var(--space-2);
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    /* Its words, not its padding, line up with the row above on a row of its own. */
    .describe {
      margin-left: calc(-10px - var(--border-rule));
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
  protected readonly say = say;
  /** The daily run decides once a day, slower than this strategy was drawn for. */
  protected readonly pace = computed(
    () => this.editor.check()?.problems.find((p) => p.code === 'daily_run_is_slower') ?? null,
  );
  /** The description field shows once there is one, or a person asks for it. */
  protected readonly describing = signal(false);

  protected setInterval(interval: string): void {
    if (interval === this.interval()) return;
    void this.editor.apply([{ op: 'set_interval', interval }], {
      label: t('how long each candle is'),
    });
  }

  protected useDaily(): void {
    this.setInterval('1d');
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
