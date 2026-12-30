import { NgTemplateOutlet } from '@angular/common';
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
  signal,
  untracked,
  viewChild,
} from '@angular/core';

import type { CatalogueBlock, FlowValues } from '../../../api/models';
import { SessionService } from '../../../core/auth/session.service';
import { enumCodec, readStored, writeStored } from '../../../core/storage/stored';
import { msg, t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { ErrorState, LoadingState } from '../../../shared/ui/states';
import { type SegmentOption, Segmented } from '../../../shared/ui/segmented';
import { Sheet } from '../../../shared/ui/sheet';
import { KeyboardViewport } from '../../assistant/shell/keyboard-viewport';
import { AddBlock } from './add-block';
import { BlockForm } from './block-form';
import { ADD_WORDS, type AddChoice, addChoices, addingEdits, offeredIn } from './flow-add';
import { reducedMotion } from './flash';
import { FlowEditor } from './flow-editor';
import { FlowHead } from './flow-head';
import { CarryBlock, FlowDrag } from './flow-drag';
import { FlowDay } from './flow-day';
import { FlowLive } from './flow-live';
import { FlowWhy } from './flow-why';
import { type FlowEdit, LANES, type Lane, kinds, say, shortName } from './flow-model';
import { FlowSteps } from './flow-steps';
import { FlowWords } from './flow-words';
import { FlowMap } from './map/flow-map';
import { ValuesStrip } from './values-strip';

/** From this width the settings sit beside the list (the desktop breakpoint). */
export const WIDE_QUERY = '(min-width: 1100px)';

export type FlowView = 'map' | 'steps' | 'words';
/** The view a person picked last on a wide screen, kept in this browser. */
export const VIEW_KEY = 'stonks.studio.view';
const VIEWS: readonly FlowView[] = ['map', 'steps', 'words'];
/** A narrow screen keeps Steps or In words. Its map is for reading, one tap away. */
const NARROW_VIEWS: readonly FlowView[] = ['steps', 'words'];
const VIEW_OPTIONS: readonly SegmentOption<FlowView>[] = [
  { value: 'map', label: msg('Map') },
  { value: 'steps', label: msg('Steps') },
  { value: 'words', label: msg('In words') },
];

/**
 * Where the view a person picked is kept: per device size and per person,
 * so a phone and a desktop, or two people on one computer, each keep their
 * own (REQ-FLOW-STEP-4).
 */
export function viewKey(wide: boolean, person: string | null = null): string {
  return `${VIEW_KEY}${wide ? '' : '.narrow'}${person ? `:${person}` : ''}`;
}

/** True when the shortcut belongs to the field being typed in, not to the editor. */
function typing(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null;
  if (!el?.tagName) return false;
  return (
    el.isContentEditable ||
    el.tagName === 'TEXTAREA' ||
    (el.tagName === 'INPUT' &&
      !['checkbox', 'radio', 'button'].includes((el as HTMLInputElement).type))
  );
}

/**
 * Building a strategy: the map on a wide screen (REQ-FLOW-MAP-1), or the
 * step list, over one editor. A narrow screen opens the steps, with the map
 * one tap away, drawn top to bottom. The settings of the block picked sit
 * beside the map or the list on a wide screen and in a sheet on a narrow one
 * (REQ-FLOW-MAP-4, REQ-FLOW-PHONE-1). A lane's Add list on the map opens in
 * the same place. Undo and redo work from the keyboard anywhere on it
 * (REQ-FLOW-A11Y-1).
 *
 * The map's code is its own part of the build, fetched only when a flow
 * opens on the map (REQ-FLOW-SPEED-5). If it cannot load, the step list
 * opens in its place.
 */
@Component({
  selector: 'app-flow-build',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    NgTemplateOutlet,
    TranslatePipe,
    FlowSteps,
    FlowWords,
    FlowHead,
    FlowMap,
    BlockForm,
    AddBlock,
    Sheet,
    Segmented,
    ValuesStrip,
    FlowDay,
    ErrorState,
    LoadingState,
    CarryBlock,
  ],
  // Block values live as long as the build view (REQ-FLOW-LIVE-1). The keyboard's
  // height reaches the settings sheet as --kb-inset (REQ-FLOW-PHONE-4).
  providers: [FlowLive, FlowDrag, KeyboardViewport],
  templateUrl: './flow-build.html',
  styleUrl: './flow-build.scss',
  host: {
    '(keydown)': 'onKey($event)',
    '(focusin)': 'focusIn()',
    '(focusout)': 'focusOut($event)',
  },
})
export class FlowBuild {
  protected readonly editor = inject(FlowEditor);
  protected readonly live = inject(FlowLive);
  private readonly why = inject(FlowWhy, { optional: true });
  private readonly injector = inject(Injector);
  private readonly person = inject(SessionService, { optional: true })?.me()?.user_id ?? null;

  readonly readonly = input(false);

  private readonly steps = viewChild(FlowSteps);
  private readonly words = viewChild(FlowWords);
  private readonly form = viewChild(BlockForm);
  private readonly day = viewChild(FlowDay);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  /** The map, once its code has loaded. */
  private readonly mapView = viewChild<{
    focusBlock(id: string | null): void;
    focusAdd(lane: Lane): void;
  }>('map');

  protected readonly say = say;
  protected readonly wide = signal(true);
  protected readonly viewOptions = VIEW_OPTIONS;
  /** The view picked on a wide screen, kept for the next visit. */
  protected readonly chosen = signal<FlowView>(
    readStored(viewKey(true, this.person), enumCodec(VIEWS), 'map'),
  );
  /**
   * A narrow screen opens the steps, or In words when that was picked last,
   * with the map one tap away (REQ-FLOW-PHONE-1, REQ-FLOW-STEP-4).
   */
  private readonly narrowView = signal<FlowView>(
    readStored(viewKey(false, this.person), enumCodec(NARROW_VIEWS), 'steps'),
  );
  readonly view = computed<FlowView>(() => (this.wide() ? this.chosen() : this.narrowView()));
  /** A trade is being explained: the day view takes focus once its answer is in. */
  private explaining = false;
  private askedOver: FlowValues | null = null;
  /** The lane of the block whose settings are open, for focus after a delete. */
  private openLane: Lane | null = null;

  protected readonly selected = this.editor.selected;
  /** The block whose settings are open, while it still exists. */
  protected readonly open = computed(() => {
    const id = this.selected();
    return id && this.editor.document()?.blocks?.some((b) => b.id === id) ? id : null;
  });
  /** Beside the steps the panel always stands; beside the map only while it has a block or a list. */
  protected readonly panel = computed(
    () => this.view() === 'steps' || !!this.open() || !!this.adding() || this.browsing(),
  );
  protected readonly leftOut = computed(() => this.editor.flow()?.left_out ?? []);
  /** Blocks that do not reach Holdings, with the names a person reads. */
  protected readonly unused = computed(() => {
    const doc = this.editor.document();
    const catalogue = this.editor.catalogue();
    return (this.editor.check()?.unused ?? []).map((id) => ({
      id,
      name: shortName(doc, catalogue, id),
    }));
  });
  /** A few of them, so a long list never pushes the map off the screen. */
  protected readonly allUnused = signal(false);
  protected readonly unusedShown = computed(() =>
    this.allUnused() || this.unused().length <= 5 ? this.unused() : this.unused().slice(0, 4),
  );

  /** The lane whose Add list is open beside the map. */
  protected readonly adding = signal<Lane | null>(null);
  protected readonly addTitle = computed(() => {
    const lane = this.adding();
    return lane ? t(ADD_WORDS[lane]) : '';
  });
  /** The ways to add in that lane, when it offers more than one. */
  protected readonly addingChoices = computed(() => {
    const lane = this.adding();
    return lane ? addChoices(lane, this.editor.document(), this.editor.catalogue()) : [];
  });

  /** The list of every block that can be added now is open beside the map. */
  protected readonly browsing = signal(false);
  /** Every way to add, over all lanes: by kind, with what a new rule feeds. */
  protected readonly addable = computed(() => {
    const doc = this.editor.document();
    const catalogue = this.editor.catalogue();
    const out = new Map<string, AddChoice['role']>();
    if (!this.browsing()) return out;
    for (const lane of LANES) {
      for (const c of addChoices(lane, doc, catalogue)) {
        const kinds = c.kind ? [c.kind] : offeredIn(catalogue, lane);
        for (const k of kinds) if (!out.has(k.kind)) out.set(k.kind, c.role ?? null);
      }
    }
    return out;
  });
  protected readonly addableKinds = computed(() => new Set(this.addable().keys()));

  constructor() {
    inject(KeyboardViewport).attach(this.host.nativeElement);
    // "Why did it buy this?" on a trade of a test, asked on the Test tab.
    effect(() => {
      const trade = this.why?.asked();
      if (!trade) return;
      untracked(() => {
        this.askedOver = this.live.answer();
        this.explaining = true;
        this.live.explain(trade);
        this.why?.asked.set(null);
      });
    });
    // Its answer is in: go to the reason, with the path lit on the strategy above.
    effect(() => {
      const answer = this.live.answer();
      if (this.live.state() === 'failed') this.explaining = false;
      if (!this.explaining || answer === this.askedOver) return;
      // Once only: an answer with no reason must not move focus at a later edit.
      this.explaining = false;
      if (answer?.trace) afterNextRender(() => this.seeWhy(), { injector: this.injector });
    });
    const media = globalThis.matchMedia?.(WIDE_QUERY);
    if (media) {
      this.wide.set(media.matches);
      const change = (e: MediaQueryListEvent): void => this.wide.set(e.matches);
      media.addEventListener('change', change);
      inject(DestroyRef).onDestroy(() => media.removeEventListener('change', change));
    }
    // The open block went away (deleted, or an undo took it): its settings
    // close and focus goes to its lane's Add (REQ-FLOW-A11Y-4).
    effect(() => {
      const id = this.selected();
      const doc = this.editor.document();
      if (id && doc && !doc.blocks?.some((b) => b.id === id)) untracked(() => this.removed());
    });
    // A refused change: focus goes to the sentence that says why (REQ-FLOW-A11Y-4).
    effect(() => {
      if (!this.editor.refusal()) return;
      afterNextRender(
        () => (document.querySelector('app-flow-build .refusal') as HTMLElement | null)?.focus(),
        { injector: this.injector },
      );
    });
    // After any change, focus that lost its control (an undo took a block
    // away) goes to the open block's settings, or to the first block.
    effect(() => {
      this.editor.flow();
      untracked(() => afterNextRender(() => this.keepFocus(), { injector: this.injector }));
    });
  }

  /** Focus was in the editor and its control is gone: give it a fixed place. */
  private keepFocus(): void {
    const active = document.activeElement;
    if (active && active !== document.body && active.isConnected) return;
    if (!this.focusWasHere) return;
    const form = this.form();
    if (form && this.open()) form.focus();
    else this.focusBlock(null);
  }

  /** Focus was last inside the editor. */
  private focusWasHere = false;

  protected focusIn(): void {
    this.focusWasHere = true;
  }

  protected focusOut(event: FocusEvent): void {
    const next = event.relatedTarget as Node | null;
    if (next && !(event.currentTarget as HTMLElement).contains(next)) this.focusWasHere = false;
  }

  /**
   * Map, Steps or In words. The block picked, the edits on their way and the
   * undo list all live in the one editor, so a switch keeps them, and the
   * choice is kept per device size and person (REQ-FLOW-STEP-4).
   */
  protected choose(view: FlowView): void {
    this.adding.set(null);
    this.browsing.set(false);
    if (!this.wide()) {
      this.narrowView.set(view);
      // The phone map is for reading: a phone opens on Steps or In words.
      if (view !== 'map') writeStored(viewKey(false, this.person), view, enumCodec(NARROW_VIEWS));
      return;
    }
    this.chosen.set(view);
    writeStored(viewKey(true, this.person), view, enumCodec(VIEWS), 'local', {
      removeWhen: (v) => v === 'map',
    });
  }

  /** The reason for what the values say: the day view under the strategy. */
  protected seeWhy(): void {
    this.day()?.focus();
  }

  /** The path was lit from the day view: bring the strategy it is lit on into view. */
  protected showPath(): void {
    this.host.nativeElement
      .querySelector('.build')
      ?.scrollIntoView?.({ block: 'start', behavior: reducedMotion() ? 'auto' : 'smooth' });
  }

  /** The sheet on a narrow screen was dismissed: close what it held. */
  protected dismissSheet(): void {
    if (this.open()) this.closeBlock();
    else this.closeAdd();
  }

  /** A block was picked or added: open its settings and take focus there. */
  protected openBlock(id: string): void {
    this.adding.set(null);
    this.browsing.set(false);
    this.selected.set(id);
    const block = this.editor.document()?.blocks?.find((b) => b.id === id);
    this.openLane = (block && kinds(this.editor.catalogue()).get(block.kind)?.lane) || null;
    afterNextRender(() => this.form()?.focus(), { injector: this.injector });
  }

  /** The settings close: focus goes back to the block they belong to. */
  protected closeBlock(): void {
    const id = this.selected();
    this.selected.set(null);
    afterNextRender(() => this.focusBlock(id), { injector: this.injector });
  }

  /** A block was deleted: focus goes to its lane's Add, or the first block (REQ-FLOW-A11Y-4). */
  protected removed(): void {
    this.selected.set(null);
    const lane = this.openLane;
    afterNextRender(
      () => {
        const add = lane
          ? document.querySelector<HTMLElement>(
              `app-flow-build [data-lane="${lane}"] .add-btn, app-flow-build [id="add-${lane}-search"]`,
            )
          : null;
        if (add) add.focus();
        else this.focusBlock(null);
      },
      { injector: this.injector },
    );
  }

  private focusBlock(id: string | null): void {
    if (this.view() === 'words') {
      this.words()?.focusBlock(id);
      return;
    }
    // The steps stand in for a map whose code could not load.
    const map = this.view() === 'map' ? this.mapView() : undefined;
    if (map) map.focusBlock(id);
    else this.steps()?.focusRow(id);
  }

  // ---- adding on the map ---------------------------------------------------------

  /** A lane's Add on the map: one block straight away, or its list beside the map. */
  protected addIn(lane: Lane): void {
    if (this.adding() === lane) {
      this.closeAdd();
      return;
    }
    const choices = addChoices(lane, this.editor.document(), this.editor.catalogue());
    if (choices.length === 1 && choices[0].kind) {
      this.runChoice(choices[0]);
      return;
    }
    this.selected.set(null);
    this.browsing.set(false);
    this.adding.set(lane);
    afterNextRender(
      () =>
        document
          .querySelector<HTMLElement>(`#map-add-${lane}-search, .add-choices .choice`)
          ?.focus(),
      { injector: this.injector },
    );
  }

  /** All blocks: the whole list beside the map, to tap or to drag over (REQ-FLOW-MAP-3). */
  protected toggleBrowse(): void {
    if (this.browsing()) {
      this.closeAdd();
      return;
    }
    this.selected.set(null);
    this.adding.set(null);
    this.browsing.set(true);
    afterNextRender(() => document.querySelector<HTMLElement>('#map-add-all-search')?.focus(), {
      injector: this.injector,
    });
  }

  protected pickAny(kind: CatalogueBlock): void {
    this.pick(kind, this.addable().get(kind.kind) ?? null);
  }

  /** The change the refusal offers, such as a comparison in between (REQ-FLOW-WIRE-2). */
  protected fix(edits: FlowEdit[], label: string): void {
    void this.editor.apply(edits, { label }).then((ok) => {
      const added = edits.find((e) => e.op === 'add_block');
      if (ok && added?.op === 'add_block' && added.block.id) this.openBlock(added.block.id);
    });
  }

  protected closeAdd(): void {
    if (this.browsing()) {
      this.browsing.set(false);
      afterNextRender(
        () => document.querySelector<HTMLElement>('app-map-tools .blocks-btn')?.focus(),
        { injector: this.injector },
      );
      return;
    }
    const lane = this.adding();
    this.adding.set(null);
    if (lane) afterNextRender(() => this.mapView()?.focusAdd(lane), { injector: this.injector });
  }

  protected runChoice(choice: AddChoice): void {
    if (!choice.kind) return;
    this.pick(choice.kind, choice.role ?? null);
  }

  protected pick(kind: CatalogueBlock, role: AddChoice['role'] = null): void {
    const { id, edits, label } = addingEdits(
      kind,
      this.editor.document(),
      this.editor.catalogue(),
      role ?? null,
    );
    this.adding.set(null);
    this.browsing.set(false);
    void this.editor.apply(edits, { label }).then((ok) => {
      if (ok) this.openBlock(id);
    });
  }

  /** Ctrl or Cmd with Z undoes, with Shift (or Y) does again. Text fields keep their own. */
  protected onKey(event: KeyboardEvent): void {
    // Escape beside the map or the list goes back to the block, or to the lane's Add.
    if (event.key === 'Escape' && this.wide()) {
      if ((event.target as HTMLElement | null)?.closest?.('aside.panel')) {
        if (this.open()) {
          event.preventDefault();
          this.closeBlock();
        } else if (this.adding() || this.browsing()) {
          event.preventDefault();
          this.closeAdd();
        }
      }
      return;
    }
    if (this.readonly() || !(event.ctrlKey || event.metaKey) || event.altKey) return;
    if (typing(event.target)) return;
    const key = event.key.toLowerCase();
    if (key === 'z' && !event.shiftKey) {
      event.preventDefault();
      void this.editor.undo();
    } else if ((key === 'z' && event.shiftKey) || key === 'y') {
      event.preventDefault();
      void this.editor.redo();
    } else {
      return;
    }
  }

  protected retry(): void {
    const id = this.editor.draftId();
    if (id) void this.editor.open(id);
  }
}
