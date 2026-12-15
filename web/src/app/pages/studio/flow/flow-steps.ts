import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  Injector,
  afterNextRender,
  computed,
  inject,
  input,
  output,
  signal,
} from '@angular/core';

import type { CatalogueBlock } from '../../../api/models';
import { msg, t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { INTERVALS, intervalWord } from '../rule-spec';
import { AddBlock } from './add-block';
import { BlockStateMark } from './block-state';
import { FlowEditor } from './flow-editor';
import {
  type FlowEdit,
  type Lane,
  type RuleRole,
  type StepRow,
  addEdits,
  givers,
  inputsOf,
  kinds,
  nameOf,
  neverSells,
  say,
  sellsWords,
  sentenceOf,
  shortName,
  source,
  stateName,
  stateOf,
  stepLanes,
} from './flow-model';

/** What each lane is for, under its name (design section 15, "From scratch"). */
const LANE_HINTS: Record<Lane, string> = {
  choose_from: msg('The names it may buy.'),
  measure: msg('The numbers it works out for each name.'),
  decide: msg('When it buys, when it sells and how many it holds.'),
  how_much: msg('How much money goes into each name.'),
  holdings: msg('What it would hold in the end. Your portfolio’s limits still apply.'),
};

const ADD_WORDS: Record<Lane, string> = {
  choose_from: msg('Add a list of names'),
  measure: msg('Add a measure'),
  decide: msg('Add a rule'),
  how_much: msg('Add how much'),
  holdings: msg('Add what it would hold'),
};

/**
 * The step list: the strategy top to bottom in the order it works, one row
 * per block with its name, its sentence and its state (REQ-FLOW-STEP-2), and
 * every change the map allows (REQ-FLOW-STEP-1). A screen reader reads it as
 * an ordered list (REQ-FLOW-A11Y-3).
 */
@Component({
  selector: 'app-flow-steps',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, AddBlock, BlockStateMark],
  templateUrl: './flow-steps.html',
  styleUrl: './flow-steps.scss',
})
export class FlowSteps {
  protected readonly editor = inject(FlowEditor);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly injector = inject(Injector);

  /** The block whose settings are open. */
  readonly selected = input<string | null>(null);
  /** A person opened a block's settings, or added one. */
  readonly opened = output<string>();
  readonly readonly = input(false);

  protected readonly say = say;
  protected readonly hints = LANE_HINTS;
  protected readonly addWords = ADD_WORDS;
  protected readonly doc = this.editor.document;
  protected readonly catalogue = this.editor.catalogue;

  protected readonly lanes = computed(() =>
    stepLanes(this.doc(), this.catalogue()).map((l) => ({
      ...l,
      name: say(this.catalogue()?.lanes.find((x) => x.id === l.lane)?.name) || l.lane,
      offered: (this.catalogue()?.blocks ?? []).filter((b) => b.offered && b.lane === l.lane),
    })),
  );
  protected readonly intervals: readonly string[] = INTERVALS;
  protected readonly intervalWord = intervalWord;
  protected readonly interval = computed(() => this.doc()?.decides?.interval ?? '1d');

  protected setInterval(interval: string): void {
    if (interval === this.interval()) return;
    void this.editor.apply([{ op: 'set_interval', interval }], {
      label: t('how long each candle is'),
    });
  }

  /** The description field shows once there is one, or a person asks for it. */
  protected readonly describing = signal(false);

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

  protected readonly sells = computed(() => sellsWords(this.doc()));
  protected readonly neverSells = computed(() => neverSells(this.doc()));
  protected readonly hold = computed(
    () => this.doc()?.blocks?.find((b) => b.kind === 'decide.hold') ?? null,
  );
  protected readonly notes = computed(() => {
    const out = new Map<string, string[]>();
    for (const n of this.editor.flow()?.notes ?? []) {
      out.set(n.block, [...(out.get(n.block) ?? []), say(n.text)]);
    }
    return out;
  });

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
  protected addOptions(
    lane: Lane,
    offered: CatalogueBlock[],
  ): { label: string; run: () => void }[] {
    if (lane === 'decide') {
      const out: { label: string; run: () => void }[] = [];
      const hold = this.hold();
      const when = offered.find((b) => b.kind === 'decide.when');
      const holdKind = offered.find((b) => b.kind === 'decide.hold');
      if (when && (!hold || !source(hold, 'buy'))) {
        out.push({ label: t('Add a buy rule'), run: () => this.addRule(when, 'buy') });
      }
      if (when && hold && !source(hold, 'sell')) {
        out.push({ label: t('Add a sell rule'), run: () => this.addRule(when, 'sell') });
      }
      if (holdKind && !hold) {
        out.push({ label: t('Add how many it holds'), run: () => this.add(holdKind) });
      }
      return out;
    }
    const present = (this.doc()?.blocks ?? []).some(
      (b) => kinds(this.catalogue()).get(b.kind)?.lane === lane,
    );
    // Holdings and How much have one block each: no list to pick from.
    if ((lane === 'holdings' || lane === 'how_much') && present) return [];
    if (offered.length === 1) {
      return [{ label: t(ADD_WORDS[lane]), run: () => this.add(offered[0]) }];
    }
    return [{ label: t(ADD_WORDS[lane]), run: () => this.openAdd(lane) }];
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
    this.add(kind);
  }

  private add(kind: CatalogueBlock): void {
    const { id, edits } = addEdits(kind, this.doc(), this.catalogue());
    this.send(id, edits, t('add {name}', { name: say(kind.name) }));
  }

  /** A new rule starts with one condition on the first number, so it is never empty. */
  private addRule(kind: CatalogueBlock, role: RuleRole): void {
    const first = givers(this.doc(), this.catalogue(), 'number')[0];
    const set = first ? { all: [[first.id, role === 'sell' ? '>' : '<', 0]] } : undefined;
    const { id, edits } = addEdits(kind, this.doc(), this.catalogue(), { role, set });
    const add = edits[0];
    if (first && add.op === 'add_block') add.block.in = { ...add.block.in, [first.id]: first.id };
    this.send(id, edits, role === 'sell' ? t('add a sell rule') : t('add a buy rule'));
  }

  private send(id: string, edits: FlowEdit[], label: string): void {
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
