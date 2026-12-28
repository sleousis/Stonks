import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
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

import { t } from '../../../../core/i18n/translate';
import { TranslatePipe } from '../../../../core/i18n/translate.pipe';
import { BlockStateMark } from '../block-state';
import { BlockValueMark } from '../block-value';
import { flashChanged } from '../flash';
import { ADD_WORDS, LANE_HINTS, addChoices } from '../flow-add';
import { FlowEditor } from '../flow-editor';
import { FlowLive } from '../flow-live';
import {
  type Lane,
  inputsOf,
  nameOf,
  neverSells,
  roleOf,
  say,
  sellsWords,
  sentenceOf,
  shortName,
  stateName,
  stateOf,
} from '../flow-model';
import { type MapNode, type MapWire, layoutFlow, layoutFlowDown } from './layout';

/** Across: five lanes left to right (a wide screen). Down: one under the other (a phone). */
export type MapDirection = 'across' | 'down';
/** The width the phone map assumes until the page has measured its frame. */
const FALLBACK_WIDTH = 343;

/** The sizes the map can be shown at, smallest first. */
export const ZOOMS = [0.5, 0.65, 0.8, 1] as const;

/**
 * The map: the strategy left to right through five lanes, laid out on its
 * own (REQ-FLOW-MAP-1). Every block is a button that opens its settings, and
 * every lane has one Add button, so a whole strategy is built by tapping,
 * never by dragging (REQ-FLOW-MAP-2). It draws from the same editor and the
 * same catalogue as the step list, and it is our own SVG with no drawing
 * library (decision FLOW13). The Studio loads it only when a flow opens on
 * the map (REQ-FLOW-SPEED-5).
 *
 * On a narrow screen it reads top to bottom instead, as wide as the screen
 * and no wider, with the same blocks and Add buttons (REQ-FLOW-PHONE-1).
 *
 * A screen reader reads it as the lanes in order, each a list of its blocks.
 * The arrow keys move between blocks the way they stand.
 */
@Component({
  selector: 'app-flow-map',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, BlockStateMark, BlockValueMark],
  templateUrl: './flow-map.html',
  styleUrl: './flow-map.scss',
})
export class FlowMap {
  protected readonly editor = inject(FlowEditor);
  /** Block values, when the page has them (REQ-FLOW-LIVE-1). */
  protected readonly live = inject(FlowLive, { optional: true });
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly destroyRef = inject(DestroyRef);

  /** The block whose settings are open. */
  readonly selected = input<string | null>(null);
  readonly readonly = input(false);
  /** The lane whose Add list is open beside the map. */
  readonly adding = input<Lane | null>(null);
  readonly direction = input<MapDirection>('across');
  /** A person opened a block. */
  readonly opened = output<string>();
  /** A person tapped a lane's Add button. */
  readonly add = output<Lane>();

  protected readonly doc = this.editor.document;
  protected readonly catalogue = this.editor.catalogue;
  protected readonly hints = LANE_HINTS;

  /** The inner width of the frame, for the phone map. */
  private readonly frameWidth = signal(0);
  protected readonly down = computed(() => this.direction() === 'down');
  protected readonly map = computed(() =>
    this.down()
      ? layoutFlowDown(
          this.doc(),
          this.catalogue(),
          this.frameWidth() || FALLBACK_WIDTH,
          (lane) => !this.readonly() && !!this.addLabel(lane),
        )
      : layoutFlow(this.doc(), this.catalogue()),
  );
  protected readonly lanes = computed(() => {
    const map = this.map();
    const n = (lane: Lane) => map.nodes.filter((x) => x.lane === lane);
    return map.lanes.map((l, i) => ({
      ...l,
      number: i + 1,
      name: say(this.catalogue()?.lanes.find((x) => x.id === l.lane)?.name) || l.lane,
      nodes: n(l.lane),
      addLabel: this.addLabel(l.lane),
    }));
  });

  /** The block a person points at or has focus on lights its wires. */
  protected readonly pointed = signal<string | null>(null);
  protected readonly lit = computed(() => this.pointed() ?? this.selected());
  /** The blocks on the path to the decision shown, while it is lit. */
  protected readonly path = computed(() => this.live?.path() ?? null);

  protected readonly zoom = signal<number>(1);
  protected readonly zoomWords = computed(() => `${Math.round(this.zoom() * 100)}%`);
  protected readonly canZoomOut = computed(() => this.zoom() > ZOOMS[0]);
  protected readonly canZoomIn = computed(() => this.zoom() < ZOOMS[ZOOMS.length - 1]);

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
    const injector = inject(Injector);
    // Changed figures and their connections flash once as values settle (REQ-FLOW-MAP-7).
    effect(() => {
      const live = this.live;
      if (!live?.flashes()) return;
      const ids = untracked(() => live.changed());
      afterNextRender(() => flashChanged(this.host.nativeElement, ids), { injector });
    });
    afterNextRender(() => {
      const frame = this.host.nativeElement.querySelector<HTMLElement>('.frame');
      if (!frame) return;
      const measure = (): void => this.frameWidth.set(frame.clientWidth);
      measure();
      if (typeof ResizeObserver === 'undefined') return;
      const watch = new ResizeObserver(measure);
      watch.observe(frame);
      this.destroyRef.onDestroy(() => watch.disconnect());
    });
  }

  /** The label of a lane's Add button: one block straight away, or the list. */
  private addLabel(lane: Lane): string | null {
    const choices = addChoices(lane, this.doc(), this.catalogue());
    if (!choices.length) return null;
    return choices.length === 1 ? choices[0].label : t(ADD_WORDS[lane]);
  }

  protected block(node: MapNode) {
    return this.doc()?.blocks?.find((b) => b.id === node.id) ?? null;
  }

  protected kindOf(node: MapNode) {
    const block = this.block(node);
    return this.catalogue()?.blocks.find((k) => k.kind === block?.kind) ?? null;
  }

  protected name(node: MapNode): string {
    const block = this.block(node);
    if (!block) return node.id;
    return nameOf({ block, kind: this.kindOf(node), role: roleOf(this.doc(), node.id) });
  }

  protected sentence(node: MapNode): string {
    const block = this.block(node);
    return block ? sentenceOf(block, this.doc(), this.catalogue()) : '';
  }

  protected state(node: MapNode) {
    return stateOf(this.editor.check(), node.id);
  }

  protected stateWords(node: MapNode): string {
    return stateName(this.catalogue(), this.state(node));
  }

  /** "Reads Names traded daily." for a screen reader, as the step list says it. */
  protected reads(node: MapNode): string {
    const block = this.block(node);
    const named = inputsOf(block ?? { id: '', kind: '' }).map(([, from]) =>
      shortName(this.doc(), this.catalogue(), from),
    );
    const unique = [...new Set(named)];
    return unique.length
      ? t('Reads {what}.', { what: unique.join(', ') })
      : t('Reads nothing yet.');
  }

  protected wireState(wire: MapWire): 'lit' | 'dim' | null {
    const lit = this.lit();
    if (lit) return wire.from === lit || wire.to === lit ? 'lit' : 'dim';
    // "Why did it buy this?" lights the path to the decision (REQ-FLOW-TRACE-2).
    const path = this.path();
    if (!path) return null;
    return path.has(wire.from) && path.has(wire.to) ? 'lit' : 'dim';
  }

  protected zoomBy(step: 1 | -1): void {
    const at = ZOOMS.indexOf(this.zoom() as (typeof ZOOMS)[number]);
    const next = ZOOMS[Math.min(ZOOMS.length - 1, Math.max(0, at + step))];
    this.zoom.set(next);
  }

  /** The arrow keys move between blocks the way they stand on the map. */
  protected onKey(event: KeyboardEvent): void {
    const from = (event.target as HTMLElement | null)?.closest?.<HTMLElement>('.block');
    const id = from?.dataset['block'];
    if (!id) return;
    const nodes = this.map().nodes;
    const here = nodes.find((n) => n.id === id);
    if (!here) return;
    let next: MapNode | undefined;
    switch (event.key) {
      case 'ArrowDown':
        next = nodes.find((n) => n.column === here.column && n.row === here.row + 1);
        break;
      case 'ArrowUp':
        next = nodes.find((n) => n.column === here.column && n.row === here.row - 1);
        break;
      case 'ArrowRight':
      case 'ArrowLeft': {
        const step = event.key === 'ArrowRight' ? 1 : -1;
        const columns = [...new Set(nodes.map((n) => n.column))].sort((a, b) => a - b);
        const target = columns[columns.indexOf(here.column) + step];
        next = nodes
          .filter((n) => n.column === target)
          .sort((a, b) => Math.abs(a.y - here.y) - Math.abs(b.y - here.y))[0];
        break;
      }
      case 'Home':
        next = nodes[0];
        break;
      case 'End':
        next = nodes.at(-1);
        break;
      default:
        return;
    }
    event.preventDefault();
    if (next) this.focusBlock(next.id);
  }

  /** Focus a block and bring it into view. */
  focusBlock(id: string | null): void {
    const blocks = [...this.host.nativeElement.querySelectorAll<HTMLElement>('.block')];
    const el = blocks.find((b) => b.dataset['block'] === id) ?? blocks[0];
    if (!el) return;
    el.focus({ preventScroll: true });
    el.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
  }

  /** Focus the Add button of a lane, after its list closes. */
  focusAdd(lane: Lane): void {
    this.host.nativeElement.querySelector<HTMLElement>(`[data-lane="${lane}"] .add-btn`)?.focus();
  }
}
