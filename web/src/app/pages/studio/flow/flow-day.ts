import { NgTemplateOutlet } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  computed,
  inject,
  output,
} from '@angular/core';

import type { TraceStep } from '../../../api/models';
import { formatDate, formatNumber } from '../../../core/format/format';
import { t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { FlowEditor } from './flow-editor';
import { reducedMotion } from './flash';
import { FlowLive } from './flow-live';
import { blocksOf, kinds, nameOf, roleOf, say, shortName } from './flow-model';

const W = 640;
const H = 120;
const PAD = 6;
/** The band at the foot that marks the days the buy rule said yes, as on a limit's chart. */
const BAND = 6;

/** Words for what a step said, read before its sentence. */
const SAID: Record<TraceStep['said'], string> = {
  yes: 'Said yes',
  no: 'Said no',
  unknown: 'Did not know',
  value: 'Value',
};

/**
 * The day view and "Why did it buy this?" (REQ-FLOW-TRACE-1 to -5).
 *
 * The price of the stock shown, with every line stopping at the chosen day.
 * "Show what happened next" draws the later prices up to the practice end,
 * for free, and a trade of a test shows them from the start. A slider,
 * the day buttons and the signal buttons move the day. Under it, the
 * decision in one sentence with the real numbers, and the same path as an
 * ordered list of blocks: what the phone and a screen reader get, while
 * the map and the steps light it. Nothing here is a performance figure.
 */
@Component({
  selector: 'app-flow-day',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [NgTemplateOutlet, TranslatePipe],
  templateUrl: './flow-day.html',
  styleUrl: './flow-day.scss',
})
export class FlowDay {
  protected readonly live = inject(FlowLive);
  private readonly editor = inject(FlowEditor);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  /** A block of the path was tapped: open it. */
  readonly opened = output<string>();
  /** The path was lit: the parent shows the map or the steps it is lit on. */
  readonly lit = output<void>();

  /** Come here for the reason: the title takes focus and the view scrolls to it. */
  focus(): void {
    const title = this.host.nativeElement.querySelector<HTMLElement>('#day-title');
    title?.focus({ preventScroll: true });
    title?.scrollIntoView?.({ block: 'start', behavior: reducedMotion() ? 'auto' : 'smooth' });
  }

  protected readonly say = say;
  protected readonly w = W;
  protected readonly h = H;
  protected readonly said = (said: TraceStep['said']) => SAID[said];

  protected readonly answer = this.live.answer;
  protected readonly days = computed(() => this.answer()?.days ?? []);
  /** The slider's days: the days shown, then the days after when shown. */
  protected readonly slideDays = computed(() => [
    // A day of many candles is one stop.
    ...new Set([...this.days(), ...(this.answer()?.later?.days ?? [])]),
  ]);
  protected readonly index = computed(() => {
    const day = this.answer()?.day;
    const days = this.slideDays();
    return day ? Math.max(0, days.indexOf(day)) : days.length - 1;
  });
  protected readonly later = computed(() => this.answer()?.later ?? null);

  /** Every price drawn: up to the day, then after it when shown. */
  private readonly scale = computed(() => {
    const before = (this.answer()?.prices ?? []).filter((v): v is number => v != null);
    const after = (this.later()?.prices ?? []).filter((v): v is number => v != null);
    const all = [...before, ...after];
    if (!all.length) return null;
    const lo = Math.min(...all);
    const hi = Math.max(...all);
    const count = (this.answer()?.prices?.length ?? 0) + (this.later()?.prices.length ?? 0);
    return { lo, hi: hi === lo ? lo + 1 : hi, count: Math.max(2, count) };
  });

  private line(values: readonly (number | null)[], offset: number): string {
    const s = this.scale();
    if (!s) return '';
    const x = (i: number) => ((offset + i) / (s.count - 1)) * W;
    const y = (v: number) => PAD + (1 - (v - s.lo) / (s.hi - s.lo)) * (H - BAND - 2 * PAD);
    return values
      .map((v, i) => (v == null ? null : `${x(i).toFixed(1)},${y(v).toFixed(1)}`))
      .filter((p): p is string => p !== null)
      .join(' ');
  }

  protected readonly before = computed(() => this.line(this.answer()?.prices ?? [], 0));
  protected readonly after = computed(() => {
    const later = this.later();
    const prices = this.answer()?.prices ?? [];
    if (!later?.prices.length) return '';
    // Starts at the day, so the two lines meet.
    return this.line([prices.at(-1) ?? null, ...later.prices], prices.length - 1);
  });
  protected readonly dayX = computed(() => {
    const s = this.scale();
    const n = this.answer()?.prices?.length ?? 0;
    return s && n ? ((n - 1) / (s.count - 1)) * W : W;
  });

  /**
   * The days shown on which the buy rule said yes, or null when there is no
   * chart of it for these days: the days Signal before and Next signal go to.
   */
  private readonly yesDays = computed<number[] | null>(() => {
    const doc = this.editor.document();
    const buy = blocksOf(doc).find((b) => roleOf(doc, b.id) === 'buy');
    const chart = (buy && this.live.byId().get(buy.id)?.chart) || [];
    if (!chart.length || chart.length !== this.days().length) return null;
    return chart.flatMap((said, i) => (said === true ? [i] : []));
  });
  protected readonly band = BAND;
  /** The marks. Days in a row are one bar, so a rule that is often true stays quiet. */
  protected readonly signals = computed(() => {
    const s = this.scale();
    if (!s) return [];
    const day = W / (s.count - 1);
    const mark = Math.max(1, day * 0.75);
    const bars: { from: number; to: number }[] = [];
    for (const i of this.yesDays() ?? []) {
      const last = bars.at(-1);
      if (last && last.to === i - 1) last.to = i;
      else bars.push({ from: i, to: i });
    }
    return bars.map((b) => ({ x: b.from * day - mark / 2, w: (b.to - b.from) * day + mark }));
  });
  /** What the marks are, in words, so they never need a legend. */
  protected readonly marks = computed(() => {
    const yes = this.yesDays();
    if (!yes) return '';
    const days = this.days().length;
    if ((this.editor.document()?.decides?.interval ?? '1d') !== '1d') {
      if (!yes.length) return t('The buy rule said yes on none of these {days} candles.', { days });
      return yes.length === 1
        ? t('Marked: the one candle of {days} the buy rule said yes.', { days })
        : t('Marked: the {n} of {days} candles the buy rule said yes.', { n: yes.length, days });
    }
    if (!yes.length) return t('The buy rule said yes on none of these {days} days.', { days });
    return yes.length === 1
      ? t('Marked: the one day of {days} the buy rule said yes.', { days })
      : t('Marked: the {n} of {days} days the buy rule said yes.', { n: yes.length, days });
  });

  protected readonly first = computed(() => formatDate(this.days()[0] ?? null));
  protected readonly last = computed(() =>
    formatDate(this.later()?.days.at(-1) ?? this.answer()?.day ?? null),
  );
  protected readonly lowWords = computed(() => this.price(this.scale()?.lo));
  protected readonly highWords = computed(() => this.price(this.scale()?.hi));

  /** What the chart shows, for a screen reader. */
  protected readonly chartWords = computed(() => {
    const a = this.answer();
    const prices = a?.prices ?? [];
    const close = prices.at(-1);
    if (!a?.ticker || close == null) return t('No prices to show.');
    const words = t('{ticker} closed at {close} on {day}.', {
      ticker: a.ticker,
      close: this.price(close),
      day: formatDate(a.day ?? null),
    });
    const later = this.later();
    const end = later?.prices.at(-1);
    if (later && end != null) {
      return `${words} ${t('It closed at {close} on {day}, the last day shown.', {
        close: this.price(end),
        day: formatDate(later.days.at(-1) ?? null),
      })}`;
    }
    return words;
  });

  protected readonly trace = this.live.trace;
  /** The path in order. A step of the rules a test ran may be gone from the strategy. */
  protected readonly steps = computed(() => {
    const ids = new Set(blocksOf(this.editor.document()).map((b) => b.id));
    return (this.trace()?.steps ?? []).map((s) => {
      const here = ids.has(s.id);
      return { ...s, here, name: here ? this.blockName(s.id) : say(s.name) };
    });
  });
  /** Whose names the values read while a trade of a test is explained. */
  protected readonly testNames = computed(() => {
    const a = this.answer();
    const all = a?.test_names ?? 0;
    const read = a?.shown ?? 0;
    return all > read
      ? t('The values read {n} of the {all} stocks of the test.', { n: read, all })
      : t('The values read the stocks of the test.');
  });
  protected readonly stopped = computed(() => this.answer()?.stopped_by ?? null);
  protected readonly stoppedName = computed(() => {
    const s = this.stopped();
    return s ? this.blockName(s.id) : '';
  });

  /** The name the map and the steps give the block ("Buy when"). */
  private blockName(id: string): string {
    const doc = this.editor.document();
    const catalogue = this.editor.catalogue();
    const block = blocksOf(doc).find((b) => b.id === id);
    if (!block) return shortName(doc, catalogue, id);
    return nameOf({ block, kind: kinds(catalogue).get(block.kind) ?? null, role: roleOf(doc, id) });
  }

  protected price(value: number | null | undefined): string {
    return value == null ? '' : formatNumber(value);
  }

  protected slide(value: string): void {
    const day = this.slideDays()[Number(value)];
    if (day) this.live.goToDay(day);
  }

  protected sliderWords(): string {
    return formatDate(this.answer()?.day ?? null);
  }

  protected toggleLater(): void {
    this.live.later.update((on) => !on);
  }

  protected toggleWhy(): void {
    this.live.why.update((on) => !on);
    if (this.live.why()) this.lit.emit();
  }
}
