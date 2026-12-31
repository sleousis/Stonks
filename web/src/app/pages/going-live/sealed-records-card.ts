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
  PublicFileView,
  PublicFilesView,
  RecordReportView,
  RecordView,
} from '../../api/models';
import { RecordsService } from '../../api/records.service';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { formatNumber, formatPercent } from '../../core/format/format';
import { errorMessage } from '../../core/http/api-error';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { DateTimePipe, DayPipe } from '../../shared/format.pipes';
import { BusyButton } from '../../shared/ui/busy-button';
import { saveFile } from '../../shared/ui/export-button';
import { PermissionNote } from '../../shared/ui/permission-note';
import { ErrorState } from '../../shared/ui/states';
import { type PillTone, StatusPill } from '../../shared/ui/status-pill';
import { BLOCKER_WORDS } from './publish-words';

type Decision = RecordReportView['decision'];
/** Where on the card a refused call says why. */
type Place = 'stamps' | 'label' | 'public';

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
  imports: [
    BusyButton,
    StatusPill,
    ErrorState,
    PermissionNote,
    TranslatePipe,
    DayPipe,
    DateTimePipe,
  ],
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
        msg('Later sessions become public only when you publish again.'),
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
