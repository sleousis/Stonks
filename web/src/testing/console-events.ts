import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { type ConsoleTopic, ConsoleEventsService } from '../app/core/live/console-events.service';

/** The console event stream without a stream: a test says which topic moved. */
export function fakeConsoleEvents(connected = true) {
  const listeners = new Map<ConsoleTopic, Set<() => void>>();
  const up = signal(connected);
  return {
    connected: up.asReadonly(),
    setConnected: (on: boolean) => up.set(on),
    on(topic: ConsoleTopic, fn: () => void) {
      const set = listeners.get(topic) ?? new Set();
      listeners.set(topic, set.add(fn));
      return () => void set.delete(fn);
    },
    start: () => undefined,
    /** The server said this topic moved. */
    emit(topic: ConsoleTopic) {
      for (const fn of listeners.get(topic) ?? []) fn();
    },
    listening: (topic: ConsoleTopic) => listeners.get(topic)?.size ?? 0,
  };
}

export type FakeConsoleEvents = ReturnType<typeof fakeConsoleEvents>;

export function provideFakeConsoleEvents(events: FakeConsoleEvents) {
  return { provide: ConsoleEventsService, useValue: events };
}

/** Tell the page under test that the server said this topic moved. */
export function serverSaysMoved(topic: ConsoleTopic): void {
  TestBed.inject(ConsoleEventsService)['dispatch'](topic);
}
