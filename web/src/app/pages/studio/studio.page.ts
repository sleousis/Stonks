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
  resource,
  signal,
} from '@angular/core';
import { Router, RouterLink } from '@angular/router';

import type { Draft, DraftCreate } from '../../api/models';
import { StudioService } from '../../api/studio.service';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { ApiError } from '../../core/http/api-error';
import { ToastService } from '../../core/notify/toast.service';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { AgoPipe } from '../../shared/format.pipes';
import { BusyButton } from '../../shared/ui/busy-button';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { PageHeader } from '../../shared/ui/page-header';
import { PermissionNote } from '../../shared/ui/permission-note';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';
import { say } from './flow/flow-model';
import { blankSpec } from './rule-spec';

const PAGE_SIZE = 100;
const BLANK = 'blank';
const CODE = 'code';

export const CODE_STARTER = `from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

from stonks.core.params import ParameterSpec
from stonks.core.types import Order, Portfolio
from stonks.strategies.base import BaseStrategy


class MyStrategy(BaseStrategy):
    id = "my_strategy"
    # Why it should work: what edge it uses and who pays for it. A lab run needs it.
    hypothesis = ""

    @classmethod
    def parameter_spec(cls):
        return [
            ParameterSpec(
                name="ticker",
                kind="categorical",
                default="AAPL.US",
                bounds=None,
                tunable=False,
                description="Ticker to hold.",
            ),
        ]

    def estimate_return(self, ticker: str, as_of: date, lake: Any) -> float | None:
        return 1.0 if ticker == self.params["ticker"] else None

    def decide(
        self,
        my_picks: Sequence[tuple[float, str]],
        portfolio: Portfolio,
        prices: Mapping[str, float],
        as_of: date,
    ) -> list[Order]:
        return []
`;

/** The largest file the server reads. */
const MAX_FILE_BYTES = 512 * 1024;

/** The JSON object in a file, or null when it holds none. */
async function readJson(file: Blob): Promise<Record<string, unknown> | null> {
  try {
    const value: unknown = JSON.parse(await file.text());
    return typeof value === 'object' && value !== null && !Array.isArray(value)
      ? (value as Record<string, unknown>)
      : null;
  } catch {
    return null;
  }
}

/** Starting points offered when creating a draft. */
interface StartOption {
  id: string;
  title: string;
  description: string;
  /** When the idea fails, for a template. */
  fails?: string;
}

/**
 * Strategy Studio landing page: the drafts list, and creating a draft from a
 * template, a blank rule set or (when the operator allows it) Python code.
 */
@Component({
  selector: 'app-studio-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BusyButton,
    GuardedSection,
    RouterLink,
    PageHeader,
    PermissionNote,
    StatusPill,
    LoadingState,
    EmptyState,
    ErrorState,
    AgoPipe,
    TranslatePipe,
  ],
  templateUrl: './studio.page.html',
  styleUrl: './studio.page.scss',
})
export class StudioPage {
  private readonly studio = inject(StudioService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);
  private readonly router = inject(Router);
  private readonly session = inject(SessionService);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly injector = inject(Injector);

  /** Creating, renaming and deleting drafts need `lab.run`. */
  protected readonly canLab = computed(() => this.session.can('lab.run'));
  /** Query param `?step=new` ("New strategy" on the Strategies page) opens the template picker. */
  readonly step = input<string | undefined>(undefined);

  /** The first visit is asked about once per page. */
  private visitAsked = false;

  constructor() {
    effect(() => {
      if (this.step() === 'new' && this.canLab()) this.openCreate();
    });
    // A first visit opens a template as a private draft, never a blank page
    // (REQ-FLOW-START-1). Asking to start something new skips it.
    effect(() => {
      if (this.visitAsked || !this.canLab() || this.step() === 'new') return;
      this.visitAsked = true;
      this.studio
        .firstVisit()
        .then((visit) => {
          if (visit.draft_id) {
            void this.router.navigate(['/studio', visit.draft_id], {
              queryParams: { first: '1' },
              replaceUrl: true,
            });
          }
        })
        .catch(() => undefined);
    });
  }

  protected readonly drafts = resource({
    loader: () => this.studio.drafts({ limit: PAGE_SIZE }),
  });
  protected readonly templates = resource({ loader: () => this.studio.templates() });
  /** The standfirst, from the drafts: "4 drafts, 1 on trial." */
  protected readonly standfirst = computed(() => {
    if (!this.drafts.hasValue())
      return t('Build a strategy from rules, test it, then put it on trial.');
    const items = this.drafts.value().items;
    const total = this.drafts.value().total;
    if (!total) return t('Build a strategy from rules, test it, then put it on trial.');
    const onTrial = items.filter((d) => d.status === 'registered').length;
    if (total === 1)
      return onTrial
        ? t('1 draft, {onTrial} on trial. Open one to edit and test it.', { onTrial })
        : t('1 draft. Open one to edit and test it.');
    return onTrial
      ? t('{n} drafts, {onTrial} on trial. Open one to edit and test it.', { n: total, onTrial })
      : t('{n} drafts. Open one to edit and test it.', { n: total });
  });
  protected readonly capabilities = resource({ loader: () => this.studio.capabilities() });

  // ---- create ----------------------------------------------------------------
  protected readonly creating = signal(false);
  protected readonly createBusy = signal(false);
  protected readonly newName = signal('');
  protected readonly start = signal<string>(BLANK);
  protected readonly nameTouched = signal(false);
  /** Set when the API refused a code draft (403), e.g. a server without the capabilities route. */
  protected readonly codeRefused = signal<string | null>(null);

  protected readonly codeDisabled = computed(() => {
    if (this.codeRefused()) return true;
    if (this.capabilities.hasValue()) return !this.capabilities.value().code_strategies;
    if (!this.drafts.hasValue()) return false;
    return this.drafts.value().items.some((d) => d.kind === 'code' && d.source_code === null);
  });

  protected readonly options = computed<StartOption[]>(() => {
    const templates = this.templates.hasValue() ? this.templates.value() : [];
    return [
      {
        id: BLANK,
        title: t('Blank rules'),
        description: t(
          'Buys when the price closes above its 50 day average. Change it from there.',
        ),
      },
      ...templates.map((tpl) => ({
        id: `t:${tpl.id}`,
        title: say(tpl.name) || tpl.title,
        description: say(tpl.idea) || tpl.description,
        fails: say(tpl.fails),
      })),
      // Python code only on a server that allows it (NB-08): hidden otherwise.
      ...(this.codeDisabled()
        ? []
        : [
            {
              id: CODE,
              title: t('Python code'),
              description: t('A strategy written in Python.'),
            },
          ]),
    ];
  });

  protected readonly nameError = computed(() =>
    this.nameTouched() && !this.newName().trim() ? t('Give the draft a name.') : null,
  );

  /** Up to five starting points for the empty page: blank rules, then templates. */
  protected readonly starters = computed(() =>
    this.options()
      .filter((o) => o.id !== CODE)
      .slice(0, 5),
  );

  /** Opens the new draft form with this starting point picked. */
  protected startFrom(option: StartOption): void {
    this.openCreate();
    this.pick(option);
  }

  protected openCreate(): void {
    if (!this.canLab()) return;
    this.creating.set(true);
    this.nameTouched.set(false);
  }

  protected pick(option: StartOption): void {
    this.start.set(option.id);
    if (!this.newName().trim() && option.id !== BLANK && option.id !== CODE) {
      this.newName.set(option.title);
    }
  }

  /** The create request for the chosen starting point. */
  buildCreate(): DraftCreate {
    const name = this.newName().trim();
    const choice = this.start();
    if (choice === CODE) return { name, kind: 'code', source_code: CODE_STARTER, spec: {} };
    if (choice.startsWith('t:')) {
      const tpl = this.templates.hasValue()
        ? this.templates.value().find((x) => `t:${x.id}` === choice)
        : undefined;
      if (tpl) return { name, kind: 'rule', spec: { ...tpl.spec, name } };
    }
    return { name, kind: 'rule', spec: blankSpec(name) as Record<string, unknown> };
  }

  async create(): Promise<void> {
    this.nameTouched.set(true);
    if (!this.newName().trim() || this.createBusy() || !this.canLab()) return;
    this.createBusy.set(true);
    try {
      const draft = await this.studio.create(this.buildCreate());
      this.toasts.success(t('Created {name}.', { name: draft.name }));
      this.creating.set(false);
      this.newName.set('');
      await this.router.navigate(['/studio', draft.id]);
    } catch (e) {
      if (e instanceof ApiError && e.status === 403) this.codeRefused.set(e.message);
    } finally {
      this.createBusy.set(false);
    }
  }

  // ---- a strategy as a file (REQ-FLOW-SHARE-1) ----------------------------------
  protected readonly importing = signal(false);
  protected readonly importError = signal<string | null>(null);

  /** Read a strategy file and open it as a new draft. The server checks what it holds. */
  async importFile(input: Pick<HTMLInputElement, 'files' | 'value'>): Promise<void> {
    const file = input.files?.[0];
    if (!file || this.importing() || !this.canLab()) return;
    this.importing.set(true);
    this.importError.set(null);
    try {
      if (file.size > MAX_FILE_BYTES) {
        this.importError.set(t('This file is too big to be a strategy.'));
        return;
      }
      const content = await readJson(file);
      if (!content) {
        this.importError.set(t('This is not a strategy file from Stonks.'));
        return;
      }
      const draft = await this.studio.import(content);
      const lists = draft.missing_lists.length;
      this.toasts.success(
        lists
          ? t('Opened {name} as a new draft. Choose its stocks, because its list was private.', {
              name: draft.name,
            })
          : t('Opened {name} as a new draft.', { name: draft.name }),
      );
      await this.router.navigate(['/studio', draft.draft_id]);
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      input.value = ''; // the same file can be picked again
      this.importing.set(false);
    }
  }

  // ---- rename / delete -------------------------------------------------------
  protected readonly renamingId = signal<string | null>(null);
  protected readonly renameText = signal('');

  protected startRename(d: Draft): void {
    if (!this.canLab()) return;
    this.renamingId.set(d.id);
    this.renameText.set(d.name);
    this.focusAfterRender(`#rename-${CSS.escape(d.id)}`);
  }

  /** Close the rename form and give focus back to that draft's Rename button. */
  protected cancelRename(): void {
    const id = this.renamingId();
    this.renamingId.set(null);
    if (id) this.focusAfterRender(`[data-rename-for="${CSS.escape(id)}"]`);
  }

  private focusAfterRender(selector: string): void {
    afterNextRender(() => this.host.nativeElement.querySelector<HTMLElement>(selector)?.focus(), {
      injector: this.injector,
    });
  }

  async rename(d: Draft): Promise<void> {
    const name = this.renameText().trim();
    if (!name) return;
    if (name === d.name) {
      this.cancelRename();
      return;
    }
    try {
      await this.studio.update(d.id, { name });
      this.toasts.success(t('Renamed to {name}.', { name }));
      this.cancelRename();
      this.drafts.reload();
    } catch {
      // The error interceptor already showed the API's message.
    }
  }

  // ---- duplicate (REQ-STRAT-STUDIO-19) -----------------------------------------
  protected readonly copyingId = signal<string | null>(null);

  /** Copy a draft as "Copy of ..." and open the copy. */
  async duplicate(d: Draft): Promise<void> {
    if (!this.canLab() || this.copyingId()) return;
    this.copyingId.set(d.id);
    try {
      const copy = await this.studio.duplicate(d.id);
      this.toasts.success(t('Made {name}.', { name: copy.name }));
      await this.router.navigate(['/studio', copy.id]);
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.copyingId.set(null);
    }
  }

  protected readonly deletingId = signal<string | null>(null);

  async remove(d: Draft): Promise<void> {
    if (!this.canLab()) return;
    const ok = await this.confirm.confirm({
      title: t('Delete {name}?', { name: d.name }),
      message:
        d.status === 'registered'
          ? t('The draft is removed. The strategy made from it stays in Strategies as {name}.', {
              name: d.name,
            })
          : t('The draft and its rules are removed. This cannot be undone.'),
      confirmLabel: t('Delete'),
      tone: 'danger',
    });
    if (!ok) return;
    this.deletingId.set(d.id);
    try {
      await this.studio.delete(d.id);
      this.toasts.success(t('Deleted {name}.', { name: d.name }));
      this.drafts.reload();
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.deletingId.set(null);
    }
  }

  protected summary(d: Draft): string {
    if (d.kind === 'code') return t('Python code');
    const spec = d.spec as { indicators?: unknown[]; universe?: { asset_classes?: string[] } };
    const n = Array.isArray(spec.indicators) ? spec.indicators.length : 0;
    const classes = spec.universe?.asset_classes?.join(', ') || 'equity';
    return n === 1
      ? t('1 indicator · {classes}', { classes })
      : t('{n} indicators · {classes}', { n, classes });
  }
}
