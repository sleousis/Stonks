import {
  announcementFor,
  engineServes,
  engineState,
  errorLines,
  idleState,
  latencySummary,
  latencyText,
  secondsText,
  silentFeedWords,
  streamWords,
} from './live-state';
import { engine, latency, status } from './live-test-fixtures';

describe('engine state', () => {
  it('reads every state an engine can be in', () => {
    expect(engineState(engine()).label).toBe('Running');
    expect(engineState(engine({ deadman: 'silent' }))).toMatchObject({
      label: 'Silent',
      tone: 'negative',
    });
    expect(engineState(engine({ stage: 'stale', live: false })).label).toBe('Not reporting');
    expect(engineState(engine({ stage: 'crashed', live: false }))).toMatchObject({
      label: 'Crashed',
      tone: 'negative',
    });
    expect(engineState(engine({ stage: 'starting' })).label).toBe('Starting');
    const base = engine();
    const dropped = engine({ stream: { ...base.stream!, connected: false, state: 'backoff' } });
    expect(engineState(dropped)).toMatchObject({ label: 'Reconnecting', tone: 'warn' });
    expect(engineState(engine({ stage: 'closed', deadman: 'closed' })).label).toBe('Market closed');
    expect(engineState(engine({ stage: 'stopped', deadman: 'stopped', live: false })).label).toBe(
      'Stopped',
    );
  });

  it('never says only a colour: each state has advice', () => {
    for (const stage of ['starting', 'live', 'stale', 'crashed', 'closed', 'stopped'] as const) {
      const e = engine({ stage });
      expect(engineState(e).advice.length).toBeGreaterThan(10);
    }
  });
});

describe('idle state', () => {
  it('says why no engine runs', () => {
    const none = status({ engines: [], engine_state: 'not_started' });
    expect(idleState({ ...none, engine_state: 'off' })?.kind).toBe('off');
    expect(idleState({ ...none, engine_books: 0 })?.kind).toBe('no-books');
    expect(idleState(none)?.kind).toBe('waiting');
    const refused = idleState({ ...none, engine_problem: 'The account is too small.' });
    expect(refused).toMatchObject({ kind: 'refused', message: 'The account is too small.' });
    for (const engine_state of ['starting', 'live', 'stale', 'crashed', 'closed'] as const) {
      expect(idleState({ ...none, engine_state })).toBeNull();
    }
  });

  it('puts the page in a sentence for a screen reader', () => {
    expect(announcementFor(status())).toContain('Paper books, US market: Running.');
    expect(announcementFor(status({ engines: [], engine_state: 'off' }))).toContain('turned off');
  });
});

describe('live words', () => {
  it('puts stream states in plain words', () => {
    expect(streamWords(engine().stream!)).toBe('Connected');
    expect(streamWords({ ...engine().stream!, state: 'backoff' })).toBe('Waiting to reconnect');
    expect(streamWords({ ...engine().stream!, state: 'odd_state' })).toBe('odd state');
  });

  it('names silent feeds, never the vendor code', () => {
    const silent = (...silent_feeds: string[]) =>
      silentFeedWords({ ...engine().stream!, silent_feeds });
    expect(silent()).toBe('');
    expect(silent('us', 'us-quote')).toBe('US shares, US share quotes');
    expect(silent('crypto')).toBe('Crypto');
    expect(silent('all')).toBe('All tickers');
  });

  it('formats seconds and latency', () => {
    expect(secondsText(null)).toBe('–');
    expect(secondsText(12.4)).toBe('12 s');
    expect(secondsText(240)).toBe('4 min');
    expect(secondsText(7500)).toBe('2 h 5 min');
    expect(secondsText(7200)).toBe('2 h');
    expect(latencyText(0.25)).toBe('250 ms');
    expect(latencyText(2.5)).toBe('2.5 s');
    expect(latencyText(undefined)).toBe('–');
  });

  it('summarises a latency histogram', () => {
    expect(latencySummary(latency())).toBe('Nothing measured yet');
    expect(latencySummary(latency({ count: 3, p50_seconds: 0.05, p95_seconds: 1 }))).toBe(
      'Median under 50 ms, 95% under 1 s',
    );
  });

  it('lists failed steps, most failures first', () => {
    expect(errorLines({ b: 1, a: 1, step: 5 })).toEqual([
      { name: 'step', count: 5 },
      { name: 'a', count: 1 },
      { name: 'b', count: 1 },
    ]);
  });
});

describe('engineServes', () => {
  it('names the books and the market an engine serves (F123)', () => {
    expect(engineServes({ real_money: true, calendar: 'XNYS' })).toBe(
      'Real-money books, US market',
    );
    expect(engineServes({ real_money: false, calendar: '24/7' })).toBe(
      'Paper books, around the clock',
    );
    expect(engineServes({ real_money: false, calendar: 'XTKS' })).toBe('Paper books, XTKS');
  });
});
