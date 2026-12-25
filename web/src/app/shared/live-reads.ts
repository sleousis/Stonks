import { DOCUMENT } from '@angular/common';
import { DestroyRef, effect, inject, signal, untracked } from '@angular/core';

import { type ConsoleTopic, ConsoleEventsService } from '../core/live/console-events.service';
import { ConnectivityService } from '../core/pwa/connectivity.service';
import type { Reloadable } from './auto-refresh';

/**
 * How often a page reads again while the console event stream is down. The
 * console needs 7 s of silence to notice that a stream died
 * (`CONSOLE_SILENCE_MS`), and this comes on top of it: together under 30 s.
 */
export const LIVE_POLL_MS = 20_000;

/**
 * Reads these resources again when the server says `topic` moved, whoever
 * moved it: another person, another device, Telegram, the command line or a
 * check that paused something. While the console event stream is down it
 * reads every 20 s instead, so a change shows within 30 s either way
 * (REQ-QUAL-LIFT-5). `reload()` keeps the current values on screen.
 *
 * A change that arrives during a read is read again after it, because the
 * answer on its way may be older than the change. A hidden tab reads once
 * when the person comes back. Call it in an injection context.
 *
 *   constructor() {
 *     liveReads('follows', () => [this.subs]);
 *   }
 */
export function liveReads(topic: ConsoleTopic, resources: () => readonly Reloadable[]): void {
  const events = inject(ConsoleEventsService);
  const connectivity = inject(ConnectivityService);
  const doc = inject(DOCUMENT);
  const destroyRef = inject(DestroyRef);
  const isVisible = () => doc.visibilityState !== 'hidden';
  const visible = signal(isVisible());
  /** Something moved, or may have: read once nothing stands in the way. */
  const due = signal(false);

  destroyRef.onDestroy(events.on(topic, () => due.set(true)));
  const timer = setInterval(() => {
    // Stonks is away: a read would only fail, and its return is a new stream.
    if (!connectivity.online() || connectivity.api() !== 'ok') return;
    if (!events.connected()) due.set(true);
  }, LIVE_POLL_MS);
  const onVisibility = () => visible.set(isVisible());
  doc.addEventListener('visibilitychange', onVisibility);
  destroyRef.onDestroy(() => {
    clearInterval(timer);
    doc.removeEventListener('visibilitychange', onVisibility);
  });

  effect(() => {
    if (!due() || !visible()) return;
    const list = resources();
    if (list.some((r) => r.isLoading())) return;
    untracked(() => {
      due.set(false);
      for (const r of list) r.reload();
    });
  });
}
