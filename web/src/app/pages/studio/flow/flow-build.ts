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

import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { ErrorState, LoadingState } from '../../../shared/ui/states';
import { Sheet } from '../../../shared/ui/sheet';
import { BlockForm } from './block-form';
import { FlowEditor } from './flow-editor';
import { say } from './flow-model';
import { FlowSteps } from './flow-steps';

/** From this width the settings sit beside the list (the desktop breakpoint). */
export const WIDE_QUERY = '(min-width: 1100px)';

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
 * Building a strategy as steps: the step list, and the settings of the block
 * picked in it, beside the list on a wide screen and in a sheet on a narrow
 * one (REQ-FLOW-MAP-4, REQ-FLOW-PHONE-1). Undo and redo work from the
 * keyboard anywhere on it (REQ-FLOW-A11Y-1).
 */
@Component({
  selector: 'app-flow-build',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, FlowSteps, BlockForm, Sheet, ErrorState, LoadingState],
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

  protected readonly say = say;
  protected readonly wide = signal(true);
  protected readonly selected = this.editor.selected;
  /** The block whose settings are open, while it still exists. */
  protected readonly open = computed(() => {
    const id = this.selected();
    return id && this.editor.document()?.blocks?.some((b) => b.id === id) ? id : null;
  });
  protected readonly leftOut = computed(() => this.editor.flow()?.left_out ?? []);

  constructor() {
    const media = globalThis.matchMedia?.(WIDE_QUERY);
    if (media) {
      this.wide.set(media.matches);
      const change = (e: MediaQueryListEvent): void => this.wide.set(e.matches);
      media.addEventListener('change', change);
      inject(DestroyRef).onDestroy(() => media.removeEventListener('change', change));
    }
  }

  /** A row was picked or a block added: open its settings and take focus there. */
  protected openBlock(id: string): void {
    this.selected.set(id);
    afterNextRender(() => this.form()?.focus(), { injector: this.injector });
  }

  /** The settings close: focus goes back to the row they belong to. */
  protected closeBlock(): void {
    const id = this.selected();
    this.selected.set(null);
    afterNextRender(() => this.steps()?.focusRow(id), { injector: this.injector });
  }

  protected removed(): void {
    this.selected.set(null);
    afterNextRender(() => this.steps()?.focusRow(null), { injector: this.injector });
  }

  /** Ctrl or Cmd with Z undoes, with Shift (or Y) does again. Text fields keep their own. */
  protected onKey(event: KeyboardEvent): void {
    // Escape in the settings beside the list goes back to the step (the sheet has its own).
    if (event.key === 'Escape' && this.wide() && this.open()) {
      if ((event.target as HTMLElement | null)?.closest?.('aside.panel')) {
        event.preventDefault();
        this.closeBlock();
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
