import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  resource,
  signal,
} from '@angular/core';
import { Router, RouterLink } from '@angular/router';

import type { IndexHistoryImport, UniverseView } from '../../api/models';
import { UniversesService } from '../../api/universes.service';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { ToastService } from '../../core/notify/toast.service';
import { formatDate, formatDateTime, formatNumber, formatTime } from '../../core/format/format';
import { FirstView } from '../../shared/first-view';
import { DateTimePipe, NumPipe } from '../../shared/format.pipes';
import { BusyButton } from '../../shared/ui/busy-button';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { StatTile } from '../../shared/ui/stat-tile';
import { DataTable, TableCell, type TableColumn } from '../../shared/ui/data-table/data-table';
import { PageHeader } from '../../shared/ui/page-header';
import { PermissionNote } from '../../shared/ui/permission-note';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { SymbolChanges } from './symbol-changes';
import { UniverseEditor } from './universe-editor';
import { KIND_LABEL, isStale, readFileText } from './universe-form';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

type KindFilter = 'all' | UniverseView['kind'];

/**
 * Stored universes: the list with kind, member count and last refresh
 * (marked when the definition changed since), the create form
 * (`<app-universe-editor>`) and the index history import.
 */
@Component({
  selector: 'app-universes-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BusyButton,
    FirstView,
    GuardedSection,
    TranslatePipe,
    StatTile,
    PageHeader,
    DataTable,
    TableCell,
    LoadingState,
    EmptyState,
    ErrorState,
    RouterLink,
    DateTimePipe,
    NumPipe,
    PermissionNote,
    UniverseEditor,
    SymbolChanges,
  ],
  templateUrl: './universes.page.html',
  styleUrl: './universes.page.scss',
})
export class UniversesPage {
  private readonly api = inject(UniversesService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);
  private readonly router = inject(Router);
  private readonly session = inject(SessionService);

  /** Creating universes and importing index history (lab work). */
  protected readonly canEdit = computed(() => this.session.can('lab.run'));
  protected readonly adminTools = msg('Index history and symbol changes');
  /** Admins see the Advanced parts: index history and the definition as JSON. */
  protected readonly isAdmin = computed(() => this.session.can('operations.run'));

  protected readonly universes = resource({ loader: () => this.api.list() });
  /** The Symbol changes section is open (its list loads then). */
  protected readonly symbolsOpen = signal(false);

  protected readonly universeKey = (u: UniverseView) => u.id;

  protected readonly columns: TableColumn<UniverseView>[] = [
    { key: 'name', label: msg('Universe'), value: (u) => u.name || u.id, mobile: 'title' },
    { key: 'kind', label: msg('Kind'), value: (u) => t(KIND_LABEL[u.kind]), mobile: 'inline' },
    { key: 'member_count', label: msg('Members'), format: 'integer', mobile: 'figure' },
    { key: 'refreshed_at', label: msg('Last refresh'), format: 'ago' },
    // The id, sortable (as before the redesign), only where it says
    // something the name does not; a column of repeats drops away.
    {
      key: 'id',
      label: msg('Id'),
      value: (u) => (u.name && u.name !== u.id ? u.id : null),
      mobile: 'hide',
      help: false,
    },
  ];

  protected readonly kindLabel = KIND_LABEL;
  protected readonly kindFilter = signal<KindFilter>('all');
  protected readonly kinds = computed(() => {
    const rows = this.universes.hasValue() ? this.universes.value() : [];
    const count = (k: KindFilter) =>
      k === 'all' ? rows.length : rows.filter((u) => u.kind === k).length;
    return (['all', 'list', 'exchange', 'rule', 'index'] as const).map((k) => ({
      value: k,
      label: k === 'all' ? t('All') : t(KIND_LABEL[k]),
      count: count(k),
    }));
  });
  protected readonly shown = computed(() => {
    const rows = this.universes.hasValue() ? this.universes.value() : [];
    const k = this.kindFilter();
    return k === 'all' ? rows : rows.filter((u) => u.kind === k);
  });

  /** The summary strip: how many, how many members, how many behind, the last refresh. */
  protected readonly summary = computed(() => {
    const rows = this.universes.hasValue() ? this.universes.value() : [];
    const members = rows.reduce((n, u) => n + (u.member_count ?? 0), 0);
    const behind = rows.filter(
      (u) => isStale(u) || !u.refreshed_at || !!u.refresh_failed_at || !!u.stale,
    ).length;
    const last = rows
      .map((u) => u.refreshed_at)
      .filter((d): d is string => !!d)
      .sort()
      .at(-1);
    return {
      count: rows.length,
      members,
      behind,
      // The day is the figure, the time stands under it: together they are cut off on a phone.
      last: last ? formatDate(last) : t('Never'),
      lastTime: last ? formatTime(last) : null,
    };
  });

  /** "5 universes with 1,240 members. 1 needs a refresh." */
  protected readonly standfirst = computed(() => {
    if (!this.universes.hasValue()) {
      return t('Ticker lists a strategy may trade or be tested on, with every past member kept.');
    }
    const s = this.summary();
    if (!s.count)
      return t('Save the tickers a strategy may trade or be tested on. Past members stay in.');
    const members = formatNumber(s.members);
    const head =
      s.count === 1
        ? t('{n} universe with {members} members.', { n: s.count, members })
        : t('{n} universes with {members} members.', { n: s.count, members });
    if (!s.behind) return `${head} ${t('All are up to date.')}`;
    return `${head} ${s.behind === 1 ? t('{n} needs a refresh.', { n: s.behind }) : t('{n} need a refresh.', { n: s.behind })}`;
  });

  // ---- create -------------------------------------------------------------
  protected readonly creating = signal(false);
  /** The kind the create form starts as, from the empty page's first steps. */
  protected readonly startKind = signal<UniverseView['kind'] | null>(null);

  /** The New universe button: a plain form, not the kind a first step picked. */
  protected toggleCreate(): void {
    this.startKind.set(null);
    this.creating.set(!this.creating());
  }

  /** Open the create form as `kind` (a screen is a rule, an index is an index). */
  protected startAs(kind: UniverseView['kind']): void {
    this.startKind.set(kind);
    this.creating.set(true);
  }

  /** The definition changed after the last refresh: the members are behind. */
  protected readonly stale = isStale;

  /** A list fills its members at once; other kinds wait for a Refresh. */
  async created(u: UniverseView): Promise<void> {
    const name = u.name || u.id;
    this.creating.set(false);
    this.universes.reload();
    if (u.kind === 'list') {
      this.toasts.success(t('Created {name}. Filling its members now.', { name }));
      await this.router.navigate(['/universes', u.id], { queryParams: { fill: 1 } });
    } else {
      this.toasts.success(t('Created {name}. Refresh it to fill its members.', { name }));
      await this.router.navigate(['/universes', u.id]);
    }
  }

  // ---- index history ------------------------------------------------------
  protected readonly indexId = signal('');
  protected readonly indexFormat = signal<IndexHistoryImport['format']>('csv');
  protected readonly indexContent = signal('');
  protected readonly indexFile = signal<string | null>(null);
  protected readonly indexSubmitted = signal(false);
  protected readonly importing = signal(false);
  protected readonly indexErrors = computed(() => ({
    id: this.indexId().trim() ? null : t('Enter the index id, like sp500.'),
    content: this.indexContent().trim() ? null : t('Choose a file or paste the history.'),
  }));

  protected async pickIndexFile(input: HTMLInputElement): Promise<void> {
    const file = input.files?.[0];
    if (!file) return;
    this.indexFile.set(file.name);
    if (file.name.toLowerCase().endsWith('.json')) this.indexFormat.set('json');
    this.indexContent.set(await readFileText(file));
  }

  async importHistory(): Promise<void> {
    this.indexSubmitted.set(true);
    const errs = this.indexErrors();
    if (!this.canEdit() || errs.id || errs.content || this.importing()) return;
    const indexId = this.indexId().trim();
    const ok = await this.confirm.confirm({
      title: t('Import history for {id}?', { id: indexId }),
      message: t(
        'Stores the member snapshot and dated changes for this index. Refresh its universes after.',
      ),
      confirmLabel: t('Import history'),
    });
    if (!ok) return;
    this.importing.set(true);
    try {
      const view = await this.api.importIndexHistory({
        index_id: indexId,
        format: this.indexFormat(),
        content: this.indexContent(),
      });
      this.toasts.success(
        t('Imported {members} members and {changes} changes for {id}.', {
          members: view.constituents,
          changes: view.changes,
          id: view.index_id,
        }),
      );
      this.indexContent.set('');
      this.indexFile.set(null);
      this.indexSubmitted.set(false);
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.importing.set(false);
    }
  }
}
