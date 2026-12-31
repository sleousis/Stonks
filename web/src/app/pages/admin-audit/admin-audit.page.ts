import { DOCUMENT } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  resource,
  signal,
} from '@angular/core';
import { NonNullableFormBuilder, ReactiveFormsModule } from '@angular/forms';

import { queryPage } from '../../core/router/url-state';
import { type AuditFilters, AuditService } from '../../api/audit.service';
import type { AuditEntryView } from '../../api/models';
import { UsersService } from '../../api/users.service';
import { ApiError } from '../../core/http/api-error';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { DataTable, type TableColumn, TableCell } from '../../shared/ui/data-table/data-table';
import { keepLatest } from '../../shared/ui/data-table/keep-latest';
import { saveFile } from '../../shared/ui/export-button';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { PageHeader } from '../../shared/ui/page-header';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';

export const AUDIT_PAGE = 50;

/** "Ann", "service: scheduler", or the raw actor. */
export function actorLabel(row: Pick<AuditEntryView, 'actor' | 'actor_name'>): string {
  if (row.actor_name) return row.actor_name;
  if (row.actor.startsWith('service:')) return `service: ${row.actor.slice(8)}`;
  return row.actor;
}

/** How the person came in, in words (REQ-API-AUTH-15). */
const CREDENTIALS: Record<string, string> = {
  session: msg('Console sign-in'),
  token: msg('API token'),
  legacy: msg('Shared API token'),
  assistant: msg('Assistant'),
  telegram: 'Telegram',
  cli: msg('On the server'),
};

/** "API token tok_1a2b": the id tells two tokens of one person apart. */
export function credentialLabel(
  row: Pick<AuditEntryView, 'credential_kind' | 'credential_id'>,
): string {
  const kind = row.credential_kind;
  if (!kind) return '';
  const label = t(CREDENTIALS[kind] ?? kind);
  return kind === 'token' && row.credential_id ? `${label} ${row.credential_id}` : label;
}

/** Internal ids never show on a page (vocabulary: Error titles); the CSV keeps them. */
const ID = /\b(?:sub|pf|tk)_[0-9a-f]{6,}\b/g;

/** "user Ann", "portfolio Growth", or the kind alone: names, never internal ids. */
export function objectLabel(
  row: Pick<AuditEntryView, 'target_kind' | 'target_id' | 'target_name'>,
): string {
  if (row.target_name) return `${row.target_kind} ${row.target_name}`;
  if (row.target_id && !row.target_id.match(ID)) return `${row.target_kind} ${row.target_id}`;
  return row.target_kind;
}

/** The server's note on another person's order, ticket or journal row. */
const HIDDEN = /^\{"hidden": /;

/**
 * The details JSON, without the braces of an empty object. A portfolio's id
 * reads as its name, any other internal id as "…". What another person
 * traded or wrote stays theirs, and the row says so.
 */
export function detailsLabel(
  row: Pick<AuditEntryView, 'details' | 'portfolio_id' | 'portfolio_name'>,
): string {
  if (row.details === '{}') return '';
  if (HIDDEN.test(row.details)) return t('Only the owner reads the details.');
  return row.details.replace(ID, (id) =>
    id === row.portfolio_id && row.portfolio_name ? row.portfolio_name : '…',
  );
}

/** The action groups offered as `auth.`, `subscription.`: every prefix in the facets. */
export function actionGroups(actions: readonly string[]): string[] {
  const groups = new Set<string>();
  for (const a of actions) {
    const dot = a.indexOf('.');
    if (dot > 0) groups.add(a.slice(0, dot + 1));
  }
  return [...groups].sort();
}

/**
 * System, Audit log (REQ-UX-AUDIT-2, P41): every recorded action, newest
 * first. Filter by person, action, object and dates, then export the same
 * rows as CSV. Admins only. Read only: the log can never be edited.
 */
@Component({
  selector: 'app-admin-audit-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    GuardedSection,
    ReactiveFormsModule,
    PageHeader,
    DataTable,
    TableCell,
    EmptyState,
    ErrorState,
    LoadingState,
    TranslatePipe,
  ],
  templateUrl: './admin-audit.page.html',
  styleUrl: './admin-audit.page.scss',
})
export class AdminAuditPage {
  private readonly api = inject(AuditService);
  private readonly users = inject(UsersService);
  private readonly toasts = inject(ToastService);
  private readonly doc = inject(DOCUMENT);
  private readonly fb = inject(NonNullableFormBuilder);

  protected readonly pageSize = AUDIT_PAGE;
  protected readonly form = this.fb.group({
    userId: '',
    action: '',
    targetKind: '',
    targetId: '',
    since: '',
    until: '',
  });

  /** The filters in force: the form's values when Apply was pressed. */
  protected readonly filters = signal<AuditFilters>({});
  protected readonly offset = queryPage('page', AUDIT_PAGE);

  protected readonly rows = resource({
    params: () => ({ filters: this.filters(), offset: this.offset() }),
    loader: ({ params }) => this.api.page(params.filters, AUDIT_PAGE, params.offset),
  });
  protected readonly current = keepLatest(this.rows);
  protected readonly facets = resource({ loader: () => this.api.facets() });
  protected readonly people = resource({ loader: () => this.users.list() });
  protected readonly groups = computed(() =>
    this.facets.hasValue() ? actionGroups(this.facets.value().actions) : [],
  );
  protected readonly filtered = computed(() => Object.values(this.filters()).some((v) => !!v));
  protected readonly standfirst = computed(() => {
    const page = this.current();
    if (!page) return t('Every recorded action: who did what, to which object, and when.');
    const n = page.total;
    const rows = n === 1 ? t('1 action') : t('{n} actions', { n: n.toLocaleString('en-US') });
    return this.filtered()
      ? t('{rows} match the filters.', { rows })
      : t('{rows} recorded. Newest first.', { rows });
  });
  protected readonly exporting = signal(false);

  protected readonly columns: readonly TableColumn<AuditEntryView>[] = [
    { key: 'created_at', label: msg('When'), format: 'datetime', sortable: false, mobile: 'title' },
    {
      key: 'actor',
      label: msg('Person'),
      value: actorLabel,
      sortable: false,
      mobile: 'inline',
      help: false,
    },
    { key: 'action', label: msg('Action'), sortable: false, mobile: 'show', help: false },
    {
      key: 'target',
      label: msg('Object'),
      value: objectLabel,
      sortable: false,
      mobile: 'show',
      help: false,
    },
    {
      key: 'credential',
      label: msg('Signed in with'),
      value: credentialLabel,
      sortable: false,
      mobile: 'show',
      help: false,
    },
    { key: 'ip', label: 'IP', sortable: false, mobile: 'hide', help: false },
    {
      key: 'details',
      label: msg('Details'),
      value: detailsLabel,
      sortable: false,
      wrap: true,
      mobile: 'show',
      help: false,
    },
  ];
  protected readonly rowKey = (r: AuditEntryView) => String(r.id);
  protected readonly detailsLabel = detailsLabel;

  protected apply(): void {
    const v = this.form.getRawValue();
    this.filters.set({
      userId: v.userId || null,
      action: v.action || null,
      targetKind: v.targetKind || null,
      targetId: v.targetId.trim() || null,
      since: v.since || null,
      until: v.until || null,
    });
    this.offset.set(0);
  }

  protected clear(): void {
    this.form.reset();
    this.apply();
  }

  protected async exportCsv(): Promise<void> {
    this.exporting.set(true);
    try {
      saveFile(this.doc, await this.api.exportCsv(this.filters()));
    } catch (err) {
      const message =
        err instanceof ApiError ? err.message : t('The file could not be made. Try again.');
      this.toasts.error(message, t('Download failed'));
    } finally {
      this.exporting.set(false);
    }
  }
}
