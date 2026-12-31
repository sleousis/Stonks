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
  viewChild,
} from '@angular/core';

import { msg, t } from '../../../../core/i18n/translate';
import { TranslatePipe } from '../../../../core/i18n/translate.pipe';
import { BlockStateMark } from '../block-state';
import { BlockValueMark } from '../block-value';
import { flashChanged } from '../flash';
import { ADD_WORDS, LANE_HINTS, addChoices } from '../flow-add';
import { FlowEditor } from '../flow-editor';
import { FlowLive } from '../flow-live';
import {
  type BlockState,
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
import { DRAG_FROM, FlowDrag, swallowClick } from '../flow-drag';
import type { Place } from '../connect';
import { MapCamera } from './camera';
import { MapConnect, PLACES_TOP, type Target, targetAt } from './connecting';
import { type MapNode, type MapWire, curve, layoutFlow, layoutFlowDown } from './layout';
import { type Found, MapTools } from './map-tools';

/** Across: five lanes left to right (a wide screen). Down: one under the other (a phone). */
export type MapDirection = 'across' | 'down';
/** The width the phone map assumes until the page has measured its frame. */
const FALLBACK_WIDTH = 343;

/** Near an edge of the frame a drag scrolls the map, faster the closer it is. */
const EDGE = 48;
const EDGE_STEP = 14;
/** One notch of a wheel, or a pinch on a trackpad, changes the size by this. */
const WHEEL_STEP = 1 / 400;

/** What a suggested change does to a block. */
export type BlockChange = 'added' | 'changed' | 'removed';
const CHANGE_WORDS: Record<BlockChange, string> = {
  added: msg('Added'),
  changed: msg('Changed'),
  removed: msg('Removed'),
};

/** What the map writes on one block, worked out once per change and not per draw. */
interface Card {
  name: string;
  sentence: string;
  state: BlockState;
  stateWords: string;
  reads: string;
  gives: boolean;
}

/** A press on the map that became, or may become, a drag. */
type Gesture =
  | { kind: 'line'; id: number }
  | { kind: 'block'; id: number }
  | { kind: 'pan'; id: number; x: number; y: number };

/**
 * The map: the strategy left to right through five lanes, laid out on its
 * own (REQ-FLOW-MAP-1). Every block is a button that opens its settings, and
 * every lane has one Add button, so a whole strategy is built by tapping,
 * never by dragging (REQ-FLOW-MAP-2). It draws from the same editor and the
 * same catalogue as the step list, and it is our own SVG with no drawing
 * library: Foblex Flow was fast enough in the trial, but it cannot keep the
 * lanes as an ordered list (decision FLOW13, visual-studio.md section 12). The Studio loads it only when a flow opens on the map
 * (REQ-FLOW-SPEED-5).
 *
 * Connecting is the faster way beside Add (REQ-FLOW-MAP-3). Pull a line from
 * the dot at a block's right edge, pull a connection off at its left edge, or
 * bring a block over from the Add list. What does not fit steps back while
 * that lasts. The dot is a button too: a press or the C key lights the same
 * places for the arrow keys and for single taps (REQ-FLOW-A11Y-2). Every
 * change leaves here as typed edits of the one editor, so the pointer, the
 * keyboard and the forms cannot drift apart.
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
  imports: [TranslatePipe, BlockStateMark, BlockValueMark, MapTools],
  providers: [MapCamera, MapConnect],
  templateUrl: './flow-map.html',
  styleUrl: './flow-map.scss',
})
export class FlowMap {
  protected readonly editor = inject(FlowEditor);
  /** Block values, when the page has them (REQ-FLOW-LIVE-1). */
  protected readonly live = inject(FlowLive, { optional: true });
  protected readonly camera = inject(MapCamera);
  protected readonly connect = inject(MapConnect);
  private readonly carry = inject(FlowDrag, { optional: true });
  private readonly injector = inject(Injector);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly destroyRef = inject(DestroyRef);

  /** The block whose settings are open. */
  readonly selected = input<string | null>(null);
  readonly readonly = input(false);
  /** The lane whose Add list is open beside the map. */
  readonly adding = input<Lane | null>(null);
  readonly direction = input<MapDirection>('across');
  /** What a suggestion does to each block, drawn on it. The rest steps back (REQ-FLOW-AI-1). */
  readonly marks = input<ReadonlyMap<string, BlockChange> | null>(null);
  /** A person opened a block. */
  readonly opened = output<string>();
  /** A person tapped a lane's Add button. */
  readonly add = output<Lane>();
  /** The list of all blocks is open beside the map. */
  readonly browsing = input(false);
  /** A person asked for the list of all blocks. */
  readonly browse = output<void>();

  protected readonly doc = this.editor.document;
  protected readonly catalogue = this.editor.catalogue;
  protected readonly hints = LANE_HINTS;
  protected readonly changeWords = CHANGE_WORDS;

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

  /** What is being connected, and where it fits. */
  protected readonly job = this.connect.job;
  protected readonly places = this.connect.places;
  /** The wide map of a person who may change it takes connections. */
  protected readonly wiring = computed(() => !this.readonly() && !this.down());
  protected readonly cards = computed<ReadonlyMap<string, Card>>(
    () => new Map(this.map().nodes.map((n) => [n.id, this.card(n)])),
  );
  /** Every block by name and lane, for Find. */
  protected readonly found = computed<Found[]>(() =>
    this.lanes().flatMap((l) =>
      l.nodes.map((n) => ({
        id: n.id,
        name: this.cards().get(n.id)?.name ?? n.id,
        sentence: this.cards().get(n.id)?.sentence ?? '',
        lane: l.name,
      })),
    ),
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

  private readonly tools = viewChild(MapTools);
  private gesture: Gesture | null = null;
  /** The last place of the pointer, and what it is over. */
  private at = { x: 0, y: 0 };
  private over: Target = { on: 'ground' };
  private drawing = 0;
  private pinch: { gap: number; zoom: number } | null = null;

  constructor() {
    const injector = this.injector;
    // Changed figures and their connections flash once as values settle (REQ-FLOW-MAP-7).
    effect(() => {
      const live = this.live;
      if (!live?.flashes()) return;
      const ids = untracked(() => live.changed());
      afterNextRender(() => flashChanged(this.host.nativeElement, ids), { injector });
    });
    effect(() => {
      const { width, height } = this.map();
      untracked(() => {
        this.camera.resize(width, height);
        afterNextRender(() => this.camera.look(), { injector });
      });
    });
    // The Add list may hand over a block while the map takes connections.
    effect(() => this.carry?.ready.set(this.wiring()));
    effect(() => {
      const block = this.carry?.carried();
      if (!block) return;
      untracked(() => {
        this.carry?.carried.set(null);
        if (!this.wiring()) return;
        this.connect.carry(block.kind, block.role);
        this.begin({ kind: 'block', id: block.pointerId }, block.x, block.y);
      });
    });
    afterNextRender(() => {
      const root = this.host.nativeElement;
      const frame = root.querySelector<HTMLElement>('.frame');
      const box = root.querySelector<HTMLElement>('.box');
      const stage = root.querySelector<HTMLElement>('.stage');
      if (!frame || !box || !stage) return;
      this.camera.attach(frame, box, stage);
      const measure = (): void => {
        this.frameWidth.set(frame.clientWidth);
        this.camera.look();
      };
      measure();
      // These stop the page from zooming or scrolling, so they cannot be passive.
      const wheel = (e: WheelEvent): void => this.onWheel(e);
      const touch = (e: TouchEvent): void => this.onTouch(e);
      const scroll = (): void => this.camera.look();
      frame.addEventListener('wheel', wheel, { passive: false });
      frame.addEventListener('touchmove', touch, { passive: false });
      frame.addEventListener('touchend', touch);
      frame.addEventListener('touchcancel', touch);
      frame.addEventListener('scroll', scroll, { passive: true });
      if (typeof ResizeObserver === 'undefined') return;
      const watch = new ResizeObserver(measure);
      watch.observe(frame);
      this.destroyRef.onDestroy(() => watch.disconnect());
    });
    this.destroyRef.onDestroy(() => {
      this.finish();
      this.carry?.ready.set(false);
      this.camera.release();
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

  private card(node: MapNode): Card {
    const doc = this.doc();
    const block = this.block(node);
    const kind = this.kindOf(node);
    const state = stateOf(this.editor.check(), node.id);
    // "Reads Names traded daily." for a screen reader, as the step list says it.
    const named = inputsOf(block ?? { id: '', kind: '' }).map(([, from]) =>
      shortName(doc, this.catalogue(), from),
    );
    const unique = [...new Set(named)];
    return {
      name: block ? nameOf({ block, kind, role: roleOf(doc, node.id) }) : node.id,
      sentence: block ? sentenceOf(block, doc, this.catalogue()) : '',
      state,
      stateWords: stateName(this.catalogue(), state),
      reads: unique.length
        ? t('Reads {what}.', { what: unique.join(', ') })
        : t('Reads nothing yet.'),
      gives: !!kind?.outputs.length,
    };
  }

  protected wireState(wire: MapWire): 'lit' | 'dim' | 'pulled' | null {
    const job = this.job();
    if (job) {
      return job.pulled?.to === wire.to && job.pulled.input === wire.input ? 'pulled' : 'dim';
    }
    const lit = this.lit();
    if (lit) return wire.from === lit || wire.to === lit ? 'lit' : 'dim';
    // "Why did it buy this?" lights the path to the decision (REQ-FLOW-TRACE-2).
    const path = this.path();
    if (!path) return null;
    return path.has(wire.from) && path.has(wire.to) ? 'lit' : 'dim';
  }

  /** The arrow keys move between blocks the way they stand on the map. */
  protected onKey(event: KeyboardEvent): void {
    if (this.job()) {
      this.onPlaceKey(event);
      return;
    }
    if (event.key === '/' && !this.down()) {
      event.preventDefault();
      this.tools()?.focusFind();
      return;
    }
    const from = (event.target as HTMLElement | null)?.closest?.<HTMLElement>('.block');
    const id = from?.dataset['block'];
    if (!id) return;
    // The key's place and not its letter, so it is the same key in Greek.
    if (event.code === 'KeyC' && !event.ctrlKey && !event.metaKey && !event.altKey) {
      if (!this.wiring() || !this.cards().get(id)?.gives) return;
      event.preventDefault();
      this.pick(id, true);
      return;
    }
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

  /** Find or the overview: go to a block, large enough to read, and focus it. */
  protected goTo(id: string): void {
    const node = this.map().nodes.find((n) => n.id === id);
    if (!node) return;
    this.camera.goTo(node);
    // The frame is in the right place by now. The page may still have to bring it into view.
    this.focusBlock(id);
  }

  // ---- connecting one place at a time (REQ-FLOW-A11Y-2) ------------------------------

  /** The dot of a block was pressed, or C on the block. */
  protected pick(id: string, keys: boolean): void {
    if (this.job()?.from === id) {
      this.stopPicking();
      return;
    }
    this.connect.start(id, 'pick');
    afterNextRender(
      () => {
        const first = this.placeButtons()[0];
        first?.focus({ preventScroll: true });
        if (keys) first?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
      },
      { injector: this.injector },
    );
  }

  /** A place was picked by a press, a tap or Enter. */
  protected async take(place: Place): Promise<void> {
    // The place goes away with the job: focus goes to its block, a fixed place (REQ-FLOW-A11Y-4).
    this.focusBlock(place.to);
    const { open } = await this.connect.take(place);
    if (open) this.opened.emit(open);
  }

  /** A press on the ground beside the places ends picking. */
  protected onGround(event: Event): void {
    if (this.job()?.by !== 'pick') return;
    if (!(event.target as HTMLElement).closest('button')) this.stopPicking();
  }

  protected stopPicking(): void {
    const from = this.job()?.from ?? null;
    this.connect.cancel();
    if (from) this.focusBlock(from);
  }

  private placeButtons(): HTMLElement[] {
    const all = [...this.host.nativeElement.querySelectorAll<HTMLElement>('.place')];
    const order = this.job()?.places.map((p) => p.key) ?? [];
    return all.sort(
      (a, b) => order.indexOf(a.dataset['place'] ?? '') - order.indexOf(b.dataset['place'] ?? ''),
    );
  }

  private onPlaceKey(event: KeyboardEvent): void {
    if (this.gesture) return;
    if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      this.stopPicking();
      return;
    }
    const forward = ['ArrowDown', 'ArrowRight'].includes(event.key);
    const back = ['ArrowUp', 'ArrowLeft'].includes(event.key);
    const ends = ['Home', 'End'].includes(event.key);
    if (!forward && !back && !ends) return;
    const all = this.placeButtons();
    if (!all.length) return;
    event.preventDefault();
    const at = all.indexOf(document.activeElement as HTMLElement);
    const next = ends
      ? all[event.key === 'Home' ? 0 : all.length - 1]
      : all[(Math.max(at, forward ? -1 : 0) + (forward ? 1 : -1) + all.length) % all.length];
    next.focus({ preventScroll: true });
    next.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
  }

  /** "2 of 3.", so a person knows how many places there are to walk. */
  protected placeCount(place: Place): string {
    const all = this.job()?.places ?? [];
    return t('{n} of {total}.', { n: all.indexOf(place) + 1, total: all.length });
  }

  protected placeNote(place: Place): string {
    if (place.what === 'off') return t('Connected. Take it off.');
    if (place.what === 'back') return t('Put it back.');
    if (place.now) return t('Takes the place of “{name}”.', { name: place.now });
    return '';
  }

  // ---- dragging (REQ-FLOW-MAP-3) ---------------------------------------------------------

  protected onDown(event: PointerEvent): void {
    if (event.button !== 0 || !event.isPrimary || this.gesture) return;
    const target = event.target as HTMLElement;
    const dot = target.closest<HTMLElement>('.dot')?.dataset['from'];
    const wire = this.map().wires[Number(target.closest<HTMLElement>('.grip')?.dataset['wire'])];
    const press = { x: event.clientX, y: event.clientY };
    if ((dot || wire) && this.wiring()) {
      const start = (): void => {
        if (wire) this.connect.start(wire.from, 'line', { to: wire.to, input: wire.input });
        else if (dot) this.connect.start(dot, 'line');
      };
      this.whenMoved(event, press, start, { kind: 'line', id: event.pointerId });
      return;
    }
    // The ground pans with a mouse. A finger scrolls the frame by itself.
    if (event.pointerType !== 'mouse' || target.closest('button, a, input')) return;
    this.whenMoved(event, press, () => undefined, { kind: 'pan', id: event.pointerId, ...press });
  }

  /** A press that moves is a drag. One that does not stays a tap. */
  private whenMoved(
    event: PointerEvent,
    press: { x: number; y: number },
    start: () => void,
    gesture: Gesture,
  ): void {
    const move = (e: PointerEvent): void => {
      if (e.pointerId !== event.pointerId) return;
      if (Math.hypot(e.clientX - press.x, e.clientY - press.y) < DRAG_FROM) return;
      end();
      start();
      this.begin(gesture, e.clientX, e.clientY);
    };
    const end = (): void => {
      globalThis.removeEventListener('pointermove', move);
      globalThis.removeEventListener('pointerup', end);
      globalThis.removeEventListener('pointercancel', end);
    };
    globalThis.addEventListener('pointermove', move);
    globalThis.addEventListener('pointerup', end);
    globalThis.addEventListener('pointercancel', end);
  }

  private begin(gesture: Gesture, x: number, y: number): void {
    this.finish();
    this.gesture = gesture;
    this.at = { x, y };
    globalThis.addEventListener('pointermove', this.moved);
    globalThis.addEventListener('pointerup', this.released);
    globalThis.addEventListener('pointercancel', this.stopped);
    globalThis.addEventListener('blur', this.stopped);
    globalThis.addEventListener('keydown', this.escaped, { capture: true });
    this.host.nativeElement.classList.add(gesture.kind === 'pan' ? 'panning' : 'dragging');
    // The places and the tag are drawn first, then the line finds them.
    afterNextRender(
      () => {
        this.over = { on: 'ground' };
        this.draw();
      },
      { injector: this.injector },
    );
  }

  /** Ends the gesture. What it was doing is decided by who calls this. */
  private finish(): void {
    if (!this.gesture) return;
    this.gesture = null;
    cancelAnimationFrame(this.drawing);
    this.drawing = 0;
    globalThis.removeEventListener('pointermove', this.moved);
    globalThis.removeEventListener('pointerup', this.released);
    globalThis.removeEventListener('pointercancel', this.stopped);
    globalThis.removeEventListener('blur', this.stopped);
    globalThis.removeEventListener('keydown', this.escaped, { capture: true });
    this.host.nativeElement.classList.remove('panning', 'dragging');
    this.mark({ on: 'ground' });
    this.host.nativeElement.querySelector('.pull')?.setAttribute('d', '');
  }

  private readonly moved = (event: PointerEvent): void => {
    const g = this.gesture;
    if (!g || event.pointerId !== g.id) return;
    const last = this.at;
    this.at = { x: event.clientX, y: event.clientY };
    if (g.kind === 'pan') {
      this.camera.scrollBy(last.x - event.clientX, last.y - event.clientY);
      return;
    }
    if (!this.drawing) this.drawing = requestAnimationFrame(() => this.draw());
  };

  private readonly released = (event: PointerEvent): void => {
    const g = this.gesture;
    if (!g || event.pointerId !== g.id) return;
    this.at = { x: event.clientX, y: event.clientY };
    const target = g.kind === 'pan' ? null : this.aim();
    this.finish();
    swallowClick();
    if (target) this.letGo(target);
  };

  private readonly stopped = (event: Event): void => {
    if (event instanceof PointerEvent && event.pointerId !== this.gesture?.id) return;
    this.finish();
    this.connect.cancel();
  };

  private readonly escaped = (event: KeyboardEvent): void => {
    if (event.key !== 'Escape') return;
    event.preventDefault();
    event.stopPropagation();
    this.stopped(event);
  };

  /** The line, or the block from the list, was let go. */
  private letGo(target: Target): void {
    const job = this.job();
    if (!job) return;
    if (target.on === 'place') {
      void this.take(target.place);
    } else if (job.by === 'block') {
      if (target.on === 'lane' && target.lane === job.kind?.lane) {
        void this.connect.addInLane().then((id) => id && this.opened.emit(id));
      } else this.connect.cancel();
    } else if (target.on === 'block') {
      // Back on its own block the connection stays. Anywhere else the server says why not.
      if (job.pulled) this.connect.cancel();
      else void this.connect.refuse(target.node.id);
    } else if (job.pulled && this.inFrame()) void this.connect.takeOff();
    else this.connect.cancel();
  }

  private inFrame(): boolean {
    const box = this.host.nativeElement.querySelector('.frame')?.getBoundingClientRect();
    if (!box) return false;
    // A frame with no size has not been laid out: there is nothing to be outside of.
    if (!box.width) return true;
    const { x, y } = this.at;
    return x >= box.left && x <= box.right && y >= box.top && y <= box.bottom;
  }

  private aim(): Target {
    if (!this.inFrame()) return { on: 'ground' };
    const p = this.camera.toMap(this.at.x, this.at.y);
    return targetAt(this.map(), this.places(), p.x, p.y);
  }

  /**
   * One frame of a drag: the line, the tag and the place under them. It
   * writes to the page itself and changes no signal, so nothing else on the
   * map is drawn again (REQ-FLOW-MAP-7, REQ-FLOW-SPEED-4).
   */
  private draw(): void {
    this.drawing = 0;
    const g = this.gesture;
    const job = this.job();
    if (!g || g.kind === 'pan' || !job) return;
    const target = this.aim();
    this.mark(target);
    if (job.from) {
      const from = this.map().nodes.find((n) => n.id === job.from);
      if (from) {
        const p =
          target.on === 'place'
            ? {
                x: target.node.x,
                y:
                  target.node.y +
                  PLACES_TOP +
                  ((target.node.h - PLACES_TOP) * (target.slot + 0.5)) / target.of,
              }
            : this.camera.toMap(this.at.x, this.at.y);
        this.host.nativeElement
          .querySelector('.pull')
          ?.setAttribute('d', curve(from.x + from.w, from.y + from.h / 2, p.x, p.y));
      }
    }
    const tag = this.host.nativeElement.querySelector<HTMLElement>('.tag');
    if (tag) tag.style.transform = `translate(${this.at.x + 14}px, ${this.at.y + 12}px)`;
    if (this.scrollAtEdge()) this.drawing = requestAnimationFrame(() => this.draw());
  }

  /** Near an edge the map moves along, so a line reaches any block. */
  private scrollAtEdge(): boolean {
    const frame = this.host.nativeElement.querySelector<HTMLElement>('.frame');
    if (!frame || !this.inFrame()) return false;
    const box = frame.getBoundingClientRect();
    if (!box.width) return false;
    const pull = (low: number, high: number, at: number): number =>
      at < low + EDGE
        ? -((low + EDGE - at) / EDGE)
        : at > high - EDGE
          ? (at - high + EDGE) / EDGE
          : 0;
    const { scrollLeft, scrollTop } = frame;
    this.camera.scrollBy(
      pull(box.left, box.right, this.at.x) * EDGE_STEP,
      pull(box.top, box.bottom, this.at.y) * EDGE_STEP,
    );
    return frame.scrollLeft !== scrollLeft || frame.scrollTop !== scrollTop;
  }

  /** Marks the place or the lane under the pointer. */
  private mark(target: Target): void {
    const same =
      this.over.on === target.on &&
      (target.on !== 'place' ||
        (this.over.on === 'place' && this.over.place.key === target.place.key)) &&
      (target.on !== 'lane' || (this.over.on === 'lane' && this.over.lane === target.lane));
    if (same) return;
    this.over = target;
    const root = this.host.nativeElement;
    root.querySelectorAll('.over').forEach((x) => x.classList.remove('over'));
    if (target.on === 'place') {
      [...root.querySelectorAll<HTMLElement>('.place')]
        .find((p) => p.dataset['place'] === target.place.key)
        ?.classList.add('over');
    } else if (target.on === 'lane' && target.lane === this.connect.homeLane()) {
      root.querySelector(`.lane[data-lane="${target.lane}"]`)?.classList.add('over');
    }
  }

  // ---- zooming (REQ-FLOW-MAP-5) ----------------------------------------------------------

  /** Ctrl or Cmd with the wheel, or a pinch on a trackpad. A plain wheel scrolls. */
  private onWheel(event: WheelEvent): void {
    if (this.down()) return;
    if (!(event.ctrlKey || event.metaKey)) {
      this.camera.rest();
      return;
    }
    event.preventDefault();
    const by = event.deltaMode === 1 ? event.deltaY * 16 : event.deltaY;
    const next = this.camera.wanted() * Math.exp(-by * WHEEL_STEP);
    this.camera.glideTo(next, { x: event.clientX, y: event.clientY });
  }

  /** Two fingers change the size. One finger scrolls the frame by itself. */
  private onTouch(event: TouchEvent): void {
    const [a, b] = [event.touches[0], event.touches[1]];
    if (this.down() || !a || !b) {
      this.pinch = null;
      return;
    }
    if (event.cancelable) event.preventDefault();
    const gap = Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY);
    if (!this.pinch) this.pinch = { gap: gap || 1, zoom: this.camera.zoom() };
    this.camera.glideTo((this.pinch.zoom * gap) / this.pinch.gap, {
      x: (a.clientX + b.clientX) / 2,
      y: (a.clientY + b.clientY) / 2,
    });
  }

  /** Focus the Add button of a lane, after its list closes. */
  focusAdd(lane: Lane): void {
    this.host.nativeElement.querySelector<HTMLElement>(`[data-lane="${lane}"] .add-btn`)?.focus();
  }
}
