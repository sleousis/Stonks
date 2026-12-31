import { DOCUMENT } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  effect,
  inject,
  input,
  linkedSignal,
  resource,
  signal,
  untracked,
} from '@angular/core';
import { Router, RouterLink } from '@angular/router';

import type { DraftFlow, FlowDocument, FlowProposal } from '../../api/models';
import { StudioService } from '../../api/studio.service';
import { ApiError, errorMessage } from '../../core/http/api-error';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { PageHeader } from '../../shared/ui/page-header';
import { type SegmentOption, Segmented } from '../../shared/ui/segmented';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { FlowEditor } from './flow/flow-editor';
import { type FlowEdit, say } from './flow/flow-model';
import { WIDE_QUERY } from './flow/flow-view';
import { type BlockChange, FlowMap } from './flow/map/flow-map';
import { UndoHandover } from './flow/undo-later';

type Side = 'before' | 'after';

/** What happens to each block that is not the same on both sides. */
export function blockChanges(p: FlowProposal): ReadonlyMap<string, BlockChange> {
  const before = new Map((p.before.blocks ?? []).map((b) => [b.id, JSON.stringify(b)]));
  const after = new Map((p.after.blocks ?? []).map((b) => [b.id, JSON.stringify(b)]));
  const out = new Map<string, BlockChange>();
  for (const [id, b] of after) {
    if (!before.has(id)) out.set(id, 'added');
    else if (before.get(id) !== b) out.set(id, 'changed');
  }
  for (const id of before.keys()) if (!after.has(id)) out.set(id, 'removed');
  return out;
}

const ANSWERED: Record<Exclude<FlowProposal['status'], 'open'>, string> = {
  accepted: msg('You accepted this suggestion.'),
  rejected: msg('You turned this suggestion down.'),
  replaced: msg('A newer suggestion took its place.'),
};

/**
 * A change the assistant suggested, drawn before and after on the same map
 * the trader builds on (REQ-FLOW-AI-1, design section 14). What it changes
 * stands out, the rest steps back, and every row of the list lights its
 * block. Nothing is saved until Accept, and Accept is one step on the
 * draft's own Undo.
 *
 * What no block can do is named in place of a map, with nothing to accept
 * (REQ-FLOW-AI-2).
 */
@Component({
  selector: 'app-suggestion-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    EmptyState,
    ErrorState,
    FlowMap,
    GuardedSection,
    LoadingState,
    PageHeader,
    RouterLink,
    Segmented,
    TranslatePipe,
  ],
  providers: [FlowEditor],
  templateUrl: './suggestion.page.html',
  styleUrl: './suggestion.page.scss',
})
export class SuggestionPage {
  private readonly studio = inject(StudioService);
  private readonly router = inject(Router);
  private readonly toasts = inject(ToastService);
  private readonly handover = inject(UndoHandover);
  private readonly editor = inject(FlowEditor);
  private readonly doc = inject(DOCUMENT);

  readonly id = input.required<string>();

  protected readonly say = say;
  protected readonly read = resource({
    params: () => ({ id: this.id() }),
    loader: async ({ params }) => {
      const [suggestion, catalogue] = await Promise.all([
        this.studio.suggestion(params.id),
        this.studio.catalogue(),
      ]);
      return { suggestion, catalogue };
    },
  });
  protected readonly suggestion = linkedSignal<FlowProposal | null>(() =>
    this.read.hasValue() ? this.read.value().suggestion : null,
  );
  protected readonly notFound = computed(() => {
    const err = this.read.error();
    return err instanceof ApiError && err.status === 404;
  });
  protected readonly isNew = computed(() => !this.suggestion()?.draft_id);
  protected readonly title = computed(() => {
    const p = this.suggestion();
    if (!p) return msg('A suggestion');
    if (p.missing.length) return msg('No block can do this yet');
    return this.isNew()
      ? t('New strategy: {name}', { name: p.name })
      : t('A change to {name}', { name: p.name });
  });
  protected readonly answered = computed(() => {
    const status = this.suggestion()?.status;
    return status && status !== 'open' ? ANSWERED[status] : null;
  });
  protected readonly canAnswer = computed(() => {
    const p = this.suggestion();
    return !!p && p.status === 'open' && !p.missing.length;
  });
  protected readonly toFix = computed(() =>
    (this.suggestion()?.check.problems ?? []).filter((x) => x.weight !== 'warning'),
  );

  protected readonly side = signal<Side>('after');
  protected readonly sides: readonly SegmentOption<Side>[] = [
    { value: 'before', label: msg('Before') },
    { value: 'after', label: msg('After') },
  ];
  protected readonly marks = computed(() => {
    const p = this.suggestion();
    return p && !this.isNew() ? blockChanges(p) : null;
  });
  protected readonly selected = signal<string | null>(null);
  protected readonly wide = signal(false);
  protected readonly busy = signal<'accept' | 'reject' | null>(null);
  protected readonly refusal = signal<string | null>(null);

  constructor() {
    const media = globalThis.matchMedia?.(WIDE_QUERY);
    if (media) {
      this.wide.set(media.matches);
      const change = (e: MediaQueryListEvent): void => this.wide.set(e.matches);
      media.addEventListener('change', change);
      inject(DestroyRef).onDestroy(() => media.removeEventListener('change', change));
    }
    // The map draws from an editor, so this page gives it one that never saves.
    effect(() => {
      const p = this.suggestion();
      if (!p || !this.read.hasValue()) return;
      const catalogue = this.read.value().catalogue;
      const document = this.side() === 'before' ? p.before : p.after;
      untracked(() => {
        this.editor.catalogue.set(catalogue);
        this.editor.flow.set(this.drawn(p, document));
      });
    });
  }

  private drawn(p: FlowProposal, document: FlowDocument): DraftFlow {
    const after = this.side() === 'after';
    return {
      draft_id: p.draft_id ?? '',
      revision: '',
      format: 'blocks',
      name: p.name,
      document,
      // The check is of the strategy after the change.
      check: after ? p.check : { ...p.check, problems: [], unused: [] },
      view: p.view,
      left_out: [],
      notes: [],
      clock: { en: '', el: '' },
    } as DraftFlow;
  }

  /** Shows the block a row of the list is about, on the side that has it. */
  protected show(block: string | null | undefined): void {
    if (!block) return;
    const p = this.suggestion();
    const there = p?.after.blocks?.some((b) => b.id === block);
    this.side.set(there ? 'after' : 'before');
    this.selected.set(block);
    setTimeout(() => {
      this.doc
        .querySelector(`app-flow-map [data-block="${CSS.escape(block)}"]`)
        ?.scrollIntoView({ block: 'nearest', inline: 'center' });
    });
  }

  protected async accept(): Promise<void> {
    const p = this.suggestion();
    if (!p || this.busy()) return;
    this.busy.set('accept');
    this.refusal.set(null);
    try {
      const done = await this.studio.acceptSuggestion(p.id);
      if (done.flow) {
        this.handover.leave({
          draftId: done.draft_id,
          revision: done.flow.revision,
          edits: done.flow.undo as FlowEdit[],
          label: t('the suggested change'),
        });
      }
      this.toasts.success(
        done.created
          ? t('Made {name}.', { name: p.name })
          : t('Changed {name}. Undo takes it back.', { name: p.name }),
      );
      await this.router.navigate(['/studio', done.draft_id]);
    } catch (err) {
      this.refusal.set(errorMessage(err));
      this.read.reload();
    } finally {
      this.busy.set(null);
    }
  }

  protected async reject(): Promise<void> {
    const p = this.suggestion();
    if (!p || this.busy()) return;
    this.busy.set('reject');
    try {
      await this.studio.rejectSuggestion(p.id);
      this.toasts.info(t('Turned down. Nothing changed.'));
      await this.router.navigate(p.draft_id ? ['/studio', p.draft_id] : ['/studio']);
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(null);
    }
  }
}
