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
  signal,
  untracked,
} from '@angular/core';

import type { CatalogueBlock } from '../../../api/models';
import { t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { AddBlock } from './add-block';
import { BlockStateMark } from './block-state';
import { BlockValueMark } from './block-value';
import { flashChanged } from './flash';
import { ADD_WORDS, type AddChoice, LANE_HINTS, addChoices, addingEdits } from './flow-add';
import { FlowEditor } from './flow-editor';
import { FlowLive } from './flow-live';
import {
  type Lane,
  type RuleRole,
  type StepRow,
  inputsOf,
  nameOf,
  neverSells,
  say,
  sellsWords,
  sentenceOf,
  shortName,
  stateName,
  stateOf,
  stepLanes,
} from './flow-model';

/**
 * The step list: the strategy top to bottom in the order it works, one row
 * per block with its name, its sentence and its state (REQ-FLOW-STEP-2), and
 * every change the map allows (REQ-FLOW-STEP-1). A screen reader reads it as
 * an ordered list (REQ-FLOW-A11Y-3).
 */
@Component({
  selector: 'app-flow-steps',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, AddBlock, BlockStateMark, BlockValueMark],
  templateUrl: './flow-steps.html',
  styleUrl: './flow-steps.scss',
})
export class FlowSteps {
  protected readonly editor = inject(FlowEditor);
  /** Block values, when the page has them (REQ-FLOW-LIVE-1). */
  protected readonly live = inject(FlowLive, { optional: true });
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly injector = inject(Injector);

  /** The block whose settings are open. */
  readonly selected = input<string | null>(null);
  /** A person opened a block's settings, or added one. */
  readonly opened = output<string>();
  readonly readonly = input(false);

  protected readonly say = say;
  protected readonly hints = LANE_HINTS;
  protected readonly doc = this.editor.document;
  protected readonly catalogue = this.editor.catalogue;

  protected readonly lanes = computed(() =>
    stepLanes(this.doc(), this.catalogue()).map((l) => ({
      ...l,
      name: say(this.catalogue()?.lanes.find((x) => x.id === l.lane)?.name) || l.lane,
    })),
  );
  protected readonly sells = computed(() => sellsWords(this.doc()));
  protected readonly neverSells = computed(() => neverSells(this.doc()));
  protected readonly notes = computed(() => {
    const out = new Map<string, string[]>();
    for (const n of this.editor.flow()?.notes ?? []) {
      out.set(n.block, [...(out.get(n.block) ?? []), say(n.text)]);
    }
    return out;
  });

  constructor() {
    // Changed figures flash once as values settle (REQ-FLOW-MAP-7).
    effect(() => {
      const live = this.live;
      if (!live?.flashes()) return;
      const ids = untracked(() => live.changed());
      afterNextRender(() => flashChanged(this.host.nativeElement, ids), {
        injector: this.injector,
      });
    });
  }

  protected name(row: StepRow): string {
    return nameOf(row);
  }

  protected sentence(row: StepRow): string {
    return sentenceOf(row.block, this.doc(), this.catalogue());
  }

  protected state(row: StepRow) {
    return stateOf(this.editor.check(), row.block.id);
  }

  protected stateWords(row: StepRow): string {
    return stateName(this.catalogue(), this.state(row));
  }

  /** "Reads: Names traded daily" for a screen reader. */
  protected reads(row: StepRow): string {
    const named = inputsOf(row.block).map(([, from]) =>
      shortName(this.doc(), this.catalogue(), from),
    );
    const unique = [...new Set(named)];
    return unique.length
      ? t('Reads {what}.', { what: unique.join(', ') })
      : t('Reads nothing yet.');
  }

  // ---- adding ----------------------------------------------------------------
  protected readonly adding = signal<Lane | null>(null);
  protected readonly addTitle = computed(() => {
    const lane = this.adding();
    return lane ? t(ADD_WORDS[lane]) : '';
  });

  /** The ways to add in a lane: a list to pick from, or one block straight away. */
  protected addOptions(lane: Lane): AddChoice[] {
    return addChoices(lane, this.doc(), this.catalogue());
  }

  protected runAdd(lane: Lane, choice: AddChoice): void {
    if (choice.kind) this.add(choice.kind, choice.role ?? null);
    else this.openAdd(lane);
  }

  protected openAdd(lane: Lane): void {
    this.adding.set(lane);
    afterNextRender(() => document.getElementById(`add-${lane}-search`)?.focus(), {
      injector: this.injector,
    });
  }

  /** The Add list closes and focus goes back to the lane's Add button. */
  protected closeAdd(): void {
    const lane = this.adding();
    this.adding.set(null);
    afterNextRender(
      () =>
        this.host.nativeElement
          .querySelector<HTMLElement>(`[data-lane="${lane}"] .add-btn`)
          ?.focus(),
      { injector: this.injector },
    );
  }

  protected pick(kind: CatalogueBlock): void {
    this.adding.set(null);
    this.add(kind, null);
  }

  private add(kind: CatalogueBlock, role: RuleRole): void {
    const { id, edits, label } = addingEdits(kind, this.doc(), this.catalogue(), role);
    void this.editor.apply(edits, { label }).then((ok) => {
      if (ok) this.opened.emit(id);
    });
  }

  /** Focus a block's row, after its settings close or a block above it goes. */
  focusRow(id: string | null): void {
    const rows = [...this.host.nativeElement.querySelectorAll<HTMLElement>('.step-main')];
    const row = rows.find((r) => r.dataset['block'] === id) ?? rows[0];
    row?.focus();
  }
}
