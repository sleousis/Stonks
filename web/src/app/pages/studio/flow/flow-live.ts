import { DestroyRef, Injectable, computed, effect, inject, signal, untracked } from '@angular/core';

import type { BlockValue, FlowValues, FlowValuesRequest } from '../../../api/models';
import { JobsApiService } from '../../../api/jobs-api.service';
import { StudioService } from '../../../api/studio.service';
import { errorMessage } from '../../../core/http/api-error';
import { t } from '../../../core/i18n/translate';
import { FlowEditor } from './flow-editor';
import { say } from './flow-model';

/** A change waits this long for the next one before the values are asked for. */
export const SETTLE_MS = 250;
/** How long to wait before asking again when the server is busy. */
export const WAIT_AGAIN_MS = 1500;
/** How often a Fetch data job is checked until it ends. */
const FETCH_POLL_MS = 2000;
/** Names a person may add to the values, as the server allows. */
export const OWN_NAMES = 5;
/** How long a saved change waits for its values before it is said alone. */
export const SAY_ALONE_MS = 4000;

/** What a block says, to tell whether it changed between two answers. */
function said(v: BlockValue): string {
  return JSON.stringify([v.value ?? null, v.reason ?? null, v.count?.yes ?? null, !!v.not_used]);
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

  /** The newest answer with values. */
  readonly answer = signal<FlowValues | null>(null);
  readonly state = signal<LiveState>('idle');
  /** Why the values are waiting or failed, in words. */
  readonly message = signal('');
  /** A Fetch data job on its way, and what it said when it ended. */
  readonly fetching = signal(false);
  readonly fetched = signal('');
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

  private seq = 0;
  private settle: ReturnType<typeof setTimeout> | null = null;
  private again: ReturnType<typeof setTimeout> | null = null;
  private poll: ReturnType<typeof setTimeout> | null = null;
  /** A saved change whose words wait for its values. */
  private sayAlone: ReturnType<typeof setTimeout> | null = null;
  private waitingToSay = false;

  /** The values belong to an older version of the flow, or a newer one is on its way. */
  readonly stale = computed(() => {
    const a = this.answer();
    if (!a) return false;
    return this.state() === 'updating' || a.revision !== this.editor.flow()?.revision;
  });
  readonly byId = computed(
    () => new Map<string, BlockValue>((this.answer()?.blocks ?? []).map((b) => [b.id, b])),
  );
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
  readonly canStepForward = computed(() => {
    const day = this.shownDay();
    const end = this.answer()?.practice_end;
    return !!day && (!end || nextWeekday(day) <= end);
  });

  /** "Updating", said beside the values with the reason they are grey. */
  readonly staleWords = computed(() => {
    if (this.state() === 'waiting') return this.message();
    if (this.stale()) return t('Updating the values for your change');
    return '';
  });

  constructor() {
    effect(() => {
      const id = this.editor.draftId();
      const revision = this.editor.flow()?.revision;
      const body = this.body();
      if (!id || !revision) return;
      untracked(() => this.schedule(id, body));
    });
    // A saved change: its words wait until its values settle, or say alone.
    effect(() => {
      if (!this.editor.announcement()) return;
      untracked(() => this.awaitValues());
    });
    inject(DestroyRef).onDestroy(() => this.stop());
  }

  /**
   * One trading day back, as the values listed it, or one weekday forward,
   * never past the practice end (REQ-FLOW-PHONE-3).
   */
  stepDay(step: -1 | 1): void {
    const day = this.shownDay();
    if (!day) return;
    if (step < 0) {
      const before = (this.answer()?.days ?? []).filter((d) => d < day).at(-1);
      if (before) this.day.set(before);
      return;
    }
    if (this.canStepForward()) this.day.set(nextWeekday(day));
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
    return {
      ticker: this.ticker(),
      day: this.day(),
      ...(own.length ? { own } : {}),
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
    this.own.update((now) => [...new Set([...now, ...names])].slice(0, OWN_NAMES));
  }

  removeOwn(name: string): void {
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
      const job = await this.studio.fetchNames(id, {
        tickers: missing.slice(0, 25),
        day: this.answer()?.day ?? null,
      });
      this.watch(job.id);
    } catch (err) {
      this.fetching.set(false);
      this.fetched.set(errorMessage(err));
    }
  }

  private watch(jobId: string): void {
    this.poll = setTimeout(async () => {
      try {
        const job = await this.jobs.get(jobId, true);
        if (!['succeeded', 'failed', 'cancelled', 'interrupted'].includes(job.status)) {
          this.watch(jobId);
          return;
        }
        this.fetching.set(false);
        this.fetched.set(
          job.status === 'succeeded'
            ? t('The prices are in. The values now include them.')
            : job.error || t('The prices could not be fetched.'),
        );
        if (job.status === 'succeeded') this.refresh();
      } catch {
        this.watch(jobId);
      }
    }, FETCH_POLL_MS);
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
    const before = this.answer();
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
