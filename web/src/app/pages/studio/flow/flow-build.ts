import { NgTemplateOutlet } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  Injector,
  afterNextRender,
  computed,
  inject,
  input,
  signal,
  viewChild,
} from '@angular/core';

import type { CatalogueBlock } from '../../../api/models';
import { enumCodec, readStored, writeStored } from '../../../core/storage/stored';
import { msg, t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { ErrorState, LoadingState } from '../../../shared/ui/states';
import { type SegmentOption, Segmented } from '../../../shared/ui/segmented';
import { Sheet } from '../../../shared/ui/sheet';
import { AddBlock } from './add-block';
import { BlockForm } from './block-form';
import { ADD_WORDS, type AddChoice, addChoices, addingEdits } from './flow-add';
import { FlowEditor } from './flow-editor';
import { FlowHead } from './flow-head';
import { FlowLive } from './flow-live';
import { type Lane, say } from './flow-model';
import { FlowSteps } from './flow-steps';
import { FlowMap } from './map/flow-map';
import { ValuesStrip } from './values-strip';

/** From this width the settings sit beside the list (the desktop breakpoint). */
export const WIDE_QUERY = '(min-width: 1100px)';

export type FlowView = 'map' | 'steps';
/** The view a person picked last, kept in this browser. */
export const VIEW_KEY = 'stonks.studio.view';
const VIEWS: readonly FlowView[] = ['map', 'steps'];
const VIEW_OPTIONS: readonly SegmentOption<FlowView>[] = [
  { value: 'map', label: msg('Map') },
  { value: 'steps', label: msg('Steps') },
];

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
    FlowHead,
    FlowMap,
    BlockForm,
    AddBlock,
    Sheet,
    Segmented,
    ValuesStrip,
    ErrorState,
    LoadingState,
  ],
  // Block values live as long as the build view (REQ-FLOW-LIVE-1).
  providers: [FlowLive],
  templateUrl: './flow-build.html',
  styleUrl: './flow-build.scss',
  host: { '(keydown)': 'onKey($event)' },
})
export class FlowBuild {
  protected readonly editor = inject(FlowEditor);
  private readonly injector = inject(Injector);

  readonly readonly = input(false);

  private readonly steps = viewChild(FlowSteps);
  private readonly form = viewChild(BlockForm);
  /** The map, once its code has loaded. */
  private readonly mapView = viewChild<{
    focusBlock(id: string | null): void;
    focusAdd(lane: Lane): void;
  }>('map');

  protected readonly say = say;
  protected readonly wide = signal(true);
  protected readonly viewOptions = VIEW_OPTIONS;
  /** The view picked on a wide screen, kept for the next visit. */
  protected readonly chosen = signal<FlowView>(readStored(VIEW_KEY, enumCodec(VIEWS), 'map'));
  /** A narrow screen always opens the steps, with the map one tap away (REQ-FLOW-PHONE-1). */
  private readonly narrowView = signal<FlowView>('steps');
  readonly view = computed<FlowView>(() => (this.wide() ? this.chosen() : this.narrowView()));

  protected readonly selected = this.editor.selected;
  /** The block whose settings are open, while it still exists. */
  protected readonly open = computed(() => {
    const id = this.selected();
    return id && this.editor.document()?.blocks?.some((b) => b.id === id) ? id : null;
  });
  /** Beside the steps the panel always stands; beside the map only while it has a block or a list. */
  protected readonly panel = computed(
    () => this.view() === 'steps' || !!this.open() || !!this.adding(),
  );
  protected readonly leftOut = computed(() => this.editor.flow()?.left_out ?? []);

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

  constructor() {
    const media = globalThis.matchMedia?.(WIDE_QUERY);
    if (media) {
      this.wide.set(media.matches);
      const change = (e: MediaQueryListEvent): void => this.wide.set(e.matches);
      media.addEventListener('change', change);
      inject(DestroyRef).onDestroy(() => media.removeEventListener('change', change));
    }
  }

  protected choose(view: FlowView): void {
    this.adding.set(null);
    if (!this.wide()) {
      this.narrowView.set(view);
      return;
    }
    this.chosen.set(view);
    writeStored(VIEW_KEY, view, enumCodec(VIEWS), 'local', { removeWhen: (v) => v === 'map' });
  }

  /** The sheet on a narrow screen was dismissed: close what it held. */
  protected dismissSheet(): void {
    if (this.open()) this.closeBlock();
    else this.closeAdd();
  }

  /** A block was picked or added: open its settings and take focus there. */
  protected openBlock(id: string): void {
    this.adding.set(null);
    this.selected.set(id);
    afterNextRender(() => this.form()?.focus(), { injector: this.injector });
  }

  /** The settings close: focus goes back to the block they belong to. */
  protected closeBlock(): void {
    const id = this.selected();
    this.selected.set(null);
    afterNextRender(() => this.focusBlock(id), { injector: this.injector });
  }

  protected removed(): void {
    this.selected.set(null);
    afterNextRender(() => this.focusBlock(null), { injector: this.injector });
  }

  private focusBlock(id: string | null): void {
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
    this.adding.set(lane);
    afterNextRender(
      () =>
        document
          .querySelector<HTMLElement>(`#map-add-${lane}-search, .add-choices .choice`)
          ?.focus(),
      { injector: this.injector },
    );
  }

  protected closeAdd(): void {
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
        } else if (this.adding()) {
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
