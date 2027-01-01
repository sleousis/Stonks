import { Injectable, type WritableSignal, computed, inject, signal } from '@angular/core';

import type { BlockCatalogue, DraftFlow, FlowProblem } from '../../../api/models';
import { StudioService } from '../../../api/studio.service';
import { ApiError, errorMessage } from '../../../core/http/api-error';
import { t } from '../../../core/i18n/translate';
import { type FlowEdit, applyLocally } from './flow-model';
import { UndoHandover } from './undo-later';

/** Undo keeps at least this many steps of this session (REQ-FLOW-MAP-6). */
export const UNDO_DEPTH = 200;
/** Changes to the same thing this close together are one undo step. */
export const JOIN_MS = 1500;

interface Step {
  /** The edits that go back (or forward again). */
  edits: FlowEdit[];
  /** What changed, said on the Undo button's label. */
  label: string;
  /** Changes that share a key and follow each other closely join. */
  key: string | null;
  at: number;
}

export interface ApplyOptions {
  /** Said on Undo and to a screen reader: "Undo: change Length". */
  label?: string;
  /** A slider drag or typing into one field: edits with the same key join into one step. */
  join?: string;
}

/** A change that waits for the one before it and may still take a newer one of the same thing. */
interface Waiting {
  id: number;
  join: string;
  edits: FlowEdit[];
  run: Promise<boolean>;
}

/** A change kept for Retry, with how it was labelled. */
interface Kept {
  edits: FlowEdit[];
  options: ApplyOptions;
}

/**
 * The one editor of a strategy made of blocks, shared by the step list and
 * the map (REQ-FLOW-MAP-6, REQ-FLOW-STEP-1). Every change is a list of typed
 * edits sent to the server on the revision last read, all or none
 * (REQ-FLOW-API-3). The server answers with the edits that undo it, so undo
 * and redo are changes like any other and never guess.
 *
 * Provide it on the page that edits one draft.
 */
@Injectable()
export class FlowEditor {
  private readonly studio = inject(StudioService);
  private readonly handover = inject(UndoHandover);

  readonly draftId = signal<string | null>(null);
  /** The draft as blocks, as the server last returned it. */
  readonly flow = signal<DraftFlow | null>(null);
  readonly catalogue = signal<BlockCatalogue | null>(null);
  readonly loadError = signal<unknown>(null);
  readonly loading = signal(false);
  /** A change is on its way to the server. */
  readonly saving = signal(false);
  /** Why the last change was not saved, in words, with the problems the server named. */
  readonly refusal = signal<{ message: string; problems: FlowProblem[] } | null>(null);
  /** A change that did not reach the server, or met a server fault: Retry sends it again. */
  readonly retryable = signal<Kept | null>(null);
  /** Said once after a change settles, for a screen reader (design section 15). */
  readonly announcement = signal('');
  /** The block a person last added or picked. */
  readonly selected = signal<string | null>(null);

  private readonly undoStack = signal<Step[]>([]);
  private readonly redoStack = signal<Step[]>([]);
  readonly canUndo = computed(() => this.undoStack().length > 0 && !!this.flow());
  readonly canRedo = computed(() => this.redoStack().length > 0 && !!this.flow());
  readonly undoLabel = computed(() => this.undoStack().at(-1)?.label ?? '');
  readonly redoLabel = computed(() => this.redoStack().at(-1)?.label ?? '');
  readonly undoDepth = computed(() => this.undoStack().length);

  /** Changes sent and not answered yet, in order. */
  private readonly pending = signal<{ id: number; edits: FlowEdit[] }[]>([]);
  private nextPending = 0;
  /**
   * The document as the server last returned it with the changes still on
   * their way laid over it, so a second change made before the first is
   * answered builds on the first instead of undoing it.
   */
  readonly document = computed(() => {
    const doc = this.flow()?.document ?? null;
    // A change that met a fault stays on the page until Retry (REQ-STRAT-STUDIO-14).
    const kept = this.retryable()?.edits ?? [];
    const waiting = [...kept, ...this.pending().flatMap((p) => p.edits)];
    return doc && waiting.length ? applyLocally(doc, waiting) : doc;
  });
  readonly check = computed(() => this.flow()?.check ?? null);
  /** Problems that stop a test, not warnings. */
  readonly blocking = computed(() =>
    (this.check()?.problems ?? []).filter((p) => p.weight !== 'warning'),
  );

  /** The last change in line, while a newer one of the same thing may take its place. */
  private waiting: Waiting | null = null;
  /** Changes wait for the one before, so each goes on the newest revision. */
  private queue: Promise<unknown> = Promise.resolve();
  /** The read of the draft on its way. It never rejects. */
  private opening: Promise<void> = Promise.resolve();

  /** Opens a draft, or reads it again. The undo history stays with its draft. */
  open(draftId: string): Promise<void> {
    this.opening = this.read(draftId);
    return this.opening;
  }

  /**
   * Rules to read and never change, such as a registered strategy's
   * (REQ-FLOW-MIG-3). With no draft, no change can be sent.
   */
  show(rules: Pick<DraftFlow, 'document' | 'check' | 'clock' | 'notes'>, blocks: BlockCatalogue) {
    this.draftId.set(null);
    this.undoStack.set([]);
    this.redoStack.set([]);
    this.catalogue.set(blocks);
    this.flow.set({
      ...rules,
      draft_id: '',
      format: 'blocks',
      left_out: [],
      revision: '',
      view: {},
    });
  }

  private async read(draftId: string): Promise<void> {
    if (this.draftId() !== draftId) {
      this.undoStack.set([]);
      this.redoStack.set([]);
      this.selected.set(null);
      this.flow.set(null);
    }
    this.draftId.set(draftId);
    this.loading.set(true);
    this.loadError.set(null);
    try {
      const [flow, catalogue] = await Promise.all([
        this.studio.flow(draftId),
        this.catalogue() ? Promise.resolve(this.catalogue()) : this.studio.catalogue(),
      ]);
      if (this.draftId() !== draftId) return;
      this.catalogue.set(catalogue);
      this.flow.set(flow);
      const left = this.handover.take(draftId, flow.revision);
      if (left) {
        const back: Step = { edits: left.edits, label: left.label, key: null, at: Date.now() };
        this.push(this.undoStack, back, false);
      }
    } catch (err) {
      if (this.draftId() === draftId) this.loadError.set(err);
    } finally {
      this.loading.set(false);
    }
  }

  /**
   * Sends one change. Resolves true when it is saved. A change that shares
   * its `join` with the last one still in line takes its place, so a held
   * arrow key sends its newest limit and not one change per key press.
   */
  apply(edits: FlowEdit[], options: ApplyOptions = {}): Promise<boolean> {
    if (!edits.length) return Promise.resolve(true);
    const last = this.waiting;
    if (last && last.join === options.join) {
      last.edits = edits;
      this.pending.update((p) => p.map((x) => (x.id === last.id ? { id: last.id, edits } : x)));
      return last.run;
    }
    const id = this.nextPending++;
    this.pending.update((p) => [...p, { id, edits }]);
    const inLine: Waiting = {
      id,
      join: options.join ?? '',
      edits,
      run: this.queue
        .then(() => {
          if (this.waiting === inLine) this.waiting = null;
          const taken = this.takeKept(id, inLine.edits);
          return this.send(taken.all, options, 'do', taken.kept);
        })
        .finally(() => this.pending.update((p) => p.filter((x) => x.id !== id))),
    };
    this.waiting = options.join ? inLine : null;
    this.queue = inLine.run.catch(() => undefined);
    return inLine.run;
  }

  /**
   * A change kept after a fault goes along with the next one sent, so it is
   * never dropped, even when that one was already waiting when the fault came.
   * It moves into the waiting change, so the page keeps showing it.
   */
  private takeKept(id: number, edits: FlowEdit[]): { all: FlowEdit[]; kept: Kept | null } {
    const kept = this.retryable();
    if (!kept) return { all: edits, kept: null };
    const all = [...kept.edits, ...edits];
    this.retryable.set(null);
    this.pending.update((p) => p.map((x) => (x.id === id ? { id, edits: all } : x)));
    return { all, kept };
  }

  undo(): Promise<boolean> {
    // A change made after this goes after it, never into one before it.
    this.waiting = null;
    const run = this.queue.then(() => this.step('undo'));
    this.queue = run.catch(() => undefined);
    return run;
  }

  redo(): Promise<boolean> {
    this.waiting = null;
    const run = this.queue.then(() => this.step('redo'));
    this.queue = run.catch(() => undefined);
    return run;
  }

  /** Sends again the change that did not get through. */
  retry(): Promise<boolean> {
    const again = this.retryable();
    if (!again) return Promise.resolve(true);
    this.retryable.set(null);
    return this.apply(again.edits, again.options);
  }

  /** Waits for the draft to be read and for every change sent so far. */
  async settled(): Promise<void> {
    await this.opening;
    await this.queue;
  }

  private async step(way: 'undo' | 'redo'): Promise<boolean> {
    const stack = way === 'undo' ? this.undoStack : this.redoStack;
    const top = stack().at(-1);
    if (!top) return false;
    return this.send(top.edits, { label: top.label }, way);
  }

  private async send(
    edits: FlowEdit[],
    options: ApplyOptions,
    way: 'do' | 'undo' | 'redo',
    kept: Kept | null = null,
  ): Promise<boolean> {
    const id = this.draftId();
    const flow = this.flow();
    if (!id || !flow) return false;
    this.saving.set(true);
    try {
      const saved = await this.studio.editFlow(id, { revision: flow.revision, edits });
      if (this.draftId() !== id) return false;
      const { undo, ...next } = saved;
      const back: Step = {
        edits: undo as FlowEdit[],
        label: options.label ?? '',
        key: way === 'do' ? (options.join ?? null) : null,
        at: Date.now(),
      };
      if (way === 'do') {
        this.redoStack.set([]);
        this.push(this.undoStack, back, true);
      } else if (way === 'undo') {
        this.undoStack.update((s) => s.slice(0, -1));
        this.push(this.redoStack, back, false);
      } else {
        this.redoStack.update((s) => s.slice(0, -1));
        this.push(this.undoStack, back, false);
      }
      this.flow.set(next);
      this.refusal.set(null);
      this.announce(way, options.label ?? '');
      return true;
    } catch (err) {
      if (this.draftId() !== id) return false;
      const fault = !(err instanceof ApiError) || err.status === 0 || err.status >= 500;
      // An undo or redo that fails leaves a kept change as it was. A refused
      // change saved nothing, so a kept change it carried stays kept.
      if (way === 'do') this.retryable.set(fault ? { edits, options } : kept);
      await this.refused(err, id);
      return false;
    } finally {
      this.saving.set(false);
    }
  }

  /** Puts a step on a stack: a close follow-up of the same change joins the one before. */
  private push(stack: WritableSignal<Step[]>, step: Step, mayJoin: boolean): void {
    stack.update((s) => {
      const last = s.at(-1);
      if (mayJoin && last && step.key && last.key === step.key && step.at - last.at < JOIN_MS) {
        // The step before already goes back to the state before the first change.
        return [...s.slice(0, -1), { ...last, at: step.at }];
      }
      return [...s, step].slice(-UNDO_DEPTH);
    });
  }

  private async refused(err: unknown, draftId: string): Promise<void> {
    if (err instanceof ApiError && err.code === 'draft_changed') {
      // Saved somewhere else first: show the newer one. This session's steps
      // were made on the older one, so they go. Versions bring earlier ones back.
      this.undoStack.set([]);
      this.redoStack.set([]);
      this.refusal.set({
        message: t(
          'This strategy was changed somewhere else, so it now shows the newer version. Make your change again. To go back to an earlier one, use Versions.',
        ),
        problems: [],
      });
      await this.open(draftId);
      return;
    }
    const problems =
      err instanceof ApiError && Array.isArray(err.problem['errors'])
        ? (err.problem['errors'] as FlowProblem[])
        : [];
    this.refusal.set({ message: errorMessage(err), problems });
  }

  private announce(way: 'do' | 'undo' | 'redo', label: string): void {
    const blocking = this.blocking().length;
    const state =
      blocking === 0
        ? t('Ready to test.')
        : blocking === 1
          ? t('1 thing to fix before a test.')
          : t('{n} things to fix before a test.', { n: blocking });
    const done =
      way === 'undo'
        ? t('Undone: {what}.', { what: label || t('the last change') })
        : way === 'redo'
          ? t('Done again: {what}.', { what: label || t('the change') })
          : t('Saved.');
    this.announcement.set(`${done} ${state}`);
  }
}
