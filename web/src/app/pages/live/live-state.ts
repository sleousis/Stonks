import type {
  EngineView,
  IntradaySnapshotView,
  LatencyView,
  StreamHealthView,
} from '../../api/models';
import { msg, t } from '../../core/i18n/translate';
import type { PillTone } from '../../shared/ui/status-pill';

/** How an engine stands, in words and a tone, never colour alone. */
export interface EngineState {
  status: string;
  label: string;
  tone: PillTone;
  /** One sentence for the person reading the card. */
  advice: string;
}

export function engineState(e: EngineView): EngineState {
  if (e.deadman === 'stopped') {
    return {
      status: 'stopped',
      label: t('Stopped'),
      tone: 'neutral',
      advice: t('The engine was stopped. It makes no decisions until it starts again.'),
    };
  }
  if (!e.live) {
    return {
      status: 'unhealthy',
      label: t('Not reporting'),
      tone: 'negative',
      advice: t(
        'The engine has not reported for a while. Its process may have stopped. New entries wait until it reports again.',
      ),
    };
  }
  if (e.deadman === 'silent') {
    return {
      status: 'unhealthy',
      label: t('Silent'),
      tone: 'negative',
      advice: t(
        'No bar has closed for a while in market hours. The operator was alerted. Check the price stream.',
      ),
    };
  }
  if (e.stream && !e.stream.connected) {
    return {
      status: 'warn',
      label: t('Reconnecting'),
      tone: 'warn',
      advice: t('The price stream is reconnecting. New entries wait until prices flow again.'),
    };
  }
  if (e.deadman === 'closed') {
    return {
      status: 'ok',
      label: t('Market closed'),
      tone: 'neutral',
      advice: t('The market is closed. The engine waits for the next open.'),
    };
  }
  return {
    status: 'ok',
    label: t('Running'),
    tone: 'positive',
    advice: t('Bars close on time and decisions go out.'),
  };
}

const STREAM_WORDS: Record<string, string> = {
  idle: msg('Not started'),
  connecting: msg('Connecting'),
  streaming: msg('Connected'),
  backoff: msg('Waiting to reconnect'),
  stopped: msg('Stopped'),
  failed: msg('Failed'),
};

export function streamWords(s: StreamHealthView): string {
  const known = STREAM_WORDS[s.state];
  return known ? t(known) : s.state.replace(/_/g, ' ');
}

/** "12 s", "4 min", "2 h 5 min", or a dash. */
export function secondsText(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return '–';
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return t('{s} s', { s });
  const m = Math.floor(s / 60);
  if (m < 60) return t('{m} min', { m });
  const h = Math.floor(m / 60);
  const rest = m % 60;
  return rest ? t('{h} h {m} min', { h, m: rest }) : t('{h} h', { h });
}

/** "250 ms" under a second, "1.5 s" above, or a dash. */
export function latencyText(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return '–';
  if (seconds < 1) return `${Math.round(seconds * 1000)} ms`;
  return `${Number(seconds.toFixed(1))} s`;
}

/** "Median under 250 ms, 95% under 1 s", or a note that nothing was measured yet. */
export function latencySummary(l: LatencyView): string {
  if (!l.count) return t('Nothing measured yet');
  return t('Median under {p50}, 95% under {p95}', {
    p50: latencyText(l.p50_seconds),
    p95: latencyText(l.p95_seconds),
  });
}

/** Handler errors as "name: n" lines, largest first. */
export function errorLines(errors: Record<string, number>): { name: string; count: number }[] {
  return Object.entries(errors)
    .map(([name, count]) => ({ name, count }))
    .sort((a, b) => b.count - a.count || a.name.localeCompare(b.name));
}

/** The markets engines run on, in words; other calendars show their code. */
const MARKETS: Record<string, string> = {
  XNYS: msg('US market'),
  NYSE: msg('US market'),
  XNAS: msg('US market'),
  '24/7': msg('around the clock'),
  XLON: msg('London market'),
  XETR: msg('Frankfurt market'),
  XAMS: msg('Amsterdam market'),
  XPAR: msg('Paris market'),
};

/** "Real-money books, US market": what an engine serves, for its heading. */
export function engineServes(e: Pick<EngineView, 'live' | 'calendar'>): string {
  const books = e.live ? t('Real-money books') : t('Paper books');
  const known = MARKETS[e.calendar.toUpperCase()] ?? MARKETS[e.calendar];
  const market = known ? t(known) : e.calendar;
  return market ? `${books}, ${market}` : books;
}

/** One portfolio's line on the Live page: its latest intraday P&L row. */
export interface PnlLine {
  id: string;
  name: string;
  row: IntradaySnapshotView | null;
  /** The read failed (a network error): the line says so, the others still show. */
  failed: boolean;
}

/** "2 held names have old or missing prices", or null when every mark is fresh. */
export function staleMarksText(row: IntradaySnapshotView): string | null {
  const n = row.stale_marks + row.unmarked;
  if (n === 0) return null;
  return n === 1
    ? t('1 held name has an old or missing price')
    : t('{n} held names have old or missing prices', { n });
}
