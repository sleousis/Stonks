import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  resource,
  signal,
} from '@angular/core';

import { LiveService } from '../../api/live.service';
import type {
  LiveRecordView,
  RecordEventView,
  RecordPointView,
  ReturnLineView,
} from '../../api/models';
import { formatPercent } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import type { ChartMark, ChartSeries } from '../../shared/chart/chart-engine';
import { CompareWith, compareLines } from '../../shared/chart/compare-with';
import { TimeSeriesChart } from '../../shared/chart/time-series-chart';
import { DayPipe } from '../../shared/format.pipes';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';
import { GapMonths } from './gap-months';

export type RecordPhrase = LiveRecordView['phrase'];

/** The one phrase in console words (REQ-LEAD-GAP-3). */
export const PHRASE_WORDS: Record<RecordPhrase, string> = {
  on_track: msg('On track'),
  below_test: msg('Below what its test suggested'),
  too_early: msg('Too early to tell'),
};

export function phraseTone(phrase: RecordPhrase): 'positive' | 'warn' | 'neutral' {
  if (phrase === 'on_track') return 'positive';
  if (phrase === 'below_test') return 'warn';
  return 'neutral';
}

type Line = 'live' | 'replay' | 'model' | 'test_low' | 'test_high';

function points(view: readonly RecordPointView[], line: Line): { time: string; value: number }[] {
  const out: { time: string; value: number }[] = [];
  for (const p of view) {
    const v = p[line];
    // a missing value leaves a gap in its line, never a zero
    if (typeof v === 'number') out.push({ time: p.day, value: v - 1 });
  }
  return out;
}

/** The lines an event mark may sit on, first choice first. */
const MARK_HOSTS = ['live', 'replay', 'model'] as const;

/**
 * Each event as a numbered mark on the chart (REQ-LEAD-GAP-6), numbered as
 * the list below it. An event between sessions (a weekend deposit) sits on
 * the next session, one after the last on the last. It goes on the person's
 * own line, or the replay or the test book where that line has no value
 * that session. The events of one session share one mark.
 */
export function eventMarks(
  view: readonly RecordPointView[],
  events: readonly RecordEventView[],
): Map<string, ChartMark[]> {
  const out = new Map<string, ChartMark[]>();
  if (view.length === 0) return out;
  const byKey = new Map<string, ChartMark>();
  events.forEach((e, i) => {
    const point = view.find((p) => p.day >= e.day) ?? view[view.length - 1];
    const host = MARK_HOSTS.find((line) => typeof point[line] === 'number');
    if (!host) return;
    const key = `${host}|${point.day}`;
    const mark = byKey.get(key);
    if (mark) {
      mark.text = `${mark.text}, ${i + 1}`;
      return;
    }
    const added = { time: point.day, text: String(i + 1) };
    byKey.set(key, added);
    out.set(host, [...(out.get(host) ?? []), added]);
  });
  return out;
}

/**
 * The lines of the record chart, all from the same start: the person's own
 * result (brass only for real money, never on paper), the replayed test, the test book and the
 * test's range. Each is told apart by colour, line style and its label in
 * the legend, never by colour alone (REQ-LEAD-GAP-2). Each event is a
 * numbered mark on it.
 */
export function recordSeries(view: LiveRecordView): ChartSeries[] {
  const paper = view.money === 'paper';
  const lines: ChartSeries[] = [
    {
      id: 'live',
      label: t(paper ? msg('Your paper result') : msg('Your real money')),
      kind: 'line',
      color: paper ? 'primary' : 'brass',
      format: 'percent',
      points: points(view.points, 'live'),
    },
    {
      id: 'replay',
      label: t(msg('Replayed test')),
      kind: 'line',
      color: 'primary',
      dashed: true,
      format: 'percent',
      points: points(view.points, 'replay'),
    },
    {
      id: 'model',
      label: t(msg('Test book')),
      kind: 'line',
      color: 'ink',
      format: 'percent',
      points: points(view.points, 'model'),
    },
    {
      id: 'test_high',
      label: t(msg('Test range, high')),
      kind: 'line',
      color: 'muted',
      dashed: true,
      format: 'percent',
      points: points(view.points, 'test_high'),
    },
    {
      id: 'test_low',
      label: t(msg('Test range, low')),
      kind: 'line',
      color: 'muted',
      dashed: true,
      format: 'percent',
      points: points(view.points, 'test_low'),
    },
  ];
  const marks = eventMarks(view.points, view.events);
  return lines
    .filter((s) => s.points.length > 0)
    .map((s) => (marks.has(s.id) ? { ...s, marks: marks.get(s.id) } : s));
}

/**
 * The real-money record of one portfolio, or its paper one until it first
 * trades real money (docs/requirements/lead.md, Gap 1):
 * one chart of the real result next to the replayed test, the model book
 * and the test's range, up to four lines the person adds, the total gap in
 * one sentence and split by cause per month, one phrase by the shared rule,
 * whether it is proof yet, the expectation frozen at the move to real money,
 * and every change, deposit, order by hand and halt with its date and reason.
 */
@Component({
  selector: 'app-live-record-card',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    TimeSeriesChart,
    CompareWith,
    GapMonths,
    StatusPill,
    ErrorState,
    LoadingState,
    TranslatePipe,
    DayPipe,
  ],
  templateUrl: './live-record-card.html',
  styleUrl: './live-record-card.scss',
})
export class LiveRecordCard {
  private readonly live = inject(LiveService);

  readonly portfolioId = input.required<string>();
  /** The portfolio's name, for a page that shows the records of several. */
  readonly bookName = input<string | null>(null);

  protected readonly titleId = computed(() => `record-title-${this.portfolioId()}`);

  protected readonly view = resource({
    params: () => ({ id: this.portfolioId() }),
    loader: ({ params }) => this.live.record(params.id),
  });

  protected readonly phraseWords = PHRASE_WORDS;
  protected readonly tone = phraseTone;
  /** The lines the person added, over the record's own dates (REQ-LEAD-GAP-8). */
  protected readonly compared = signal<readonly ReturnLineView[]>([]);
  protected readonly range = computed(() => {
    if (!this.view.hasValue()) return null;
    const { first_day: start, points } = this.view.value();
    const end = points.at(-1)?.day;
    return start && end && start < end ? { start, end } : null;
  });
  protected readonly series = computed(() =>
    this.view.hasValue()
      ? [...recordSeries(this.view.value()), ...compareLines(this.compared())]
      : [],
  );
  protected readonly paper = computed(
    () => this.view.hasValue() && this.view.value().money === 'paper',
  );
  protected readonly chartLabel = computed(() =>
    this.paper()
      ? t(msg('Your paper result next to its test'))
      : t(msg('Your real money next to its test')),
  );
  protected readonly chartSummary = computed(() =>
    this.view.hasValue() ? this.view.value().gap_sentence : null,
  );

  protected pct(value: number | null | undefined): string {
    return formatPercent(value ?? null, { digits: 1 });
  }
}
