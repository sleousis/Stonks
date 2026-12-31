import { DestroyRef, computed, effect, inject, resource, signal, untracked } from '@angular/core';

import type { MetricRange, ScreenResult, ScreenSpec } from '../../api/models';
import { ScreenerService } from '../../api/screener.service';
import type { ScreenRange } from './screen-form';

/** How long the form must rest before the ranges are read again. */
const REST_MS = 600;
const NONE: ReadonlyMap<string, ScreenRange> = new Map();

/** What the ranges of the metric filters are read for. */
export interface RangeAsk {
  /** Where to look: the spec without its filters, order and columns. */
  spec: ScreenSpec;
  asOf: string;
  metrics: readonly string[];
}

/** The part of a spec that decides the candidates. */
export function startingRules(spec: ScreenSpec): ScreenSpec {
  const out = { ...spec };
  for (const key of ['filters', 'sort_by', 'descending', 'limit', 'columns'] as const) {
    delete out[key];
  }
  return out;
}

/**
 * The lowest and highest value of each filter's metric among the names the
 * screen starts from (REQ-UNIV-SCR-20), as a hint next to the filter. It
 * waits until the form rests, reads quietly, and shows nothing when the read
 * fails or is too slow: the hint never stands in the way of a run. A run's
 * own ranges fill in what is missing. Make it in an injection context.
 */
export class FilterRanges {
  private readonly api = inject(ScreenerService);
  private readonly settled = signal<RangeAsk | null>(null);
  private readonly found = signal<{ key: string; ranges: ReadonlyMap<string, ScreenRange> }>({
    key: '',
    ranges: NONE,
  });
  /** A failed read leaves no hint, and nothing else reads this. */
  private readonly read = resource({
    params: () => this.settled() ?? undefined,
    loader: async ({ params }) => {
      const key = keyOf(params);
      const known = this.known(key);
      const metrics = params.metrics.filter((m) => !known.has(m));
      if (!metrics.length) return;
      const got = await this.api.ranges({
        spec: params.spec,
        as_of: params.asOf || null,
        metrics: [...metrics],
      });
      this.keep(key, got.ranges, got.base_currency);
    },
  });

  constructor(private readonly ask: () => RangeAsk) {
    let timer: ReturnType<typeof setTimeout> | undefined;
    effect(() => {
      const ask = this.ask();
      untracked(() => {
        clearTimeout(timer);
        if (ask.metrics.length) timer = setTimeout(() => this.settled.set(ask), REST_MS);
      });
    });
    inject(DestroyRef).onDestroy(() => clearTimeout(timer));
  }

  /** The ranges for the form as it is now. */
  readonly now = computed(() => this.known(keyOf(this.ask())));

  /** Keep the ranges a run came with, for the rules it ran on. */
  fromRun(ask: Pick<RangeAsk, 'spec' | 'asOf'>, result: ScreenResult): void {
    this.keep(keyOf(ask), result.metric_ranges ?? [], result.base_currency);
  }

  private known(key: string): ReadonlyMap<string, ScreenRange> {
    const found = this.found();
    return found.key === key ? found.ranges : NONE;
  }

  private keep(key: string, ranges: readonly MetricRange[], currency?: string | null): void {
    const next = new Map(untracked(() => this.known(key)));
    for (const r of ranges) next.set(r.metric, { ...r, currency });
    this.found.set({ key, ranges: next });
  }
}

function keyOf(ask: Pick<RangeAsk, 'spec' | 'asOf'>): string {
  return JSON.stringify([ask.spec, ask.asOf]);
}
