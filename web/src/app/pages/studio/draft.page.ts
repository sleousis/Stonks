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
} from '@angular/core';
import { Router, RouterLink } from '@angular/router';

import type { Draft, DraftValidation } from '../../api/models';
import { StudioService } from '../../api/studio.service';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { ApiError, errorMessage } from '../../core/http/api-error';
import { ToastService } from '../../core/notify/toast.service';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { AgoPipe } from '../../shared/format.pipes';
import { JobFailure } from '../../shared/ui/job-failure';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { PageHeader } from '../../shared/ui/page-header';
import { PermissionNote } from '../../shared/ui/permission-note';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';
import { DraftShip } from './draft-ship';
import { DraftTest } from './draft-test';
import { RuleBuilder } from './rule-builder';
import {
  type RuleSpecDoc,
  type SpecIssue,
  assetClassesFromSchema,
  describePath,
  indicatorKindsFromSchema,
  localIssues,
  mergeIssues,
  toDoc,
  toIssueMap,
} from './rule-spec';
import { SpecJson } from './spec-json';
import { warnBeforeUnload } from '../../core/router/unsaved-changes';

export type DraftTab = 'build' | 'test' | 'ship';
const VALIDATE_DEBOUNCE_MS = 400;
/** Edits save on their own once typing pauses this long. */
export const AUTOSAVE_MS = 1000;

/** The API refused a save: the draft has a newer revision. */
function isMoved(err: unknown): boolean {
  return err instanceof ApiError && err.code === 'draft_moved';
}

function sleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    const t = setTimeout(resolve, ms);
    signal.addEventListener('abort', () => {
      clearTimeout(t);
      reject(signal.reason);
    });
  });
}

/**
 * One draft: build the rules (visual builder + JSON), test them (backtest,
 * lab run) and ship them (register, enable / disable). Code drafts get a
 * plain source editor instead of the builder, when the API allows them.
 */
@Component({
  selector: 'app-draft-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    GuardedSection,
    RouterLink,
    JobFailure,
    PageHeader,
    PermissionNote,
    StatusPill,
    LoadingState,
    ErrorState,
    EmptyState,
    RuleBuilder,
    SpecJson,
    DraftTest,
    DraftShip,
    AgoPipe,
    TranslatePipe,
  ],
  templateUrl: './draft.page.html',
  styleUrl: './draft.page.scss',
  host: { '(window:beforeunload)': 'onBeforeUnload($event)' },
})
export class DraftPage {
  private readonly studio = inject(StudioService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly injector = inject(Injector);
  private readonly session = inject(SessionService);
  private readonly router = inject(Router);

  /** Saving, renaming, checking and testing need `lab.run`. */
  protected readonly canLab = computed(() => this.session.can('lab.run'));
  /** The raw JSON is an admin's tool, folded away (NB-08). */
  protected readonly canSeeJson = computed(() => this.session.can('operations.run'));

  readonly id = input.required<string>();
  /** Query param `?tab=test|ship` opens that tab ("Test again" on a strategy page). */
  readonly tab = input<string | undefined>(undefined);

  protected readonly draftRes = resource({
    params: () => ({ id: this.id() }),
    loader: ({ params }) => this.studio.draft(params.id),
  });
  protected readonly schema = resource({ loader: () => this.studio.schema() });
  protected readonly kinds = computed(() =>
    indicatorKindsFromSchema(this.schema.hasValue() ? this.schema.value() : null),
  );
  protected readonly assetClasses = computed(() =>
    assetClassesFromSchema(this.schema.hasValue() ? this.schema.value() : null),
  );

  /** The draft as last returned by the API (load, save, register, enable…). */
  protected readonly draft = linkedSignal<Draft | null>(() =>
    this.draftRes.hasValue() ? this.draftRes.value() : null,
  );
  protected readonly isCode = computed(() => this.draft()?.kind === 'code');

  // ---- rule drafts -----------------------------------------------------------
  /** Working copy the builder edits; reset only when the draft (re)loads. */
  protected readonly spec = linkedSignal<RuleSpecDoc | null>(() =>
    this.draftRes.hasValue() ? toDoc(this.draftRes.value().spec) : null,
  );
  private readonly savedJson = linkedSignal(() =>
    this.draftRes.hasValue() ? JSON.stringify(toDoc(this.draftRes.value().spec)) : '',
  );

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

  protected readonly dirty = computed(() => {
    const d = this.draft();
    if (!d) return false;
    if (d.kind === 'code') {
      return this.source() !== this.savedSource() || this.paramsText() !== this.savedParams();
    }
    const s = this.spec();
    return !!s && JSON.stringify(s) !== this.savedJson();
  });

  protected readonly saving = signal(false);
  /** Everything a save sends, to tell one version of the edits from the next. */
  private readonly edits = computed(() =>
    this.isCode()
      ? JSON.stringify([this.source(), this.paramsText()])
      : JSON.stringify(this.spec()),
  );
  /** The edits the last save could not store, and why. They stay on the page. */
  private readonly failed = signal<{ edits: string; why: string } | null>(null);
  protected readonly saveError = computed(() =>
    this.dirty() ? (this.failed()?.why ?? null) : null,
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

  // ---- validation --------------------------------------------------------------
  /** Validates the working spec against the API as you type (debounced, silent). */
  protected readonly validation = resource({
    params: () => (this.isCode() || !this.canLab() ? undefined : (this.spec() ?? undefined)),
    loader: async ({ params, abortSignal }) => {
      await sleep(VALIDATE_DEBOUNCE_MS, abortSignal);
      return this.studio.validateSpec({ spec: params as Record<string, unknown> }, true);
    },
  });
  protected readonly apiIssues = computed<SpecIssue[]>(() =>
    this.validation.hasValue() ? this.validation.value().issues : [],
  );
  protected readonly issues = computed<SpecIssue[]>(() => {
    const s = this.spec();
    if (!s) return [];
    // The API is the validator of record: where it has spoken about a field,
    // its message replaces the local one.
    const api = this.apiIssues();
    const covered = new Set(api.map((i) => i.path));
    const local = localIssues(s, this.kinds()).filter((i) => !covered.has(i.path));
    return mergeIssues(api, local);
  });
  protected readonly issueMap = computed(() => toIssueMap(this.issues()));
  protected readonly validationState = computed<'checking' | 'valid' | 'invalid' | 'unknown'>(
    () => {
      if (this.issues().length) return 'invalid';
      if (this.validation.isLoading()) return 'checking';
      if (this.validation.hasValue()) return this.validation.value().valid ? 'valid' : 'invalid';
      return 'unknown';
    },
  );
  /** The draft is gone (deleted, or a wrong link): a retry cannot bring it back. */
  protected readonly notFound = computed(() => {
    const err = this.draftRes.error();
    return err instanceof ApiError && err.status === 404;
  });
  protected readonly validationHint = computed(() => {
    const err = this.validation.error();
    if (!err) return null;
    return err instanceof ApiError && err.isAuth
      ? t('Sign in again to check the rules on the server. The checks in this page still run.')
      : t('Could not reach the server to check the rules. The checks in this page still run.');
  });

  protected readonly smoke = signal<DraftValidation | null>(null);
  protected readonly checking = signal(false);

  protected readonly describePath = describePath;

  /** Handed to the test and ship panels so they run on the saved draft. */
  protected readonly ensureSaved = (): Promise<boolean> => this.saveAll();

  constructor() {
    // A fresh draft id starts on the build tab (or the linked one) with no
    // stale smoke result.
    effect(() => {
      this.id();
      const start = this.tab();
      this.activeTab.set(start === 'test' || start === 'ship' ? start : 'build');
      this.smoke.set(null);
      this.failed.set(null);
      this.moved.set(false);
    });
    // Edits save on their own (REQ-STRAT-STUDIO-14). A version that could not
    // be saved waits for Retry or the next edit instead of trying forever.
    effect((onCleanup) => {
      if (!this.dirty() || this.saving() || this.moved() || !this.canLab()) return;
      if (this.isCode() && this.paramsError()) return;
      if (this.edits() === this.failed()?.edits) return;
      const timer = setTimeout(() => void this.save(), AUTOSAVE_MS);
      onCleanup(() => clearTimeout(timer));
    });
  }

  protected setHypothesis(hypothesis: string): void {
    const s = this.spec();
    if (s) this.spec.set({ ...s, hypothesis });
  }

  protected setSpec(doc: RuleSpecDoc): void {
    this.spec.set(doc);
  }

  protected applyJson(raw: Record<string, unknown>): void {
    this.spec.set(toDoc(raw));
    this.toasts.info(t('Loaded the JSON into the builder.'));
  }

  protected onDraftChanged(next: Draft): void {
    this.draft.set(next);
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
    if (d.kind === 'code' && this.paramsError()) {
      this.toasts.error(this.paramsError() ?? '', t('Cannot save'));
      return false;
    }
    // Snapshot what is sent: edits typed during the request stay unsaved.
    const sourceSent = this.source();
    const paramsSent = this.paramsText();
    const specSent = JSON.stringify(this.spec());
    const editsSent = this.edits();
    this.saving.set(true);
    try {
      const body = { ...this.content(), base_revision: this.revision() };
      const next = await this.studio.update(d.id, body, true);
      // Another draft opened while this one saved: its page is not touched.
      if (this.draft()?.id !== d.id) return true;
      this.draft.set(next);
      this.revision.set(next.revision ?? 1);
      this.failed.set(null);
      if (d.kind === 'code') {
        this.savedSource.set(sourceSent);
        this.savedParams.set(paramsSent);
      } else {
        this.savedJson.set(specSent);
      }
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
    this.savedJson.set(JSON.stringify(this.spec()));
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
      const next = await this.studio.update(id, { name, base_revision: this.revision() }, true);
      if (this.draft()?.id !== id) return true;
      this.draft.set(next);
      this.revision.set(next.revision ?? 1);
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

  // ---- issues summary --------------------------------------------------------
  /** Focus the control for an issue path, or the closest enclosing one. */
  protected focusIssue(path: string): void {
    const root = this.host.nativeElement;
    let p = path;
    for (;;) {
      const el = root.querySelector<HTMLElement>(`[data-path="${CSS.escape(p)}"]`);
      if (el) {
        const target =
          el.matches('input, select, textarea, button') || el.tabIndex >= 0
            ? el
            : (el.querySelector<HTMLElement>('input, select, textarea, button') ?? el);
        target.scrollIntoView?.({ block: 'center', behavior: 'smooth' });
        target.focus({ preventScroll: true });
        return;
      }
      const cut = Math.max(p.lastIndexOf('.'), p.lastIndexOf('['));
      if (cut <= 0) return;
      p = p.slice(0, cut);
    }
  }

  // ---- leaving ---------------------------------------------------------------
  /** Route guard: save what is pending, and ask only when that fails. */
  async canLeave(): Promise<boolean> {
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
