import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  Injector,
  afterNextRender,
  computed,
  effect,
  inject,
  input,
  output,
  untracked,
} from '@angular/core';

import type { BlockCatalogue, FlowDocument, FlowNote } from '../../../api/models';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { BlockValueMark } from './block-value';
import { flashChanged } from './flash';
import { FlowEditor } from './flow-editor';
import { FlowLive } from './flow-live';
import {
  type Lane,
  nameOf,
  neverSells,
  notesOf,
  say,
  sellsWords,
  sentenceOf,
  stepLanes,
} from './flow-model';

/** One sentence of the strategy, and the block it opens. */
export interface Said {
  id: string;
  name: string;
  sentence: string;
  /** What to say beside it: names chosen with hindsight, with their day (REQ-FLOW-BLOCK-16). */
  notes: string[];
  /** Not used: it does not reach Holdings (REQ-FLOW-WIRE-5). */
  unused: boolean;
  /** Switched off by a person (REQ-FLOW-WIRE-6). */
  off: boolean;
}

export interface SaidLane {
  lane: Lane;
  name: string;
  said: Said[];
}

/**
 * The whole strategy as plain sentences, lane by lane in the order it works
 * (REQ-FLOW-STEP-3). Worked out from the document each time, so every edit
 * changes it at once. Lanes with no block are left out.
 */
export function flowSentences(
  doc: FlowDocument | null,
  catalogue: BlockCatalogue | null,
  unused: readonly string[] = [],
  off: readonly string[] = [],
  notes: readonly FlowNote[] = [],
): SaidLane[] {
  const byBlock = notesOf(notes);
  return stepLanes(doc, catalogue)
    .filter((l) => l.rows.length)
    .map((l) => ({
      lane: l.lane,
      name: say(catalogue?.lanes.find((x) => x.id === l.lane)?.name) || l.lane,
      said: l.rows.map((row) => ({
        id: row.block.id,
        name: nameOf(row),
        sentence: sentenceOf(row.block, doc, catalogue),
        notes: byBlock.get(row.block.id) ?? [],
        unused: unused.includes(row.block.id),
        off: off.includes(row.block.id),
      })),
    }));
}

/**
 * In words: the strategy read as sentences, for reading, not editing.
 * Tapping a sentence opens its block (REQ-FLOW-STEP-3). It ends with how
 * it sells and when it decides and trades (REQ-FLOW-STEP-5, REQ-FLOW-TIME-5).
 */
@Component({
  selector: 'app-flow-words',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, BlockValueMark],
  template: `
    <article class="story" [attr.aria-label]="'Your strategy in words' | t">
      @for (l of lanes(); track l.lane) {
        <section class="part" [attr.data-lane]="l.lane" [attr.aria-labelledby]="'words-' + l.lane">
          <h3 class="part-name" [id]="'words-' + l.lane">{{ l.name }}</h3>
          <ul class="sentences">
            @for (s of l.said; track s.id) {
              <li>
                <button
                  type="button"
                  class="said"
                  [attr.data-block]="s.id"
                  [class.selected]="selected() === s.id"
                  [class.unused]="s.unused || s.off"
                  [class.off-path]="!!live?.path() && !live?.path()?.has(s.id)"
                  [class.said-no]="live?.firstNo() === s.id"
                  [attr.aria-current]="selected() === s.id ? 'true' : null"
                  (click)="opened.emit(s.id)"
                >
                  <span class="said-name">{{ s.name }}.</span>
                  <span class="said-sentence">{{ s.sentence }}</span>
                  @for (note of s.notes; track $index) {
                    <span class="said-note">{{ note }}</span>
                  }
                  @if (s.off) {
                    <span class="said-unused">{{ 'Off, so it changes nothing.' | t }}</span>
                  } @else if (s.unused) {
                    <span class="said-unused">{{ 'Not used, so it changes nothing.' | t }}</span>
                  }
                  @if (!s.off && live?.byId()?.get(s.id); as v) {
                    <app-block-value
                      class="said-value"
                      [value]="v"
                      [stale]="live?.stale() ?? false"
                      [showCount]="false"
                    />
                  }
                </button>
              </li>
            }
          </ul>
          @if (l.lane === 'decide') {
            <p class="sells" [class.never]="neverSells()">{{ sells() }}</p>
          }
        </section>
      } @empty {
        <p class="empty">{{ 'Nothing to read yet. Add a block in Steps or on the map.' | t }}</p>
      }
      @if (clock(); as c) {
        <p class="clock">{{ c }}</p>
      }
    </article>
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: block;
      min-width: 0;
    }
    .story {
      display: grid;
      gap: var(--space-5);
      max-width: 52rem;
    }
    .part {
      display: grid;
      gap: var(--space-2);
      padding-top: var(--space-3);
      border-top: 1px solid var(--rule);
      @include bp.from-tablet {
        grid-template-columns: 9rem minmax(0, 1fr);
        column-gap: var(--space-5);
        align-items: baseline;
      }
    }
    .part:first-child {
      border-top: none;
      padding-top: 0;
    }
    .part-name {
      color: var(--muted);
      font-size: var(--text-xs);
      font-weight: var(--weight-semibold);
      letter-spacing: 0.02em;
    }
    .sentences {
      display: grid;
      gap: var(--space-1);
      margin: 0;
      padding: 0;
      list-style: none;
      @include bp.from-tablet {
        grid-column: 2;
      }
    }
    .said {
      display: block;
      width: 100%;
      min-height: 44px;
      margin: 0 calc(-1 * var(--space-2));
      padding: var(--space-2);
      border: none;
      border-radius: var(--radius-sm);
      background: none;
      color: var(--ink);
      font: inherit;
      /* For reading, so it is set larger than the controls around it. */
      font-size: var(--text-lead);
      line-height: var(--leading-body);
      text-align: left;
      cursor: pointer;
      transition: background-color var(--dur-fast) var(--ease-out);
      &:hover {
        background: var(--hover);
      }
      &:focus-visible {
        outline: 2px solid var(--accent);
        outline-offset: 1px;
      }
      /* The open block: a tint and a whole edge, never a bar down one side. */
      &.selected {
        background: var(--accent-soft);
        box-shadow: inset 0 0 0 1px var(--accent-line);
      }
      &.unused,
      &.off-path {
        color: var(--muted);
      }
      /* "Why did it buy this?": the first block that said no, as on the map. */
      &.said-no {
        background: var(--warn-soft);
        box-shadow: inset 0 0 0 1px var(--warn);
      }
    }
    .said-name {
      font-weight: var(--weight-semibold);
      margin-right: 0.35em;
    }
    .said-note {
      display: block;
      color: var(--warn);
      font-size: var(--text-sm);
    }
    .said-unused {
      display: block;
      color: var(--muted);
      font-size: var(--text-xs);
    }
    /* The space belongs to the sentence, so a value that wraps starts at the edge. */
    .said-sentence {
      margin-right: 0.5em;
    }
    /* What the block says on the day, apart from the sentence before it: on
       its own quiet ground, so "No" is never read as part of the prose. */
    .said-value {
      padding: 0 var(--space-1);
      border-radius: var(--radius-xs);
      background: var(--sunk);
      vertical-align: baseline;
    }
    .sells,
    .clock {
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .sells {
      @include bp.from-tablet {
        grid-column: 2;
      }
    }
    /* The clock is a child of the story, not of a part: a grid column here
       would open a second column and pair the parts side by side. It lines
       up with the sentences by its margin instead. */
    .clock {
      @include bp.from-tablet {
        padding-left: calc(9rem + var(--space-5));
      }
    }
    .sells.never {
      color: var(--warn);
    }
    .clock {
      padding-top: var(--space-3);
      border-top: 1px solid var(--rule);
    }
    .empty {
      color: var(--muted);
    }
    @media (prefers-reduced-motion: reduce) {
      .said {
        transition: none;
      }
    }
  `,
})
export class FlowWords {
  private readonly editor = inject(FlowEditor);
  protected readonly live = inject(FlowLive, { optional: true });
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);

  /** The block whose settings are open. */
  readonly selected = input<string | null>(null);
  /** A person tapped a sentence: open its block. */
  readonly opened = output<string>();

  protected readonly lanes = computed(() =>
    flowSentences(
      this.editor.document(),
      this.editor.catalogue(),
      this.editor.check()?.unused ?? [],
      this.editor.check()?.off ?? [],
      this.editor.flow()?.notes,
    ),
  );
  protected readonly sells = computed(() => sellsWords(this.editor.document()));
  protected readonly neverSells = computed(() => neverSells(this.editor.document()));
  protected readonly clock = computed(() => say(this.editor.flow()?.clock));

  constructor() {
    const injector = inject(Injector);
    effect(() => {
      const live = this.live;
      if (!live?.flashes()) return;
      const ids = untracked(() => live.changed());
      afterNextRender(() => flashChanged(this.host.nativeElement, ids), { injector });
    });
  }

  /** Focus the sentence of a block, or the first one. */
  focusBlock(id: string | null): void {
    const all = [...this.host.nativeElement.querySelectorAll<HTMLElement>('.said')];
    (all.find((b) => b.dataset['block'] === id) ?? all[0])?.focus();
  }
}
