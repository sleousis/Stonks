import {
  DestroyRef,
  Injectable,
  InjectionToken,
  type Signal,
  computed,
  inject,
  signal,
} from '@angular/core';
import { Observable, type Subscriber } from 'rxjs';

import { JobsApiService } from '../../api/jobs-api.service';
import { type Job, type JobEvent, type JobStatus, TERMINAL_JOB_STATUSES } from '../../api/models';
import { AuthTokenService } from '../auth/auth-token.service';
import { SessionService } from '../auth/session.service';
import {
  type JobBeat,
  type JobProgressDoc,
  type ProgressStep,
  activePath,
  progressFields,
} from './progress';
import { t } from '../i18n/translate';
import { SseParser } from './sse-parser';

/** Minimal fetch surface the job stream needs (swapped for a fake in tests). */
export type FetchLike = (
  input: string,
  init: {
    headers: Record<string, string>;
    credentials: RequestCredentials;
    signal: AbortSignal;
    cache: RequestCache;
  },
) => Promise<{
  ok: boolean;
  status: number;
  body: { getReader(): ReadableStreamDefaultReader<Uint8Array> } | null;
}>;

export const JOB_FETCH = new InjectionToken<FetchLike>('JOB_FETCH', {
  providedIn: 'root',
  factory: () => (input, init) => globalThis.fetch(input, init),
});

/** Poll interval when the event stream is unavailable. */
export const JOB_POLL_MS = new InjectionToken<number>('JOB_POLL_MS', {
  providedIn: 'root',
  factory: () => 1000,
});

/** Live view of one job, for templates. `progress` is 0..1. */
export interface JobHandle {
  readonly jobId: string;
  readonly event: Signal<JobEvent | null>;
  readonly status: Signal<JobStatus | null>;
  readonly progress: Signal<number>;
  readonly message: Signal<string | null>;
  readonly error: Signal<string | null>;
  /** The raw error of a crashed job. Loaded for admins only, else null. */
  readonly errorDetail: Signal<string | null>;
  readonly done: Signal<boolean>;
  /** Resolves with the last event once the job ends (or the stream gives up). */
  readonly finished: Promise<JobEvent | null>;
  // Live progress (docs/design/live-progress.md). `track()` always sets
  // these; a handle built by hand (tests, fixtures) may leave them out.
  /** The nested progress document, or null on an old server or a job without steps. */
  readonly tree?: Signal<JobProgressDoc | null>;
  /** The active path: task, step and sub-step. Empty without a tree. */
  readonly steps?: Signal<ProgressStep[]>;
  /** Seconds left overall, when the server can say. */
  readonly eta?: Signal<number | null>;
  /** How the ETA was found: counted units (`step`) or elapsed time (`rough`). */
  readonly etaBasis?: Signal<'step' | 'rough' | null>;
  /** When anything in the tree last moved (ISO). */
  readonly updatedAt?: Signal<string | null>;
  /** The last heartbeat of the process running the job (ISO), moved or not. */
  readonly aliveAt?: Signal<string | null>;
  /** The server's clock at the last event (ISO). */
  readonly serverTime?: Signal<string | null>;
  /** Server clock minus browser clock, in ms: "ago" is counted on the server's clock. */
  readonly skewMs?: Signal<number>;
  /** Whether this job can be cancelled; null when the server does not say. */
  readonly cancellable?: Signal<boolean | null>;
  /** A cancel was asked for and the job is stopping after its current step. */
  readonly cancelRequested?: Signal<boolean>;
  /** The server marks the job stalled: when it last moved (ISO), else null. */
  readonly stalledSince?: Signal<string | null>;
  /** The step a stalled job is in, in words. */
  readonly stalledStep?: Signal<string | null>;
  /** The stream is gone and polls keep failing; it keeps retrying. */
  readonly contactLost?: Signal<boolean>;
  /** Poll again now (the "Try again" of a lost connection). */
  retryNow?(): void;
  stop(): void;
}

/** The handle `JobsService.track` returns: every live progress member is set. */
export type LiveJobHandle = JobHandle & Required<Pick<JobHandle, LiveKeys>>;
type LiveKeys =
  | 'tree'
  | 'steps'
  | 'eta'
  | 'etaBasis'
  | 'updatedAt'
  | 'aliveAt'
  | 'serverTime'
  | 'skewMs'
  | 'cancellable'
  | 'cancelRequested'
  | 'stalledSince'
  | 'stalledStep'
  | 'contactLost'
  | 'retryNow';

/** What `follow` reports besides events. */
interface FollowControl {
  contact(lost: boolean): void;
  /** Set by the poll loop: wakes its wait early. */
  wake?: () => void;
}

const MAX_POLL_FAILURES = 3;
/**
 * Longest wait between polls, also while the server cannot be reached: a
 * dropped stream shows the final state within 5 s (REQ-API-MOB-5).
 */
export const JOB_POLL_MAX_MS = 5000;

/** A failure that may pass: no answer, or a gateway or server error. */
function isTransient(err: unknown): boolean {
  if (err instanceof TypeError) return true;
  const status = (err as { status?: unknown } | null)?.status;
  return typeof status === 'number' && (status === 0 || status >= 500);
}

export function isTerminal(status: JobStatus | undefined | null): boolean {
  return !!status && TERMINAL_JOB_STATUSES.includes(status);
}

/**
 * Follows background jobs (backtests, lab runs, ingest, ticks).
 *
 * Start the job through its domain service, then track it:
 *
 *   const job = await this.lab.startBacktest(request);
 *   this.run.set(this.jobs.track(job.id, this.destroyRef));
 *   // template: {{ run()?.progress() | percent }}
 *
 * Progress arrives over the SSE stream (`GET /api/jobs/{id}/events`), read
 * with fetch so the short-lived stream token from `POST .../stream-token`
 * goes in the URL and the bearer token never does. Without an API token the
 * stream is opened directly with the session cookie. If the stream
 * cannot be opened or stops early, the service polls `GET /api/jobs/{id}`.
 */
@Injectable({ providedIn: 'root' })
export class JobsService {
  private readonly api = inject(JobsApiService);
  private readonly auth = inject(AuthTokenService);
  private readonly fetchFn = inject(JOB_FETCH);
  private readonly pollMs = inject(JOB_POLL_MS);
  private readonly session = inject(SessionService);

  /** Events for a job until it reaches a terminal status; then completes. */
  watch(jobId: string, control?: FollowControl): Observable<JobEvent> {
    return new Observable<JobEvent>((subscriber) => {
      const controller = new AbortController();
      this.follow(jobId, subscriber, controller.signal, control).then(
        () => subscriber.complete(),
        (err: unknown) => {
          if (!controller.signal.aborted) subscriber.error(err);
        },
      );
      return () => controller.abort();
    });
  }

  /** Signal-based handle for templates; stops when `destroyRef` is destroyed. */
  track(jobId: string, destroyRef?: DestroyRef): LiveJobHandle {
    const event = signal<JobEvent | null>(null);
    const failure = signal<string | null>(null);
    const detail = signal<string | null>(null);
    const ended = signal(false);
    const lost = signal(false);
    const skew = signal(0);
    let resolveFinished!: (e: JobEvent | null) => void;
    const finished = new Promise<JobEvent | null>((r) => (resolveFinished = r));
    const control: FollowControl = { contact: (l) => lost.set(l) };

    const sub = this.watch(jobId, control).subscribe({
      next: (e) => {
        const server = progressFields(e).server_time;
        const at = server ? Date.parse(server) : NaN;
        if (!Number.isNaN(at)) skew.set(at - Date.now());
        event.set(e);
      },
      error: (err: unknown) => {
        failure.set(err instanceof Error ? err.message : t('Lost track of the job.'));
        ended.set(true);
        resolveFinished(event());
      },
      complete: () => {
        // Only an `untracked` end completes before a terminal status: no
        // worker will finish this job, so say so rather than "Running…".
        const last = event();
        if (last && !isTerminal(last.status)) {
          failure.set(t('The server lost track of this job. Run it again.'));
        }
        if (last?.status === 'failed' && this.session.isAdmin()) {
          // The server only sends the raw error to admins.
          this.api.get(jobId, true).then(
            (job) => detail.set(job.error_detail ?? null),
            () => undefined,
          );
        }
        ended.set(true);
        resolveFinished(last);
      },
    });
    // Stopping settles `finished` with the last event, so nobody waits forever.
    const stop = () => {
      sub.unsubscribe();
      ended.set(true);
      resolveFinished(event());
    };
    destroyRef?.onDestroy(stop);

    const fields = computed(() => progressFields(event()));
    const tree = computed(() => fields().progress_tree ?? null);
    return {
      jobId,
      event: event.asReadonly(),
      tree,
      steps: computed(() => fields().steps ?? activePath(tree())),
      eta: computed(() => fields().eta_seconds ?? tree()?.eta_seconds ?? null),
      etaBasis: computed(() => fields().eta_basis ?? tree()?.eta_basis ?? null),
      updatedAt: computed(() => fields().updated_at ?? tree()?.updated_at ?? null),
      aliveAt: computed(() => fields().alive_at ?? tree()?.alive_at ?? null),
      serverTime: computed(() => fields().server_time ?? null),
      skewMs: skew.asReadonly(),
      cancellable: computed(() => fields().cancellable ?? null),
      cancelRequested: computed(() => !!fields().cancel_requested),
      stalledSince: computed(() => fields().stalled_since ?? null),
      stalledStep: computed(() => fields().stalled_step ?? null),
      contactLost: lost.asReadonly(),
      retryNow: () => control.wake?.(),
      status: computed(() => event()?.status ?? null),
      progress: computed(() => event()?.progress ?? 0),
      message: computed(() => event()?.message ?? null),
      error: computed(() => failure() ?? event()?.error ?? null),
      errorDetail: detail.asReadonly(),
      done: ended.asReadonly(),
      finished,
      stop,
    };
  }

  private async follow(
    jobId: string,
    subscriber: Subscriber<JobEvent>,
    signal: AbortSignal,
    control?: FollowControl,
  ): Promise<void> {
    let finished = false;
    try {
      finished = await this.stream(jobId, subscriber, signal);
    } catch {
      // Stream unavailable (no token, proxy without SSE, network): poll instead.
    }
    if (finished || signal.aborted) return;
    await this.poll(jobId, subscriber, signal, control);
  }

  /** Returns true when the stream delivered the job's final event. */
  private async stream(
    jobId: string,
    subscriber: Subscriber<JobEvent>,
    signal: AbortSignal,
  ): Promise<boolean> {
    let url = `/api/jobs/${encodeURIComponent(jobId)}/events`;
    if (this.auth.hasToken()) {
      url = (await this.api.streamToken(jobId)).events_url;
    }
    const res = await this.fetchFn(url, {
      headers: { Accept: 'text/event-stream' },
      credentials: 'include',
      signal,
      cache: 'no-store',
    });
    if (!res.ok || !res.body) throw new Error(`event stream unavailable (${res.status})`);

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    const parser = new SseParser();
    let last: JobEvent | null = null;
    try {
      for (;;) {
        const { value, done } = await reader.read();
        if (done) return false;
        for (const msg of parser.push(decoder.decode(value, { stream: true }))) {
          if (msg.event === 'beat') {
            // A heartbeat with nothing moved: only the liveness changes.
            if (!last) continue;
            const beat = JSON.parse(msg.data) as JobBeat;
            last = {
              ...last,
              alive_at: beat.alive_at ?? progressFields(last).alive_at,
              server_time: beat.server_time ?? progressFields(last).server_time,
              // the server marks a stall on beats too (nothing moved)
              stalled_since: beat.stalled_since ?? null,
              stalled_step: beat.stalled_step ?? null,
            } as JobEvent;
            subscriber.next(last);
            continue;
          }
          if (msg.event !== 'status' && msg.event !== 'done' && msg.event !== 'end') continue;
          const event = JSON.parse(msg.data) as JobEvent;
          last = event;
          subscriber.next(event);
          if (msg.event === 'done') return true;
          if (msg.event === 'end') {
            // `timeout`: the job is still running, keep following by polling.
            // `untracked`: no worker will update it again; stop here.
            return event.reason === 'untracked';
          }
        }
      }
    } finally {
      reader.releaseLock?.();
    }
  }

  private async poll(
    jobId: string,
    subscriber: Subscriber<JobEvent>,
    signal: AbortSignal,
    control?: FollowControl,
  ): Promise<void> {
    let last = '';
    let failures = 0;
    let transient = 0;
    while (!signal.aborted) {
      let wait = Math.min(this.pollMs, JOB_POLL_MAX_MS);
      try {
        const job = await this.api.get(jobId, true);
        failures = 0;
        if (transient) control?.contact(false);
        transient = 0;
        const event = toEvent(job);
        const f = progressFields(event);
        const key = [
          event.status,
          event.progress,
          event.message ?? '',
          f.updated_at ?? '',
          f.alive_at ?? '',
          f.cancel_requested ? 1 : 0,
        ].join('|');
        if (key !== last) {
          last = key;
          subscriber.next(event);
        }
        if (isTerminal(job.status)) return;
      } catch (err) {
        if (isTransient(err)) {
          // The server cannot be reached: keep trying, more slowly, and say so.
          if (++transient >= MAX_POLL_FAILURES) control?.contact(true);
          wait = Math.min(this.pollMs * transient, JOB_POLL_MAX_MS);
        } else if (++failures >= MAX_POLL_FAILURES) {
          throw err;
        }
      }
      await sleep(wait, signal, control);
    }
  }
}

function toEvent(job: Job): JobEvent {
  const f = progressFields(job);
  const tree = f.progress_tree ?? null;
  const event = {
    job_id: job.id,
    status: job.status,
    progress: job.progress,
    message: job.message ?? null,
    error: job.error ?? null,
    progress_tree: tree,
    steps: f.steps ?? null,
    eta_seconds: f.eta_seconds ?? tree?.eta_seconds ?? null,
    eta_basis: f.eta_basis ?? tree?.eta_basis ?? null,
    updated_at: f.updated_at ?? tree?.updated_at ?? null,
    alive_at: f.alive_at ?? tree?.alive_at ?? null,
    server_time: f.server_time ?? null,
    cancellable: f.cancellable ?? null,
    cancel_requested: f.cancel_requested ?? null,
  };
  return event as JobEvent;
}

/**
 * Waits `ms`, or less when aborted or woken through `control.wake`. Leaves
 * no abort listener behind.
 */
function sleep(ms: number, signal: AbortSignal, control?: FollowControl): Promise<void> {
  return new Promise((resolve) => {
    const finish = () => {
      clearTimeout(timer);
      signal.removeEventListener('abort', finish);
      if (control) control.wake = undefined;
      resolve();
    };
    const timer = setTimeout(finish, ms);
    signal.addEventListener('abort', finish, { once: true });
    if (control) control.wake = finish;
  });
}
