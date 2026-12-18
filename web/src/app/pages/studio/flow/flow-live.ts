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

  private seq = 0;
  private settle: ReturnType<typeof setTimeout> | null = null;
  private again: ReturnType<typeof setTimeout> | null = null;
  private poll: ReturnType<typeof setTimeout> | null = null;

  /** The values belong to an older version of the flow, or a newer one is on its way. */
  readonly stale = computed(() => {
    const a = this.answer();
    if (!a) return false;
    return this.state() === 'updating' || a.revision !== this.editor.flow()?.revision;
  });
  readonly byId = computed(
    () => new Map<string, BlockValue>((this.answer()?.blocks ?? []).map((b) => [b.id, b])),
  );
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
    inject(DestroyRef).onDestroy(() => this.stop());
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
      return;
    }
    this.answer.set(answer);
    this.message.set('');
    // The values are for the revision the server read: an edit made since asks again.
    this.state.set('ready');
  }

  private stop(): void {
    this.seq++;
    for (const timer of [this.settle, this.again, this.poll]) if (timer) clearTimeout(timer);
  }
}
