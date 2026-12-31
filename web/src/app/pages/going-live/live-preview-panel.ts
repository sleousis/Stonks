import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  linkedSignal,
  signal,
} from '@angular/core';

import { LiveService } from '../../api/live.service';
import type { LivePreviewView, PreviewOrderView } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { formatDate, formatMoney } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { stageWords } from '../../shared/live-stages';
import { rememberPreview } from './preview-memory';
import { DataTable, TableCell, type TableColumn } from '../../shared/ui/data-table/data-table';
import { PermissionNote } from '../../shared/ui/permission-note';
import { SideTag } from '../../shared/ui/side-tag';
import { ErrorState, LoadingState } from '../../shared/ui/states';

/** What the dry run made of the book, in plain words. */
export function previewOutcome(p: Pick<LivePreviewView, 'status' | 'orders' | 'reason'>): string {
  if (p.status === 'error') {
    return t('The dry run failed: {why}. Fix that, then try again.', {
      why: p.reason ?? t('no reason given'),
    });
  }
  if (!p.orders.length) {
    return p.reason
      ? t('Nothing to send: {why}.', { why: t(p.reason.replaceAll('_', ' ')) })
      : t('Nothing to send.');
  }
  const n = p.orders.length;
  return n === 1 ? t('{n} order would go out.', { n }) : t('{n} orders would go out.', { n });
}

/** The broker's commission for an order, or why it is unknown. */
export function commissionText(o: PreviewOrderView): string {
  if (o.what_if_error) return t('Check failed: {why}', { why: o.what_if_error });
  const w = o.what_if;
  if (!w || w.commission == null) return t('Not given');
  return formatMoney(w.commission, { currency: w.commission_currency ?? null });
}

/**
 * The live dry-run preview (roadmap 19.9): the orders the live book would
 * send now, after every risk rule, live safeguard and account rule, with
 * the broker's own cost and margin check. It never sends an order, so it
 * needs trade rights and no code.
 */
@Component({
  selector: 'app-live-preview-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [DataTable, TableCell, PermissionNote, SideTag, ErrorState, LoadingState, TranslatePipe],
  templateUrl: './live-preview-panel.html',
  styleUrl: './live-preview-panel.scss',
})
export class LivePreviewPanel {
  private readonly live = inject(LiveService);
  private readonly session = inject(SessionService);

  readonly portfolioId = input.required<string>();

  protected readonly canTrade = computed(() => this.session.can('portfolio.trade'));
  protected readonly running = signal(false);
  /** The last dry run, of this portfolio only: another one picked clears it. */
  protected readonly result = linkedSignal<string, LivePreviewView | null>({
    source: () => this.portfolioId(),
    computation: () => null,
  });
  protected readonly failed = signal<unknown>(null);
  protected readonly outcome = previewOutcome;
  protected readonly date = formatDate;
  protected readonly words = stageWords;
  protected readonly money = formatMoney;

  protected readonly dropped = computed(() =>
    (this.result()?.adjustments ?? []).filter((a) => a.adjusted_quantity <= 0),
  );

  protected readonly columns: readonly TableColumn<PreviewOrderView>[] = [
    { key: 'ticker', label: msg('Ticker'), mobile: 'title', priority: 1, hoist: 'never' },
    { key: 'side', label: msg('Side'), mobile: 'inline', priority: 1, hoist: 'never' },
    {
      key: 'notional',
      label: msg('Value'),
      format: 'money',
      help: false,
      mobile: 'figure',
      priority: 1,
      currency: () => this.result()?.account?.currency ?? null,
    },
    { key: 'quantity', label: msg('Quantity'), format: 'quantity' },
    {
      key: 'limit_price',
      label: msg('Price limit'),
      format: 'money',
      help: false,
      currency: () => this.result()?.account?.currency ?? null,
    },
    { key: 'commission', label: msg('Broker fee'), value: commissionText, help: false },
    {
      key: 'margin',
      label: msg('Margin change'),
      value: (o) => o.what_if?.initial_margin_change ?? null,
      format: 'signedMoney',
      currency: () => this.result()?.account?.currency ?? null,
      help: false,
    },
    {
      key: 'rules',
      label: msg('Rules that changed it'),
      format: 'tags',
      tags: (o) => [...new Set(o.adjustments.map((a) => a.rule))],
      value: (o) => [...new Set(o.adjustments.map((a) => a.rule))].join(', ') || t('None'),
      help: false,
    },
  ];
  protected readonly orderKey = (o: PreviewOrderView) => o.client_id;

  async run(): Promise<void> {
    if (this.running() || !this.canTrade()) return;
    this.running.set(true);
    this.failed.set(null);
    try {
      const result = await this.live.preview(this.portfolioId());
      this.result.set(result);
      // The Going live checklist counts a preview that ran as its step done.
      if (result.status !== 'error') rememberPreview(this.portfolioId());
    } catch (err) {
      this.failed.set(err);
    } finally {
      this.running.set(false);
    }
  }
}
