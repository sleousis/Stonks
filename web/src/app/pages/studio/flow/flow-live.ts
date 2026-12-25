import { DestroyRef, Injectable, computed, effect, inject, signal, untracked } from '@angular/core';

import type { BlockValue, FlowTrace, FlowValues, FlowValuesRequest } from '../../../api/models';
import { JobsApiService } from '../../../api/jobs-api.service';
import { StudioService } from '../../../api/studio.service';
import { ApiError, errorMessage } from '../../../core/http/api-error';
import { t } from '../../../core/i18n/translate';
import { FlowEditor } from './flow-editor';
import { say } from './flow-model';

/** A change waits this long for the next one before the values are asked for. */
export const SETTLE_MS = 250;
/**
 * A move to another day waits only this long: long enough to make one
 * question of a held arrow key, short enough that the step shows its values
 * within 300 ms (REQ-FLOW-TRACE-4).
 */
export const STEP_SETTLE_MS = 60;
/** How long to wait before asking again when the server is busy. */
export const WAIT_AGAIN_MS = 1500;
/** How often a Fetch data job is checked until it ends. */
export const FETCH_POLL_MS = 2000;
/** Failed checks in a row before a job counts as lost: about a minute. */
const FETCH_LOST_POLLS = 30;
/** Names a person may add to the values, as the server allows. */
export const OWN_NAMES = 5;
/** How long a saved change waits for its values before it is said alone. */
export const SAY_ALONE_MS = 4000;

/** What a block says, to tell whether it changed between two answers. */
function said(v: BlockValue): string {
  return JSON.stringify([v.current ?? null, v.reason ?? null, v.count?.yes ?? null, !!v.not_used]);
}

/** The ISO day `n` calendar days after `day`. */
function addDays(day: string, n: number): string {
  const d = new Date(`${day}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
}

/** The next weekday after `day`: a weekend has no candles. */
function nextWeekday(day: string): string {
  let next = addDays(day, 1);
  while ([0, 6].includes(new Date(`${next}T00:00:00Z`).getUTCDay())) next = addDays(next, 1);
  return next;
}

export type LiveState = 'idle' | 'updating' | 'waiting' | 'failed' | 'ready';

/** A trade of a test to explain: "Why did it buy this?" (REQ-FLOW-TRACE-2). */
export interface TradeToExplain {
  /** The backtest job the trade came from. */
  test: string;
  /** Null asks for the test's first name, as for a test with no trades. */
  ticker: string | null;
  /** When the trade filled, as the test lists it; null shows the practice end. */
  bought: string | null;
}

/**
 * Block values as you edit (REQ-FLOW-LIVE-1): what every block says for one
 * stock up to one day, from the server's preview worker (decision FLOW12).
 *
 * Each change of the flow, the stock, the day or the names asks again once
 * the edits settle. Only the newest answer is ever shown: an older one that
 * arrives late is dropped by its number (REQ-FLOW-LIVE-6). While a newer one
 * is on its way the values stay on screen, greyed, with the reason
 * (REQ-FLOW-LIVE-2). A busy server answers "waiting" and the editor stays
 * usable while the values ask again (REQ-FLOW-LIVE-10).
 *
 * Provide it next to the {@link FlowEditor} it reads.
 */
@Injectable()
export class FlowLive {
  private readonly editor = inject(FlowEditor);
  private readonly studio = inject(StudioService);
  private readonly jobs = inject(JobsApiService);

  /** The stock the values are for; null asks the server for its first name. */
  readonly ticker = signal<string | null>(null);
  /** The last day shown; null asks for the practice end. */
  readonly day = signal<string | null>(null);
  /** Names a person added, marked "You chose these" (REQ-FLOW-LIVE-9). */
  readonly own = signal<string[]>([]);
  /** A test whose names the values read, while one of its trades is explained. */
  readonly test = signal<string | null>(null);
  /** When that trade filled: the values show the decision before it. */
  readonly bought = signal<string | null>(null);
  /** "Show what happened next": the prices after the day (REQ-FLOW-TRACE-5). */
  readonly later = signal(false);
  /** The path to the decision is lit on the map and the steps. */
  readonly why = signal(false);

  /** The newest answer with values. */
  readonly answer = signal<FlowValues | null>(null);
  readonly state = signal<LiveState>('idle');
  /** Why the values are waiting or failed, in words. */
  readonly message = signal('');
  /** A Fetch data job on its way, and what it said when it ended. */
  readonly fetching = signal(false);
  readonly fetched = signal('');
  /** Which names of your own found no place, said by their field. */
  readonly leftOut = signal('');
  /** The blocks whose value changed in the newest answer (REQ-FLOW-MAP-7). */
  readonly changed = signal<ReadonlySet<string>>(new Set());
  /** Counts the answers that changed a value, so views flash once per answer. */
  readonly flashes = signal(0);
  /**
   * Said once to a screen reader after a change, when its values settle:
   * "Saved. Ready to test. Updated. 2 of 20 stocks say buy, was 5."
   * Never one message per block (REQ-FLOW-A11Y-4).
   */
  readonly spoken = signal('');

  /** The newest answer followed an edit, whose summary `spoken` already says. */
  readonly afterEdit = signal(false);

  private seq = 0;
  private settle: ReturnType<typeof setTimeout> | null = null;
  private again: ReturnType<typeof setTimeout> | null = null;
  private poll: ReturnType<typeof setTimeout> | null = null;
  /** Names a finished Fetch data job asked for: the next answer says which came. */
  private asked: string[] = [];
  /** A saved change whose words wait for its values. */
  private sayAlone: ReturnType<typeof setTimeout> | null = null;
  private waitingToSay = false;
  /** The next question is a move to another day: it waits only `STEP_SETTLE_MS`. */
  private stepping = false;

  /**
   * The values on screen answer an older question: a newer one is on its way,
   * waits its turn or failed, or the flow has changed since.
   */
  readonly stale = computed(() => {
    const a = this.answer();
    if (!a) return false;
    return this.state() !== 'ready' || a.revision !== this.editor.flow()?.revision;
  });
  readonly byId = computed(
    () => new Map<string, BlockValue>((this.answer()?.blocks ?? []).map((b) => [b.id, b])),
  );
  /** Why it bought or did not buy the stock shown on the day. */
  readonly trace = computed<FlowTrace | null>(() => this.answer()?.trace ?? null);
  /** The blocks on the path while "why" is open, else null: the map and steps light them. */
  readonly path = computed<ReadonlySet<string> | null>(() => {
    const trace = this.trace();
    return this.why() && trace ? new Set(trace.path) : null;
  });
  /** The first block that said no, marked on the path. */
  readonly firstNo = computed(() => (this.why() ? (this.trace()?.first_no ?? null) : null));
  /** The day the values are for: as answered, or as asked while a newer answer is on its way. */
  private readonly shownDay = computed(() => {
    const a = this.answer();
    if (a?.day && !this.stale()) return a.day;
    return this.day() ?? a?.day ?? null;
  });
  readonly canStepBack = computed(() => {
    const day = this.shownDay();
    return !!day && (this.answer()?.days ?? []).some((d) => d < day);
  });
  /**
   * The day one step forward goes to: the next one with a price, as the
   * server knows it, across a weekend or a holiday. While a newer answer is
   * on its way the days already listed say it, and past them the weekday.
   */
  private readonly dayAfter = computed(() => {
    const a = this.answer();
    const day = this.shownDay();
    if (!a || !day) return null;
    if (!this.stale()) return a.next_day ?? null;
    const known = [...(a.days ?? []), ...(a.later?.days ?? []), a.next_day];
    const next = known.find((d) => !!d && d > day) ?? nextWeekday(day);
    return a.practice_end && next > a.practice_end ? null : next;
  });
  readonly canStepForward = computed(() => this.dayAfter() !== null);

  /** "Updating", said beside the values with the reason they are grey. A failure says its own. */
  readonly staleWords = computed(() => {
    if (this.state() === 'waiting') return this.message();
    if (this.state() === 'failed') return '';
    if (this.stale()) return t('Updating the values for your change');
    return '';
  });

  constructor() {
    effect(() => {
      const id = this.editor.draftId();
      const revision = this.editor.flow()?.revision;
      const body = this.body();
      if (!id || !revision) return;
      untracked(() => {
        const wait = this.stepping ? STEP_SETTLE_MS : SETTLE_MS;
        this.stepping = false;
        this.schedule(id, body, wait);
      });
    });
    // A saved change: its words wait until its values settle, or say alone.
    effect(() => {
      if (!this.editor.announcement()) return;
      untracked(() => this.awaitValues());
    });
    inject(DestroyRef).onDestroy(() => this.stop());
  }

  /**
   * One trading day back, as the values listed it, or one forward, never
   * past the practice end (REQ-FLOW-PHONE-3).
   */
  stepDay(step: -1 | 1): void {
    const day = this.shownDay();
    if (!day) return;
    if (step < 0) {
      const before = (this.answer()?.days ?? []).filter((d) => d < day).at(-1);
      if (before) this.goToDay(before);
      return;
    }
    const after = this.dayAfter();
    if (after) this.goToDay(after);
  }

  /** The day before or after this one the stock said buy (REQ-FLOW-TRACE-4). */
  stepSignal(step: -1 | 1): void {
    const a = this.answer();
    const day = step < 0 ? a?.previous_signal : a?.next_signal;
    if (day) this.goToDay(day);
  }

  /** Show the values on `day`; a chosen day replaces the day a trade filled. */
  goToDay(day: string | null): void {
    this.stepping = true;
    this.bought.set(null);
    this.day.set(day);
  }

  /**
   * "Why did it buy this?" on a trade of a test: the values of its stock on
   * the decision before it filled, read among the test's own names, with
   * the prices after it from the start (REQ-FLOW-TRACE-2, REQ-FLOW-TRACE-5).
   */
  explain(trade: TradeToExplain): void {
    this.test.set(trade.test);
    this.ticker.set(trade.ticker);
    this.day.set(null);
    this.bought.set(trade.bought);
    this.later.set(true);
    this.why.set(true);
  }

  /** Another stock on the same day: a trade's fill day stops applying. */
  pickTicker(ticker: string | null): void {
    if (this.bought()) {
      this.day.set(this.answer()?.day ?? null);
      this.bought.set(null);
    }
    this.ticker.set(ticker);
  }

  /** Back to the names Stonks picks, away from a test's trade. */
  leaveTest(): void {
    this.test.set(null);
    this.bought.set(null);
  }

  private awaitValues(): void {
    this.waitingToSay = true;
    if (this.sayAlone) clearTimeout(this.sayAlone);
    this.sayAlone = setTimeout(() => this.sayNow(''), SAY_ALONE_MS);
  }

  /** Say the saved change once, with what its values changed. */
  private sayNow(updated: string): void {
    if (!this.waitingToSay) return;
    this.waitingToSay = false;
    if (this.sayAlone) clearTimeout(this.sayAlone);
    this.sayAlone = null;
    this.spoken.set([this.editor.announcement(), updated].filter(Boolean).join(' '));
  }

  private updatedWords(before: FlowValues | null, after: FlowValues): string {
    const now = after.summary;
    if (!now) return t('Updated.');
    const was = before?.summary;
    if (was && was.buy !== now.buy && was.of === now.of) {
      return t('Updated. {buy} of {of} stocks say buy, was {was}.', {
        buy: now.buy,
        of: now.of,
        was: was.buy,
      });
    }
    return t('Updated. {buy} of {of} stocks say buy.', { buy: now.buy, of: now.of });
  }

  /** Which blocks say something else than in the answer before. */
  private mark(before: FlowValues | null, after: FlowValues): void {
    if (!before) return;
    const old = new Map((before.blocks ?? []).map((b) => [b.id, said(b)]));
    const moved = new Set(
      (after.blocks ?? [])
        .filter((b) => old.has(b.id) && old.get(b.id) !== said(b))
        .map((b) => b.id),
    );
    if (!moved.size) return;
    this.changed.set(moved);
    this.flashes.update((n) => n + 1);
  }

  private body(): FlowValuesRequest {
    const own = this.own();
    const test = this.test();
    const bought = this.bought();
    return {
      ticker: this.ticker(),
      day: this.day(),
      ...(own.length ? { own } : {}),
      ...(this.later() ? { later: true } : {}),
      ...(test ? { test } : {}),
      ...(test && bought ? { bought } : {}),
    };
  }

  /** Ask for the values now, as when Retry is pressed. */
  refresh(): void {
    const id = this.editor.draftId();
    if (id) this.schedule(id, this.body(), 0);
  }

  addOwn(raw: string): void {
    const names = raw
      .split(/[\s,;]+/)
      .map((x) => x.trim().toUpperCase())
      .filter(Boolean);
    if (!names.length) return;
    const all = [...new Set([...this.own(), ...names])];
    const out = all.slice(OWN_NAMES);
    this.own.set(all.slice(0, OWN_NAMES));
    this.leftOut.set(
      out.length ? t('The list is full. Left out: {names}.', { names: out.join(', ') }) : '',
    );
  }

  removeOwn(name: string): void {
    this.leftOut.set('');
    this.own.update((now) => now.filter((x) => x !== name));
  }

  /** Fetch the bars the values lack, as the lab's data job (REQ-FLOW-LIVE-8). */
  async fetchMissing(): Promise<void> {
    const id = this.editor.draftId();
    const missing = this.answer()?.missing ?? [];
    if (!id || !missing.length || this.fetching()) return;
    this.fetching.set(true);
    this.fetched.set('');
    try {
      const tickers = missing.slice(0, 25);
      const job = await this.studio.fetchNames(id, { tickers, day: this.answer()?.day ?? null });
      this.watch(job.id, tickers);
    } catch (err) {
      this.fetching.set(false);
      this.fetched.set(errorMessage(err));
    }
  }

  private watch(jobId: string, tickers: string[], lost = 0): void {
    this.poll = setTimeout(async () => {
      try {
        const job = await this.jobs.get(jobId, true);
        if (!['succeeded', 'failed', 'cancelled', 'interrupted'].includes(job.status)) {
          this.watch(jobId, tickers);
          return;
        }
        this.fetching.set(false);
        if (job.status === 'succeeded') {
          // A job that ran well may still have found nothing for a name.
          this.asked = tickers;
          this.refresh();
        } else {
          this.fetched.set(job.error || t('The prices could not be fetched.'));
        }
      } catch (err) {
        // A short break in the connection is waited out. A job that is gone,
        // or one that cannot be read for a minute, gives the button back.
        const gone = err instanceof ApiError && err.status === 404;
        if (!gone && lost + 1 < FETCH_LOST_POLLS) {
          this.watch(jobId, tickers, lost + 1);
          return;
        }
        this.fetching.set(false);
        this.fetched.set(
          t('Stonks lost sight of this download. Press Fetch data again if prices are missing.'),
        );
        this.refresh();
      }
    }, FETCH_POLL_MS);
  }

  /** What a Fetch data job brought, once the values have read it. */
  private sayFetched(answer: FlowValues): void {
    if (!this.asked.length) return;
    const left = this.asked.filter((name) => (answer.missing ?? []).includes(name));
    this.asked = [];
    this.fetched.set(
      left.length
        ? t('No prices came for {names}. Check the spelling, or pick a later day.', {
            names: left.join(', '),
          })
        : t('The prices are in. The values now include them.'),
    );
  }

  private schedule(id: string, body: FlowValuesRequest, wait = SETTLE_MS): void {
    const n = ++this.seq;
    if (this.again) clearTimeout(this.again);
    if (this.settle) clearTimeout(this.settle);
    if (this.answer()) this.state.set('updating');
    this.settle = setTimeout(() => void this.load(n, id, body), wait);
  }

  private async load(n: number, id: string, body: FlowValuesRequest): Promise<void> {
    if (this.state() !== 'waiting') this.state.set('updating');
    let answer: FlowValues;
    try {
      answer = await this.studio.values(id, body);
    } catch (err) {
      if (n !== this.seq) return;
      this.state.set('failed');
      this.message.set(errorMessage(err));
      this.sayNow('');
      return;
    }
    // A newer question was asked while this one was out: its answer wins.
    if (n !== this.seq || id !== this.editor.draftId()) return;
    if (answer.status === 'waiting') {
      this.state.set('waiting');
      this.message.set(say(answer.message) || t('Values are waiting for a free moment.'));
      this.again = setTimeout(() => void this.load(n, id, body), WAIT_AGAIN_MS);
      return;
    }
    if (answer.status === 'failed') {
      this.state.set('failed');
      this.message.set(say(answer.message) || t('The values could not be worked out.'));
      this.sayNow('');
      return;
    }
    this.sayFetched(answer);
    const before = this.answer();
    this.afterEdit.set(this.waitingToSay);
    this.mark(before, answer);
    this.answer.set(answer);
    if (answer.revision === this.editor.flow()?.revision) {
      this.sayNow(this.updatedWords(before, answer));
    }
    this.message.set('');
    // The values are for the revision the server read: an edit made since asks again.
    this.state.set('ready');
  }

  private stop(): void {
    this.seq++;
    for (const timer of [this.settle, this.again, this.poll, this.sayAlone]) {
      if (timer) clearTimeout(timer);
    }
  }
}
