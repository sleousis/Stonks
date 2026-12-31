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
  linkedSignal,
  resource,
  signal,
  untracked,
} from '@angular/core';
import { Router, RouterLink } from '@angular/router';

import type { Draft, DraftValidation, FlowEditRequest } from '../../api/models';
import { StudioService } from '../../api/studio.service';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { ApiError, errorMessage } from '../../core/http/api-error';
import { ToastService } from '../../core/notify/toast.service';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { AgoPipe } from '../../shared/format.pipes';
import { AssistantOrigin, assistantOrigins } from '../../shared/ui/assistant-origin';
import { JobFailure } from '../../shared/ui/job-failure';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { PageHeader } from '../../shared/ui/page-header';
import { PermissionNote } from '../../shared/ui/permission-note';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';
import { BlockUpgrades } from './block-upgrades';
import { DescribeLink } from './describe-link';
import { DraftExport } from './draft-export';
import { DraftHistory } from './draft-history';
import { DraftShip } from './draft-ship';
import { DraftTest } from './draft-test';
import { FlowBuild } from './flow/flow-build';
import { FlowEditor } from './flow/flow-editor';
import { FlowWhy } from './flow/flow-why';
import { shortName } from './flow/flow-model';
import { type RuleSpecDoc, toDoc } from './rule-spec';
import { SpecJson } from './spec-json';
import { TradingViewScriptPanel } from './tradingview-script';
import { warnBeforeUnload } from '../../core/router/unsaved-changes';

export type DraftTab = 'build' | 'test' | 'ship';
/** Edits save on their own once typing pauses this long. */
export const AUTOSAVE_MS = 1000;

/** The API refused a save: the draft has a newer revision. */
function isMoved(err: unknown): boolean {
  return err instanceof ApiError && err.code === 'draft_moved';
}

/**
 * One draft: build it (the step list of its blocks), test it (backtest, lab
 * run) and ship it (register, enable / disable). A rule draft is edited as
 * blocks through one editor with undo (REQ-FLOW-STEP-1, REQ-FLOW-MAP-6).
 * Code drafts get a plain source editor instead, when the API allows them.
 */
@Component({
  selector: 'app-draft-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    TradingViewScriptPanel,
    AssistantOrigin,
    GuardedSection,
    RouterLink,
    JobFailure,
    PageHeader,
    PermissionNote,
    StatusPill,
    LoadingState,
    ErrorState,
    EmptyState,
    FlowBuild,
    SpecJson,
    DraftTest,
    DraftShip,
    DraftHistory,
    BlockUpgrades,
    DescribeLink,
    DraftExport,
    AgoPipe,
    TranslatePipe,
  ],
  templateUrl: './draft.page.html',
  styleUrl: './draft.page.scss',
  host: { '(window:beforeunload)': 'onBeforeUnload($event)' },
  providers: [FlowEditor, FlowWhy],
})
export class DraftPage {
  private readonly studio = inject(StudioService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly injector = inject(Injector);
  private readonly session = inject(SessionService);
  /** The one editor of the draft's blocks, shared by every view of them. */
  protected readonly flow = inject(FlowEditor);
  private readonly router = inject(Router);

  /** Saving, renaming, checking and testing need `lab.run`. */
  protected readonly canLab = computed(() => this.session.can('lab.run'));
  /** The raw JSON is an admin's tool, folded away (NB-08). */
  protected readonly canSeeJson = computed(() => this.session.can('operations.run'));

  readonly id = input.required<string>();
  /** Query param `?tab=test|ship` opens that tab ("Test again" on a strategy page). */
  readonly tab = input<string | undefined>(undefined);
  /** Query param `?first=1`: the first visit opened this template for you. */
  readonly first = input<string | undefined>(undefined);

  protected readonly draftRes = resource({
    params: () => ({ id: this.id() }),
    loader: ({ params }) => this.studio.draft(params.id),
  });

  /** The draft as last returned by the API (load, save, register, enable…). */
  protected readonly draft = linkedSignal<Draft | null>(() =>
    this.draftRes.hasValue() ? this.draftRes.value() : null,
  );
  /** Drafts a chat made, for their Created by assistant line (CHAT-TOOL-10). */
  protected readonly origins = assistantOrigins('strategy_draft');
  /** The assistant's newest suggestion for this draft that waits for an answer. */
  private readonly suggestions = resource({
    params: () => {
      const d = this.draft();
      return d?.kind === 'rule' ? { id: d.id } : undefined;
    },
    loader: async ({ params }) => {
      try {
        return await this.studio.suggestions(params.id);
      } catch {
        return []; // The draft works without it.
      }
    },
  });
  protected readonly waiting = computed(() =>
    this.suggestions.hasValue()
      ? (this.suggestions.value().find((s) => !s.missing.length && !s.out_of_date) ?? null)
      : null,
  );
  protected readonly isCode = computed(() => this.draft()?.kind === 'code');
  protected readonly isRule = computed(() => this.draft()?.kind === 'rule');

  // ---- rule drafts -----------------------------------------------------------
  /**
   * The rules the blocks compile to, for the Test tab: the server's check
   * gives them once the blocks are finished, the stored spec until then.
   */
  protected readonly spec = computed<RuleSpecDoc | null>(() => {
    const rules = this.flow.check()?.rules;
    if (rules) return toDoc(rules);
    return this.draftRes.hasValue() ? toDoc(this.draftRes.value().spec) : null;
  });
  /** The hypothesis as typed, before it is sent. */
  private readonly hypothesisTyped = signal<string | null>(null);
  protected readonly hypothesis = computed(
    () =>
      this.hypothesisTyped() ?? this.flow.document()?.hypothesis ?? this.spec()?.hypothesis ?? '',
  );
  private hypothesisTimer: ReturnType<typeof setTimeout> | null = null;

  // ---- code drafts -----------------------------------------------------------
  protected readonly source = linkedSignal(() =>
    this.draftRes.hasValue() ? (this.draftRes.value().source_code ?? '') : '',
  );
  private readonly savedSource = linkedSignal(() =>
    this.draftRes.hasValue() ? (this.draftRes.value().source_code ?? '') : '',
  );
  protected readonly paramsText = linkedSignal(() =>
    this.draftRes.hasValue() ? JSON.stringify(this.draftRes.value().spec, null, 2) : '{}',
  );
  private readonly savedParams = linkedSignal(() =>
    this.draftRes.hasValue() ? JSON.stringify(this.draftRes.value().spec, null, 2) : '{}',
  );
  protected readonly paramsError = computed(() => {
    try {
      const v: unknown = JSON.parse(this.paramsText());
      return typeof v === 'object' && v !== null && !Array.isArray(v)
        ? null
        : t('Parameters must be a JSON object.');
    } catch {
      return t('Parameters are not valid JSON.');
    }
  });

  /** Unsaved edits: code typed and not stored yet, or a hypothesis not yet sent. */
  protected readonly dirty = computed(() => {
    const d = this.draft();
    if (!d) return false;
    if (d.kind === 'code') {
      return this.source() !== this.savedSource() || this.paramsText() !== this.savedParams();
    }
    return this.hypothesisTyped() !== null || this.flow.retryable() !== null;
  });

  protected readonly saving = signal(false);
  /** Everything a save sends, to tell one version of the edits from the next. */
  private readonly edits = computed(() => JSON.stringify([this.source(), this.paramsText()]));
  /** The edits the last save could not store, and why. They stay on the page. */
  private readonly failed = signal<{ edits: string; why: string } | null>(null);
  protected readonly saveError = computed(() =>
    this.dirty() && this.isCode() ? (this.failed()?.why ?? null) : null,
  );
  /** The revision these edits started from: a save on top of a newer one is refused. */
  private readonly revision = linkedSignal(() =>
    this.draftRes.hasValue() ? (this.draftRes.value().revision ?? 1) : 1,
  );
  /** A save was refused: the draft was changed somewhere else (REQ-FLOW-VER-2). */
  protected readonly moved = signal(false);
  /** The copy or the newer draft is on its way. */
  protected readonly choosing = signal(false);
  protected readonly activeTab = signal<DraftTab>('build');
  protected readonly renaming = signal(false);
  protected readonly nameDraft = signal('');

  /**
   * Blocks that do not reach Holdings, named before a test so nothing is
   * left out in silence (REQ-FLOW-WIRE-5).
   */
  protected readonly unusedNames = computed(() => {
    const doc = this.flow.document();
    const catalogue = this.flow.catalogue();
    return (this.flow.check()?.unused ?? []).map((id) => shortName(doc, catalogue, id));
  });

  protected readonly problemCount = computed(() =>
    this.isRule() ? this.flow.blocking().length : 0,
  );
  /** The draft is gone (deleted, or a wrong link): a retry cannot bring it back. */
  protected readonly notFound = computed(() => {
    const err = this.draftRes.error();
    return err instanceof ApiError && err.status === 404;
  });

  protected readonly smoke = signal<DraftValidation | null>(null);
  protected readonly checking = signal(false);

  /** Handed to the test and ship panels so they run on the saved draft. */
  protected readonly ensureSaved = async (): Promise<boolean> => {
    if (await this.saveAll()) return true;
    // The steps never opened: say so, or the button seems to do nothing.
    if (this.isRule() && !this.flow.flow()) {
      this.toasts.error(
        errorMessage(this.flow.loadError()),
        t('Could not open the steps of this strategy'),
      );
    }
    return false;
  };

  constructor() {
    // A fresh draft id starts on the build tab (or the linked one) with no
    // stale smoke result.
    effect(() => {
      this.id();
      const start = this.tab();
      this.activeTab.set(start === 'test' || start === 'ship' ? start : 'build');
      this.smoke.set(null);
      this.failed.set(null);
      this.hypothesisTyped.set(null);
      this.moved.set(false);
    });
    // A rule draft opens as blocks, through the one editor.
    effect(() => {
      const d = this.draft();
      if (d?.kind !== 'rule') return;
      const id = d.id;
      untracked(() => {
        if (this.flow.draftId() !== id) void this.flow.open(id);
      });
    });
    // Edits save on their own (REQ-STRAT-STUDIO-14). A version that could not
    // be saved waits for Retry or the next edit instead of trying forever.
    effect((onCleanup) => {
      if (!this.isCode() || !this.dirty() || this.saving() || this.moved() || !this.canLab()) {
        return;
      }
      if (this.paramsError()) return;
      if (this.edits() === this.failed()?.edits) return;
      const timer = setTimeout(() => void this.save(), AUTOSAVE_MS);
      onCleanup(() => clearTimeout(timer));
    });
  }

  /** Typing the hypothesis sends it once typing pauses, as one undo step. */
  protected setHypothesis(hypothesis: string): void {
    this.hypothesisTyped.set(hypothesis);
    if (this.hypothesisTimer) clearTimeout(this.hypothesisTimer);
    this.hypothesisTimer = setTimeout(() => void this.sendHypothesis(), AUTOSAVE_MS);
  }

  private async sendHypothesis(): Promise<boolean> {
    if (this.hypothesisTimer) clearTimeout(this.hypothesisTimer);
    this.hypothesisTimer = null;
    const text = this.hypothesisTyped();
    if (text === null) return true;
    const edit: FlowEditRequest['edits'][number] = { op: 'set_text', hypothesis: text };
    const ok = await this.flow.apply([edit], {
      label: t('why it should work'),
      join: 'hypothesis',
    });
    if (ok && this.hypothesisTyped() === text) this.hypothesisTyped.set(null);
    return ok;
  }

  /** An admin pastes version 1 rules: the server turns them into edits of the blocks. */
  protected async applyJson(raw: Record<string, unknown>): Promise<void> {
    const d = this.draft();
    if (!d) return;
    try {
      this.draft.set(await this.studio.update(d.id, { spec: raw }));
      await this.flow.open(d.id);
      this.toasts.info(t('Loaded the JSON into the steps.'));
    } catch {
      // The error interceptor already showed the API's message.
    }
  }

  protected onDraftChanged(next: Draft): void {
    this.draft.set(next);
  }

  /** Went back to an earlier version: the page shows its rules and name. */
  protected async onRestored(next: Draft): Promise<void> {
    this.draft.set(next);
    this.revision.set(next.revision ?? 1);
    if (next.kind === 'rule') await this.flow.open(next.id);
  }

  // ---- duplicate (REQ-STRAT-STUDIO-19) -----------------------------------------
  protected readonly duplicating = signal(false);

  /** Save what is pending, copy the draft and open the copy. */
  async duplicate(): Promise<void> {
    const d = this.draft();
    if (!d || !this.canLab() || this.duplicating()) return;
    this.duplicating.set(true);
    try {
      if (!(await this.saveAll())) return;
      const copy = await this.studio.duplicate(d.id);
      this.toasts.success(t('Made {name}.', { name: copy.name }));
      await this.router.navigate(['/studio', copy.id]);
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.duplicating.set(false);
    }
  }

  // ---- tabs ------------------------------------------------------------------
  protected readonly tabs: { id: DraftTab; label: string }[] = [
    { id: 'build', label: msg('Build') },
    { id: 'test', label: msg('Test') },
    { id: 'ship', label: msg('Ship') },
  ];

  /** A result's next step on another tab. */
  protected goTo(tab: DraftTab): void {
    this.activeTab.set(tab);
    this.focusAfterRender(`#tab-${tab}`);
  }

  protected onTabKey(event: KeyboardEvent): void {
    const order = this.tabs.map((t) => t.id);
    const i = order.indexOf(this.activeTab());
    const next =
      event.key === 'ArrowRight'
        ? order[(i + 1) % order.length]
        : event.key === 'ArrowLeft'
          ? order[(i + order.length - 1) % order.length]
          : event.key === 'Home'
            ? order[0]
            : event.key === 'End'
              ? order[order.length - 1]
              : null;
    if (!next) return;
    event.preventDefault();
    this.activeTab.set(next);
    this.host.nativeElement.querySelector<HTMLElement>(`#tab-${next}`)?.focus();
  }

  // ---- saving ----------------------------------------------------------------
  /** The save request in flight, shared by Save, `ensureSaved` and `check()`. */
  private inflight: Promise<boolean> | null = null;

  /**
   * Saves pending edits. Resolves true when what was sent is saved. Callers
   * that arrive while a save runs share it instead of sending a second PATCH.
   */
  save(): Promise<boolean> {
    if (this.inflight) return this.inflight;
    const run = this.saveOnce().finally(() => {
      if (this.inflight === run) this.inflight = null;
    });
    this.inflight = run;
    return run;
  }

  /** Saves until nothing is pending: edits typed during a save go out too. */
  async saveAll(): Promise<boolean> {
    if (this.isRule()) {
      // A page just opened may still read its steps: wait for them, or a
      // press on Put on trial or Run backtest would be dropped.
      await this.flow.settled();
      if (!(await this.sendHypothesis())) return false;
      await this.flow.settled();
      return !!this.draft() && !!this.flow.flow() && this.flow.retryable() === null;
    }
    if (this.moved()) return false;
    while (this.dirty()) {
      if (!(await this.save())) return false;
    }
    return !!this.draft();
  }

  private async saveOnce(): Promise<boolean> {
    const d = this.draft();
    if (!d) return false;
    if (!this.dirty()) return true;
    if (!this.canLab() || this.moved()) return false;
    if (d.kind !== 'code') return this.saveAll();
    if (this.paramsError()) {
      this.toasts.error(this.paramsError() ?? '', t('Cannot save'));
      return false;
    }
    // Snapshot what is sent: edits typed during the request stay unsaved.
    const sourceSent = this.source();
    const paramsSent = this.paramsText();
    const editsSent = this.edits();
    this.saving.set(true);
    try {
      const body = {
        source_code: sourceSent,
        spec: JSON.parse(paramsSent) as Record<string, unknown>,
        base_revision: this.revision(),
      };
      const next = await this.studio.update(d.id, body, true);
      // Another draft opened while this one saved: its page is not touched.
      if (this.draft()?.id !== d.id) return true;
      this.draft.set(next);
      this.revision.set(next.revision ?? 1);
      this.failed.set(null);
      this.savedSource.set(sourceSent);
      this.savedParams.set(paramsSent);
      return true;
    } catch (err) {
      if (this.draft()?.id !== d.id) return false;
      if (isMoved(err)) this.moved.set(true);
      else this.failed.set({ edits: editsSent, why: errorMessage(err) });
      return false;
    } finally {
      this.saving.set(false);
    }
  }

  /** What the page holds now: the rules, or the code with its settings. */
  private content(): { spec: Record<string, unknown>; source_code?: string } {
    return this.isCode()
      ? {
          source_code: this.source(),
          spec: JSON.parse(this.paramsText()) as Record<string, unknown>,
        }
      : { spec: JSON.parse(JSON.stringify(this.spec())) as Record<string, unknown> };
  }

  /** Keep these edits as a new draft. Rules share the count of checks with this one. */
  protected async keepAsCopy(): Promise<void> {
    const d = this.draft();
    if (!d || this.choosing() || (this.isCode() && this.paramsError())) return;
    this.choosing.set(true);
    const edits = this.edits();
    try {
      const copy = await this.studio.create({
        name: t('{name} (my copy)', { name: d.name }).slice(0, 100),
        kind: d.kind,
        // Only rules have a count of checks to keep.
        ...(d.kind === 'rule' ? { copy_of: d.id } : {}),
        ...this.content(),
      });
      // What was typed while the copy was made is in neither draft: stay.
      if (this.edits() !== edits) {
        this.toasts.info(t('Your copy was saved without your last edits. Save it once more.'));
        return;
      }
      this.markSaved();
      this.toasts.success(t('Saved as {name}.', { name: copy.name }));
      await this.router.navigate(['/studio', copy.id]);
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.choosing.set(false);
    }
  }

  /** Drop these edits and read the draft as it is now. */
  protected async openNewer(): Promise<void> {
    if (this.choosing()) return;
    this.choosing.set(true);
    try {
      const d = this.draft();
      const next = d && (await this.studio.draft(d.id));
      if (!next || this.draft()?.id !== next.id) return;
      this.draftRes.set(next);
      this.moved.set(false);
      this.failed.set(null);
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.choosing.set(false);
    }
  }

  private markSaved(): void {
    this.savedSource.set(this.source());
    this.savedParams.set(this.paramsText());
  }

  async discard(): Promise<void> {
    const ok = await this.confirm.confirm({
      title: t('Discard unsaved changes?'),
      message: t('The draft goes back to its last saved version.'),
      confirmLabel: t('Discard'),
      tone: 'danger',
    });
    if (!ok) return;
    this.draftRes.reload();
  }

  /** Save, then smoke-run the strategy on sample data (or the given tickers). */
  async check(): Promise<void> {
    const d = this.draft();
    if (!d || this.checking() || !this.canLab()) return;
    this.checking.set(true);
    try {
      if (!(await this.saveAll())) return;
      this.smoke.set(await this.studio.validate(d.id, {}));
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.checking.set(false);
    }
  }

  // ---- export (REQ-FLOW-SHARE-1) -----------------------------------------------
  protected readonly exporting = linkedSignal({
    source: () => this.id(),
    computation: () => false,
  });

  /** Close what goes along in a file and give focus back to Export. */
  protected closeExport(): void {
    this.exporting.set(false);
    this.focusAfterRender('#draft-export-button');
  }

  // ---- rename ----------------------------------------------------------------
  protected startRename(): void {
    if (!this.canLab()) return;
    this.nameDraft.set(this.draft()?.name ?? '');
    this.renaming.set(true);
    this.focusAfterRender('#draft-rename');
  }

  /** Close the rename form and give focus back to the Rename button. */
  protected closeRename(): void {
    this.renaming.set(false);
    this.focusAfterRender('#draft-rename-button');
  }

  private focusAfterRender(selector: string): void {
    afterNextRender(() => this.host.nativeElement.querySelector<HTMLElement>(selector)?.focus(), {
      injector: this.injector,
    });
  }

  async rename(): Promise<void> {
    const d = this.draft();
    const name = this.nameDraft().trim();
    if (!d || !name) return;
    if (name === d.name) {
      this.closeRename();
      return;
    }
    // One save at a time: each one starts from the revision of the one before.
    while (this.inflight) await this.inflight;
    const run = this.renameOnce(d.id, name).finally(() => {
      if (this.inflight === run) this.inflight = null;
    });
    this.inflight = run;
    await run;
  }

  private async renameOnce(id: string, name: string): Promise<boolean> {
    if (this.draft()?.id !== id) return false;
    this.saving.set(true); // holds the save of edits back, and starts it after
    try {
      // The name is part of the blocks: a block change on its way was made on
      // the revision before the rename, so it goes first or it is refused.
      if (!this.isCode()) await this.flow.settled();
      if (this.draft()?.id !== id) return false;
      // A rule draft's blocks keep their own revision in the flow editor, so
      // only a code draft names the revision its rename started from.
      const body = this.isCode() ? { name, base_revision: this.revision() } : { name };
      const next = await this.studio.update(id, body, true);
      if (this.draft()?.id !== id) return true;
      this.draft.set(next);
      this.revision.set(next.revision ?? 1);
      // The name is part of the blocks: read their new revision.
      if (next.kind === 'rule') await this.flow.open(next.id);
      this.closeRename();
      this.toasts.success(t('Renamed to {name}.', { name: next.name }));
      return true;
    } catch (err) {
      if (this.draft()?.id === id && isMoved(err)) {
        this.moved.set(true);
        this.closeRename();
      } else {
        this.toasts.error(errorMessage(err), err instanceof ApiError ? err.title : undefined);
      }
      return false;
    } finally {
      this.saving.set(false);
    }
  }

  // ---- leaving ---------------------------------------------------------------
  /** Route guard: save what is pending, and ask only when that fails. */
  async canLeave(): Promise<boolean> {
    // Its steps are still on their way, so nothing was changed yet.
    if (this.isRule() && !this.flow.flow() && !this.dirty()) return true;
    if (await this.saveAll()) return true;
    if (!this.dirty()) return true;
    return this.confirm.confirm({
      title: t('Leave without saving?'),
      message: t('Your changes to this draft have not been saved and will be lost.'),
      confirmLabel: t('Leave'),
      cancelLabel: t('Stay'),
      tone: 'danger',
    });
  }

  protected onBeforeUnload(event: BeforeUnloadEvent): void {
    warnBeforeUnload(event, this.dirty());
  }
}
