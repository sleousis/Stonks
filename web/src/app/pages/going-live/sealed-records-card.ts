import { DOCUMENT } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  inject,
  input,
  linkedSignal,
  resource,
  signal,
} from '@angular/core';

import type {
  BrokerItemView,
  BrokerMonthView,
  PublicFileView,
  PublicFilesView,
  RecordReportView,
  RecordView,
} from '../../api/models';
import { RecordsService } from '../../api/records.service';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { formatDate, formatNumber, formatPercent } from '../../core/format/format';
import { errorMessage } from '../../core/http/api-error';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { DateTimePipe, DayPipe } from '../../shared/format.pipes';
import { saveFile } from '../../shared/ui/export-button';
import { PermissionNote } from '../../shared/ui/permission-note';
import { ErrorState } from '../../shared/ui/states';
import { type PillTone, StatusPill } from '../../shared/ui/status-pill';
import { monthName } from './gap-months';
import { BLOCKER_WORDS } from './publish-words';

type Decision = RecordReportView['decision'];
/** Where on the card a refused call says why. */
type Place = 'months' | 'stamps' | 'label' | 'public';

/** What a report says by the rule written before the start (REQ-LEAD-PROOF-2). */
export const DECISION_WORDS: Record<Decision, string> = {
  keep: msg('Keep going'),
  watch: msg('Watch it'),
  stop: msg('Stop, says its rule'),
};
const DECISION_TONES: Record<Decision, PillTone> = {
  keep: 'neutral',
  watch: 'warn',
  stop: 'negative',
};

const ITEM_WORDS: Record<BrokerItemView['kind'], string> = {
  fill: msg('Trade'),
  fee: msg('Fee'),
  dividend: msg('Dividend'),
  cash_flow: msg('Deposit or withdrawal'),
};

/** A month against the broker's statement, in one line (REQ-LEAD-SEAL-7). */
export function monthWords(m: BrokerMonthView): string {
  if (m.status === 'checked') return t('Checked against the broker');
  if (m.status === 'waiting') return t('Waiting for a later statement');
  if (m.status === 'no_statement') return t('No statement from the broker');
  return m.differences.length === 1
    ? t('1 item differs from the broker')
    : t('{n} items differ from the broker', { n: m.differences.length });
}

/** One item that differs: what it is and both sides of it. */
export function itemWords(item: BrokerItemView): string {
  const side = (v: number | null) => (v === null ? t('nothing') : formatNumber(v, { digits: 2 }));
  return t('{what}: Stonks has {ours}, the broker has {broker}', {
    what: t(ITEM_WORDS[item.kind]),
    ours: side(item.ours),
    broker: side(item.broker),
  });
}

/** What a report compares, in console words. */
export function reportWords(r: RecordReportView): string {
  const drop = formatPercent(r.worst_drop, { digits: 1 });
  const words =
    r.expected_low === null || r.expected_high === null
      ? t('Worst drop {drop}. Its tests give no range to compare with.', { drop })
      : t('Worst drop {drop}. Its tests gave a range of {low} to {high}.', {
          drop,
          low: formatPercent(r.expected_low, { digits: 1, signed: true }),
          high: formatPercent(r.expected_high, { digits: 1, signed: true }),
        });
  if (r.decision === 'stop') return words;
  const early = r.proof_needed === null || r.proof_sessions < r.proof_needed;
  return early ? `${words} ${t('Too early to tell luck from skill.')}` : words;
}

/** Every report the record will ever get, written or not. */
export function reportRows(
  record: Pick<RecordView, 'reports' | 'reports_after_sessions'>,
): { after: number; report: RecordReportView | null }[] {
  return record.reports_after_sessions.map((after) => ({
    after,
    report: record.reports.find((r) => r.after_sessions === after) ?? null,
  }));
}

/**
 * A public file as a person can read it: its embedded fonts, long lines of
 * letters without meaning, are named and left out. Download gives the exact
 * file.
 */
export function readable(content: string): string {
  return content.replace(/url\(data:font\/[^)]*\)/g, `[${t('font data, left out here')}]`);
}

/**
 * The sealed records of one portfolio (docs/requirements/lead.md, Gap 1):
 * the way to a full year, the four reports fixed when it was declared, the
 * outside timestamps, and publishing it. Publishing shows the exact files
 * first, needs the owner's own second factor and can be taken back
 * (REQ-LEAD-PUB-1). Nothing shows for a portfolio without a record.
 */
@Component({
  selector: 'app-sealed-records-card',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [StatusPill, ErrorState, PermissionNote, TranslatePipe, DayPipe, DateTimePipe],
  templateUrl: './sealed-records-card.html',
  styleUrl: './sealed-records-card.scss',
})
export class SealedRecordsCard {
  private readonly api = inject(RecordsService);
  private readonly confirm = inject(ConfirmService);
  private readonly toast = inject(ToastService);
  private readonly document = inject(DOCUMENT);
  protected readonly session = inject(SessionService);

  readonly portfolioId = input.required<string>();

  protected readonly records = resource({
    params: () => ({ id: this.portfolioId() }),
    loader: ({ params }) => this.api.list(params.id),
  });
  protected readonly shown = linkedSignal<readonly RecordView[]>(() =>
    this.records.hasValue() ? this.records.value() : [],
  );
  /** Asked only when there is a record to publish. */
  protected readonly gate = resource({
    params: () => this.shown().length > 0 || undefined,
    loader: () => this.api.publishing(),
  });

  /** The record a call is running for. */
  protected readonly busy = signal<string | null>(null);
  private readonly labels = signal<Readonly<Record<string, string>>>({});
  private readonly files = signal<{ record: string; view: PublicFilesView } | null>(null);
  private readonly failed = signal<{ record: string; place: Place; text: string } | null>(null);
  /** The person ticked that they looked at the files on screen. */
  protected readonly read = signal(false);

  protected readonly decisionWords = DECISION_WORDS;
  protected readonly decisionTone = DECISION_TONES;
  protected readonly reportRows = reportRows;
  protected readonly reportWords = reportWords;
  protected readonly blockerWords = BLOCKER_WORDS;
  protected readonly readable = readable;
  protected readonly min = Math.min;
  protected readonly monthWords = monthWords;
  protected readonly itemWords = itemWords;

  /** `2027-01` as its first day, for the month's name. */
  protected month(value: string): string {
    return monthName(value);
  }

  protected days(values: readonly string[]): string {
    return values.map((d) => formatDate(d)).join(', ');
  }

  protected rebuilt(r: RecordView): string {
    return r.progress.rebuilt
      .map((s) =>
        t('{session}, rebuilt on {day}', {
          session: formatDate(s.session),
          day: formatDate(s.rebuilt_on),
        }),
      )
      .join('. ');
  }

  protected async notMine(r: RecordView, m: BrokerMonthView, item: BrokerItemView): Promise<void> {
    const go = await this.confirm.confirm({
      title: msg('Is this money from outside this portfolio?'),
      message: itemWords(item),
      points: [
        msg('Say this only for money that is yours outside this portfolio.'),
        msg('Your answer is kept with the record and cannot be taken back.'),
      ],
      confirmLabel: msg('It is not from this portfolio'),
    });
    if (!go) return;
    await this.run(r, 'months', async () =>
      this.replace(await this.api.notMine(r.id, m.month, item.key)),
    );
  }

  protected share(r: RecordView): number {
    return Math.min(100, (r.progress.sessions / r.progress.sessions_needed) * 100);
  }

  /** `value` is a percentage already: 99.4 is 99.4%. */
  protected percent(value: number, digits = 1): string {
    return formatPercent(value / 100, { digits });
  }

  protected matched(r: RecordView): string {
    const pct = r.progress.reconciled_pct;
    return pct === null ? t('No session yet') : this.percent(pct);
  }

  protected signed(value: number | null): string {
    return formatPercent(value, { signed: true });
  }

  protected kilobytes(size: number): string {
    return t('{n} KB', { n: formatNumber(size / 1024, { digits: 1 }) });
  }

  protected labelOf(r: RecordView): string {
    return this.labels()[r.id] ?? r.publication?.label ?? '';
  }

  protected setLabel(r: RecordView, value: string): void {
    this.labels.update((all) => ({ ...all, [r.id]: value }));
    // other words make other files: look again before publishing
    this.drop();
  }

  protected filesOf(r: RecordView): PublicFilesView | null {
    const shown = this.files();
    return shown?.record === r.id ? shown.view : null;
  }

  protected problem(r: RecordView, place: Place): string | null {
    const failed = this.failed();
    return failed?.record === r.id && failed.place === place ? failed.text : null;
  }

  protected save(file: PublicFileView): void {
    const blob = new Blob([file.content], { type: 'application/octet-stream' });
    saveFile(this.document, { blob, filename: file.name });
  }

  protected async look(r: RecordView): Promise<void> {
    const label = this.labelOf(r).trim();
    if (!label) return;
    this.drop();
    await this.run(r, 'label', async () => {
      this.files.set({ record: r.id, view: await this.api.files(r.id, label) });
    });
  }

  protected async toggleStamps(r: RecordView): Promise<void> {
    await this.run(r, 'stamps', async () =>
      this.replace(await this.api.setTimestamps(r.id, !r.timestamps.on)),
    );
    this.gate.reload();
  }

  protected async publish(r: RecordView, files: PublicFilesView): Promise<void> {
    const go = await this.confirm.confirm({
      title: msg('Publish this record?'),
      message: t('Anyone on the internet can read it at {address}', { address: files.address }),
      points: [
        msg('Others can keep a copy for good, also after you withdraw it.'),
        msg('It is updated by itself after each month ends, also when the result is bad.'),
        msg('The page about you lists every record you declared, with stopped and lost ones.'),
        msg('You confirm with your second factor.'),
      ],
      confirmLabel: msg('Publish these files'),
    });
    if (!go) return;
    await this.run(r, 'public', async () => {
      this.replace(
        await this.api.publish(r.id, { label: files.label, files_hash: files.files_hash }),
      );
      this.drop();
      this.toast.success(t('The record is public.'));
    });
  }

  protected async withdraw(r: RecordView): Promise<void> {
    const go = await this.confirm.confirm({
      title: msg('Withdraw this record?'),
      message: msg('Its page then shows only the label, the dates and the word Withdrawn.'),
      points: [msg('Copies others saved stay with them.')],
      confirmLabel: msg('Withdraw it'),
      tone: 'danger',
    });
    if (!go) return;
    await this.run(r, 'public', async () => {
      this.replace(await this.api.withdraw(r.id));
      this.drop();
      this.toast.success(t('The record is withdrawn.'));
    });
  }

  private drop(): void {
    this.files.set(null);
    this.failed.set(null);
    this.read.set(false);
  }

  private replace(next: RecordView): void {
    this.shown.update((all) => all.map((r) => (r.id === next.id ? next : r)));
  }

  private async run(r: RecordView, place: Place, work: () => Promise<unknown>): Promise<void> {
    this.busy.set(r.id);
    this.failed.set(null);
    try {
      await work();
    } catch (err) {
      this.failed.set({ record: r.id, place, text: errorMessage(err) });
    } finally {
      this.busy.set(null);
    }
  }
}
