import type { DraftJob, DraftJobs, FlowNext, FlowResultView } from '../../api/models';
import { t } from '../../core/i18n/translate';
import { NEXT_TEXTS, verdictText } from '../../shared/lab-results/flow-words';

/**
 * What a draft's newest test says about putting it on trial (U-18). Ship
 * reads it before it offers the button, so a verdict such as "Too few
 * trades to judge" is not lost between the two tabs. A trial moves no money
 * and stays allowed. The page only says what to do first.
 */
export interface TestStand {
  /** The test speaks for a trial: nothing to do first. */
  ready: boolean;
  /** The verdict in words, or that there is none. */
  verdict: string;
  /** Which test it was, or null without one. */
  source: 'quick' | 'backtest' | 'lab' | null;
  finishedAt: string | null;
  /** What to do first and where, or null when ready. */
  first: { step: string; reason: string; tab: 'build' | 'test' } | null;
}

/** Steps done on the Build tab; the others are on the Test tab. */
const ON_BUILD = new Set<FlowNext['code']>(['loosen', 'change_one']);
/** Steps that come after a good test: nothing stands before the trial. */
const AFTER = new Set<FlowNext['code']>(['trial', 'follow']);

export interface TestResult {
  summary?: FlowResultView | null;
  robustness?: 'survived' | 'did_not_survive';
}

function done(run: DraftJob | null | undefined): DraftJob | null {
  return run?.job.status === 'succeeded' ? run : null;
}

function endedAt(run: DraftJob): string {
  return run.job.finished_at ?? run.job.created_at;
}

/** The test that finished last, a lab run or a backtest. */
export function newestTest(jobs: DraftJobs): DraftJob | null {
  const backtest = done(jobs.backtest);
  const lab = done(jobs.lab_run);
  return lab && (!backtest || endedAt(lab) >= endedAt(backtest)) ? lab : backtest;
}

/** `result` is the newest test's own: the list of a draft's jobs leaves it out. */
export function testStand(jobs: DraftJobs, result: TestResult | null): TestStand {
  const newest = newestTest(jobs);
  if (!newest) {
    return {
      ready: false,
      verdict: t('It has not been tested yet.'),
      source: null,
      finishedAt: null,
      first: {
        step: t('Run a test first.'),
        reason: t(
          'A trial takes months, and a test shows in a minute whether the rules trade at all.',
        ),
        tab: 'test',
      },
    };
  }
  const base = {
    source:
      newest === jobs.lab_run
        ? ('lab' as const)
        : newest.quick
          ? ('quick' as const)
          : ('backtest' as const),
    finishedAt: endedAt(newest),
  };
  if (newest.rules_changed) {
    return {
      ...base,
      ready: false,
      verdict: t('Its last test is about the rules before your last change.'),
      first: {
        step: t('Test the rules as they are now.'),
        reason: t('The trial runs the saved rules, not the ones you tested.'),
        tab: 'test',
      },
    };
  }
  if (result?.robustness === 'did_not_survive') {
    return {
      ...base,
      ready: false,
      verdict: t('It did not hold up in the robustness tests.'),
      first: {
        step: t(NEXT_TEXTS.change_one.step),
        reason: t(NEXT_TEXTS.change_one.reason),
        tab: 'build',
      },
    };
  }
  const summary = result?.summary;
  if (!summary) return { ...base, ready: true, verdict: t('Its last test finished.'), first: null };
  const code = summary.next.code;
  const words = NEXT_TEXTS[code] as { step: string; reason: string } | undefined;
  const ready = AFTER.has(code) || summary.verdict.code === 'beats_luck';
  return {
    ...base,
    ready,
    verdict: verdictText(summary.verdict),
    first: ready
      ? null
      : {
          step: words ? t(words.step) : summary.next.message,
          reason: words ? t(words.reason) : summary.next.reason,
          tab: ON_BUILD.has(code) ? 'build' : 'test',
        },
  };
}
