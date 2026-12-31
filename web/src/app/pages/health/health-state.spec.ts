import type { DegradedBlockView, HealthCheckView } from '../../api/models';
import {
  degradedTitle,
  checkGroups,
  checkGroupsText,
  checkLevel,
  checkMeaning,
  checkOutcome,
  checkPill,
  checkState,
  checkThreshold,
  checkTitle,
  lastRunAge,
  overallLevel,
  schedulerCheck,
  weekdaysBetween,
  plainDetail,
  reportAge,
  splitChecks,
  worstLevel,
} from './health-state';

function check(name: string, ok: boolean, detail = 'none'): HealthCheckView {
  return { name, ok, detail };
}

describe('checkLevel', () => {
  it('is good when the check passes', () => {
    expect(checkLevel(check('stuck_ticks', true))).toBe('good');
    expect(
      checkLevel(check('freshness:AAPL.US', true, 'latest bar 2026-09-25 (1d old, max 4d)')),
    ).toBe('good');
  });

  it('is a warning for data a little past its limit', () => {
    expect(
      checkLevel(check('freshness:AAPL.US', false, 'latest bar 2026-09-19 (7d old, max 4d)')),
    ).toBe('warning');
  });

  it('is critical for data more than twice its limit', () => {
    expect(
      checkLevel(check('freshness:AAPL.US', false, 'latest bar 2026-09-01 (25d old, max 4d)')),
    ).toBe('critical');
  });

  it("counts the sessions of the ticker's own exchange (REQ-DATA-FRESH-4)", () => {
    const missed = (n: number) =>
      check('freshness:AAPL.US', false, `latest bar 2026-09-19 (${n} sessions missed, max 0)`);
    expect(checkLevel(missed(2))).toBe('warning');
    expect(checkLevel(missed(6))).toBe('critical');
    expect(plainDetail(missed(2))).toBe('Latest price 2026-09-19, 2 trading days missing.');
    expect(
      plainDetail(
        check('freshness:A.US', true, 'latest bar 2026-09-19 (0 sessions missed, max 0)'),
      ),
    ).toBe('Latest price 2026-09-19, no trading day missing.');
    expect(
      plainDetail(
        check('freshness:A.US', false, 'latest bar 2026-09-19 (1 session missed, max 0)'),
      ),
    ).toBe('Latest price 2026-09-19, 1 trading day missing.');
  });

  it('is critical when a ticker has no bars at all', () => {
    expect(checkLevel(check('freshness:NEW.US', false, 'no daily bars'))).toBe('critical');
  });

  it('is a warning for a coin a little past its limit', () => {
    const detail = 'latest bar 2026-09-22 (3d old, max 2d)';
    expect(checkLevel(check('coin_freshness:BTC-USD.CC', false, detail))).toBe('warning');
  });

  it('is critical for stuck ticks and stuck ingest runs', () => {
    expect(checkLevel(check('stuck_ticks', false, 'running > 30m: t1'))).toBe('critical');
    expect(checkLevel(check('stuck_ingest_runs', false, 'running > 60m: #3 (prices)'))).toBe(
      'critical',
    );
  });

  it('is a warning for recent ingest failures', () => {
    expect(checkLevel(check('ingest_failures', false, 'failed in last 24h: #4 (prices)'))).toBe(
      'warning',
    );
  });

  it('is critical when the check itself crashed', () => {
    expect(checkLevel(check('freshness', false, 'check error: no such table'))).toBe('critical');
    expect(checkLevel(check('ingest_failures', false, 'check error: locked'))).toBe('critical');
  });

  it('is a warning when the server sends it as a warning', () => {
    const late = { ...check('missed_fires', false, 'tick started 3h late'), warning: true };
    expect(checkLevel(late)).toBe('warning');
    expect(checkLevel(check('scheduler_heartbeat', false, 'no scheduler heartbeat'))).toBe(
      'critical',
    );
  });

  it('is critical for a failing check it does not know', () => {
    expect(checkLevel(check('something_new', false, 'bad'))).toBe('critical');
  });
});

describe('overallLevel', () => {
  it('is the worst level of all checks', () => {
    expect(overallLevel([check('a', true), check('b', true)])).toBe('good');
    expect(
      overallLevel([check('stuck_ticks', true), check('ingest_failures', false, 'failed')]),
    ).toBe('warning');
    expect(
      overallLevel([check('ingest_failures', false, 'failed'), check('stuck_ticks', false, 'x')]),
    ).toBe('critical');
  });

  it('is good with no checks', () => {
    expect(overallLevel([])).toBe('good');
  });

  it('orders levels good < warning < critical', () => {
    expect(worstLevel(['good', 'critical', 'warning'])).toBe('critical');
  });
});

describe('splitChecks', () => {
  it('separates per-ticker freshness from run checks', () => {
    const split = splitChecks([
      check('freshness:AAPL.US', true, 'latest bar 2026-09-25 (1d old, max 4d)'),
      check('stuck_ticks', true),
      check('freshness:MSFT.US', false, 'no daily bars'),
      check('freshness', false, 'check error: boom'),
    ]);
    expect(split.freshness.map((f) => f.ticker)).toEqual(['MSFT.US', 'AAPL.US']);
    expect(split.freshness[0].level).toBe('critical');
    expect(split.freshness.map((f) => f.detail)).toEqual([
      'No daily prices stored yet.',
      'Latest price 2026-09-25, 1 day old.',
    ]);
    // Failing first, then by name.
    expect(split.other.map((c) => c.name)).toEqual(['freshness', 'stuck_ticks']);
  });

  it('says in plain words that a price file is damaged', () => {
    const damaged = check(
      'freshness:A.US',
      false,
      'a stored price file is damaged, the next price update fetches it again',
    );
    expect(splitChecks([damaged]).freshness[0].detail).toBe(
      'A stored price file is damaged. The next daily update fetches the prices again.',
    );
  });

  it('leaves out lab workers while none are in use', () => {
    const idle = check('lab_queue', true, '0 queued, 0 running, 0 workers alive');
    expect(splitChecks([idle]).other).toEqual([]);
    expect(splitChecks([check('lab_queue', true, 'no lab queue table')]).other).toEqual([]);
    const busy = check('lab_queue', true, '1 queued, 0 running, 1 worker alive');
    expect(splitChecks([busy]).other.map((c) => c.name)).toEqual(['lab_queue']);
  });

  it('leaves broker gateway checks to their own panel, but counts them overall', () => {
    const checks = [check('stuck_ticks', true), check('broker:live', false, 'live gateway down')];
    expect(splitChecks(checks).other.map((c) => c.name)).toEqual(['stuck_ticks']);
    expect(overallLevel(checks)).toBe('critical');
  });
});

describe('check names and meanings', () => {
  const serverChecks = [
    'freshness',
    'stuck_ticks',
    'stuck_ingest_runs',
    'ingest_failures',
    'fx_rates',
    'var_violations',
    'lab_queue',
    'risk_halts',
  ];

  it('gives every server check a plain name and a one-line meaning', () => {
    for (const id of serverChecks) {
      expect(checkTitle(id)).not.toContain('_');
      expect(checkMeaning(id)).toBeTruthy();
    }
    expect(checkTitle('lab_queue')).toBe('Lab workers');
    expect(checkTitle('var_violations')).toBe('Risk estimate accuracy');
    expect(checkTitle('risk_halts')).toBe('Trading stops');
  });

  it('names per-ticker and gateway checks, and writes unknown ids in words', () => {
    expect(checkTitle('freshness:AAPL.US')).toBe('Freshness of AAPL.US');
    expect(checkMeaning('freshness:AAPL.US')).toBe(checkMeaning('freshness'));
    expect(checkTitle('coin_freshness:BTC-USD.CC')).toBe('Freshness of BTC-USD.CC');
    expect(checkMeaning('coin_freshness:BTC-USD.CC')).toBe(checkMeaning('coin_freshness'));
    expect(checkTitle('broker:paper')).toBe('Broker gateway paper');
    expect(checkTitle('something_new')).toBe('Something new');
    expect(checkMeaning('something_new')).toBeNull();
  });
});

describe('checkPill', () => {
  it('says Passed, Failed or Not enough data yet', () => {
    expect(checkPill(check('stuck_ticks', true))).toEqual({ label: 'Passed', tone: 'positive' });
    expect(checkPill(check('stuck_ticks', false, 'running > 30m: t1'))).toEqual({
      label: 'Failed',
      tone: 'negative',
    });
    expect(checkPill(check('ingest_failures', false, 'failed in last 24h: #4 (prices)'))).toEqual({
      label: 'Failed',
      tone: 'warn',
    });
    expect(checkPill(check('var_violations', true, 'not enough days yet'))).toEqual({
      label: 'Not enough data yet',
      tone: 'neutral',
    });
    expect(checkOutcome(check('var_violations', true, 'within band'))).toBe('passed');
    // A check that never ran is neither passed nor failed.
    expect(checkPill(check('price_check', true, 'not run yet'))).toEqual({
      label: 'Not run yet',
      tone: 'neutral',
    });
  });
});

describe('plainDetail', () => {
  it('turns the server details into plain words without ids', () => {
    const cases: [string, boolean, string, string][] = [
      ['stuck_ticks', true, 'none', 'None.'],
      ['stuck_ticks', false, 'running > 60m: t1, t2', '2 trading runs running over 60 minutes.'],
      [
        'stuck_ingest_runs',
        false,
        'running > 180m: #3 (prices)',
        '1 data update running over 180 minutes.',
      ],
      [
        'stuck_ingest_runs',
        false,
        'no progress for > 180m: #3 (prices), #9 (filings)',
        '2 data updates made no progress for over 180 minutes.',
      ],
      [
        'ingest_failures',
        false,
        'failed in last 24h: #4 (prices), #5 (metadata)',
        '2 data updates failed in the last 24 hours.',
      ],
      ['var_violations', true, 'not enough days yet', 'Too few trading days scored to judge yet.'],
      ['var_violations', true, 'within band', 'Within the expected range.'],
      [
        'var_violations',
        false,
        'outside 0.5-2: pf_a ratio 3.10 over 60d',
        '1 portfolio outside the expected range.',
      ],
      [
        'lab_queue',
        true,
        '0 queued, 0 running, 0 workers alive',
        '0 waiting, 0 running, 0 workers up.',
      ],
      ['lab_queue', true, 'no lab queue table', 'Lab workers are not in use.'],
      [
        'lab_queue',
        false,
        'oldest job waited 45 min with no live worker; 1 queued, 0 running, 0 workers alive',
        'A job waited 45 minutes with no worker running. 1 waiting, 0 running, 0 workers up.',
      ],
      ['risk_halts', true, 'no halt in force', 'No stop in force.'],
      [
        'risk_halts',
        false,
        '#3 kill_switch (global, all); #4 circuit_breaker (pf_a, buys)',
        '2 stops in force.',
      ],
      ['freshness', false, 'check error: no such table', 'The check could not run: no such table.'],
    ];
    for (const [name, ok, detail, words] of cases) {
      expect(plainDetail(check(name, ok, detail)), detail).toBe(words);
    }
  });

  it('keeps an unknown detail but starts it with a capital', () => {
    expect(plainDetail(check('something_new', false, 'bad thing'))).toBe('Bad thing');
  });
});

describe('checkThreshold', () => {
  const t = {
    max_missed_sessions: 0,
    max_bar_age_days: 4,
    stuck_tick_minutes: 30,
    stuck_ingest_minutes: 120,
    ingest_failure_lookback_hours: 24,
  };

  it('names the limit each check compares against', () => {
    expect(checkThreshold('stuck_ticks', t)).toBe('Stuck when running over 30 min');
    expect(checkThreshold('stuck_ingest_runs', t)).toBe('Stuck after 120 min with no progress');
    expect(checkThreshold('ingest_failures', t)).toBe('Failures in the last 24 h');
    expect(checkThreshold('freshness:AAPL.US', t)).toBe('No trading day missing');
    expect(checkThreshold('freshness', { ...t, max_missed_sessions: 2 })).toBe(
      'At most 2 trading days missing',
    );
    expect(checkThreshold('notification_stalled', { delivery_stalled_minutes: 30 })).toBe(
      'Stalled after 30 min with nothing sent',
    );
  });

  it('shows nothing when the API sent no threshold', () => {
    expect(checkThreshold('stuck_ticks', {})).toBeNull();
    expect(checkThreshold('stuck_ticks', null)).toBeNull();
    expect(checkThreshold('something_new', t)).toBeNull();
  });
});

describe('checkGroups', () => {
  it('adds up to every check in the report, the way the page lists them', () => {
    const checks = [
      check('freshness:AAPL.US', true, 'latest bar 2026-09-25 (1d old, max 4d)'),
      check('freshness:MSFT.US', true, 'latest bar 2026-09-25 (1d old, max 4d)'),
      check('broker:ibkr-paper', true, 'connected'),
      check('lab_queue', true, 'no lab queue table'),
      check('stuck_ticks', true),
      check('ingest_failures', true),
    ];
    const groups = checkGroups(checks);
    expect(groups).toEqual({ system: 2, freshness: 2, broker: 1, hidden: 1 });
    expect(groups.system).toBe(splitChecks(checks).other.length);
    expect(groups.system + groups.freshness + groups.broker + groups.hidden).toBe(checks.length);
    expect(checkGroupsText(groups)).toBe(
      'Counted: 2 system checks, 2 tickers in Data freshness, 1 broker gateway in Broker gateways and 1 idle check not listed.',
    );
  });

  it('says nothing when every check is a system check', () => {
    expect(checkGroupsText(checkGroups([check('stuck_ticks', true)]))).toBeNull();
  });

  it('reads well with a single other group', () => {
    expect(checkGroupsText({ system: 0, freshness: 1, broker: 0, hidden: 0 })).toBe(
      'Counted: 1 ticker in Data freshness.',
    );
  });
});

describe('checkState (F4)', () => {
  it('maps checks onto passed, failed and not run', () => {
    expect(checkState({ name: 'stuck_ticks', ok: true, detail: 'none' })).toBe('passed');
    expect(checkState({ name: 'stuck_ticks', ok: false, detail: 'running > 30m: t9' })).toBe(
      'failed',
    );
    expect(checkState({ name: 'price_check', ok: true, detail: 'not run yet' })).toBe('not_run');
    expect(checkState({ name: 'var_violations', ok: true, detail: 'not enough days yet' })).toBe(
      'not_run',
    );
  });
});

describe('schedulerCheck (F6)', () => {
  const when = (iso: string) => `at:${iso.slice(11, 16)}`;
  const now = Date.parse('2026-09-28T12:00:00Z');
  const tick = { action: 'tick', next_run_at: '2026-09-28T20:45:00Z' };

  it('passes while a scheduler runs, naming the next trading run', () => {
    const c = schedulerCheck({ hosted: false, running: true, jobs: [tick] }, when, now);
    expect(c.state).toBe('passed');
    expect(c.detail).toBe('Running. The next trading run is at at:20:45.');
    expect(c.headline).toBeNull();
  });

  it('passes when the server hosts it', () => {
    expect(schedulerCheck({ hosted: true, jobs: [tick] }, when, now).state).toBe('passed');
  });

  it('says not checked, never stopped, when the heartbeat could not be read', () => {
    const c = schedulerCheck({ hosted: false, running: null, jobs: [tick] }, when, now);
    expect(c.state).toBe('not_run');
    expect(c.headline).toBeNull();
  });

  it('fails critically when no scheduler runs and a trading run waits', () => {
    const c = schedulerCheck({ hosted: false, running: false, jobs: [tick] }, when, now);
    expect(c).toMatchObject({ state: 'failed', level: 'critical', label: 'Stopped' });
    expect(c.headline).toBe('Scheduler stopped: the at:20:45 trading run will not fire');
  });

  it('only warns when no trading run is scheduled', () => {
    const c = schedulerCheck({ hosted: false, running: false, jobs: [] }, when, now);
    expect(c).toMatchObject({ state: 'failed', level: 'warning' });
  });

  it('is not run when the schedule could not be read or says nothing', () => {
    expect(schedulerCheck(null, when, now).state).toBe('not_run');
    expect(schedulerCheck({ hosted: false, jobs: [tick] }, when, now).state).toBe('not_run');
  });
});

describe('lastRunAge (F39)', () => {
  const day = (iso: string) => iso.slice(0, 10);

  it('states the age and warns after more than one trading day', () => {
    const run = { as_of: '2026-11-09', started_at: '2026-11-09T21:00:00Z' };
    const r = lastRunAge(run, day, new Date('2026-12-05T12:00:00Z'));
    expect(r.text).toBe('2026-11-09, 25 days ago');
    expect(r.late).toBe(true);
  });

  it('does not warn over a weekend', () => {
    const run = { started_at: '2026-12-04T21:00:00Z' };
    expect(lastRunAge(run, day, new Date('2026-12-06T12:00:00Z')).late).toBe(false);
  });

  it('says when there is no run yet', () => {
    expect(lastRunAge(null, day).text).toBe('No trading run yet');
  });

  it('counts weekdays only', () => {
    expect(
      weekdaysBetween(new Date('2026-12-04T00:00:00Z'), new Date('2026-12-07T00:00:00Z')),
    ).toBe(1);
  });
});

describe('notification delivery checks', () => {
  it('names each one, its limit and its detail in plain words', () => {
    expect(checkTitle('notification_backlog')).toBe('Notifications waiting');
    expect(checkTitle('notification_worker')).toBe('Notification sender');
    expect(checkTitle('notification_dead')).toBe('Notifications given up');
    const says = (name: string, detail: string) => plainDetail(check(name, false, detail));
    expect(says('notification_backlog', '3 notifications waiting over 5 min')).toBe(
      '3 notifications waiting over 5 minutes.',
    );
    expect(says('notification_backlog', '0 notifications waiting over 5 min')).toBe('None.');
    expect(says('notification_worker', 'a delivery worker is sending')).toBe('Running.');
    expect(says('notification_worker', 'no delivery worker has run here yet')).toBe(
      'It has not run here yet.',
    );
    expect(says('notification_worker', 'a delivery worker last ran at 2026-12-13 09:00 UTC')).toBe(
      'It last ran at 2026-12-13 09:00 UTC.',
    );
    expect(says('notification_dead', 'given up in the last 24 h: email 2, webpush 1')).toBe(
      'Given up: email 2, webpush 1.',
    );
    // REQ-NOTIF-OPS-3
    expect(checkTitle('notification_stalled')).toBe('Notifications stalled');
    expect(says('notification_stalled', 'deliveries go out')).toBe('Alerts go out.');
    expect(
      says('notification_stalled', 'nothing delivered for 30 min while 4 notifications waited'),
    ).toBe('Nothing went out for 30 minutes while 4 notifications waited.');
    expect(says('notification_dead', 'given up in the last 24 h: none')).toBe('None.');
  });

  it('shows a check the server marks as a warning as one', () => {
    const dead = { ...check('notification_dead', false), warning: true };
    expect(checkLevel(dead)).toBe('warning');
    expect(checkLevel(check('notification_worker', false))).toBe('critical');
  });
});

describe('degradedTitle', () => {
  it('names each degraded block in plain words', () => {
    const blocks: DegradedBlockView['block'][] = [
      'backfill_status',
      'state_queries',
      'assistant_model',
      'lab_job',
      'backfill',
      'lab',
      'notifications',
      'streaming',
    ];
    expect(blocks.map(degradedTitle)).toEqual([
      'Backfill status',
      'State database',
      'Assistant model',
      'Lab job',
      'Backfill',
      'Lab',
      'Notifications',
      'Intraday engine',
    ]);
  });
});

describe('how the install runs', () => {
  it('names each check and says what it watches', () => {
    const titles = {
      scheduler_heartbeat: 'Scheduler heartbeat',
      missed_fires: 'Late scheduled runs',
      outside_watch: 'Outside check',
      access_rates: 'Sign-ups and failed sign-ins',
      vendor_budget: 'Data calls left today',
      deploys: 'Automatic updates',
      mail_domain: 'Mail address setup',
      signup_email: 'Sign-up email',
      signup_waiting: 'Accounts waiting',
      offsite_immutable: 'Locked off-site copy',
      power: 'Power',
      disk_encryption: 'Disk encryption',
    };
    for (const [id, title] of Object.entries(titles)) {
      expect(checkTitle(id)).toBe(title);
      expect(checkMeaning(id)).toBeTruthy();
    }
  });
});

describe('data checks', () => {
  const check = (name: string, detail: string, ok = true) => ({ name, ok, detail, warning: false });

  it('names each scheduled data job and says when it last worked', () => {
    expect(checkTitle('data_job:ingest_prices')).toBe('Scheduled update: ingest prices');
    const old = check(
      'data_job:ingest_metadata',
      'last success 2026-04-02 22:00 UTC (9d old, max 4d)',
      false,
    );
    expect(checkLevel(old)).toBe('warning');
    expect(plainDetail(old)).toBe('Last worked 9d ago.');
  });

  it('says in plain words that the backfill hangs or the data file does not open', () => {
    const stalled = check(
      'backfill_stalled',
      'running, but nothing was stored for 95 min (limit 90 min)',
      false,
    );
    expect(checkLevel(stalled)).toBe('critical');
    expect(plainDetail(stalled)).toBe('Running, but nothing was stored for 95 minutes.');
    expect(checkTitle('lake_open')).toBe('Market data file');
    expect(degradedTitle('lake')).toBe('Market data file');
  });
});

describe('a fresh install (REQ-OPS-HLT-17)', () => {
  const noData: HealthCheckView = {
    name: 'freshness:AAPL.US',
    ok: false,
    warning: true,
    detail:
      'no data yet: run the first data update (Data > Updates in the console, or stonks ingest prices)',
  };

  it('is not red: the ticker has not run yet', () => {
    expect(checkLevel(noData)).toBe('good');
    expect(checkState(noData)).toBe('not_run');
    expect(checkPill(noData)).toEqual({ label: 'No data yet', tone: 'neutral' });
  });

  it('says the next step', () => {
    expect(plainDetail(noData)).toBe('No data yet. Next step: run the first data update.');
  });

  it('marks the freshness row as no data yet', () => {
    const { freshness } = splitChecks([noData]);
    expect(freshness[0].noData).toBe(true);
  });
});

describe('the clock check (REQ-OPS-DEP-22)', () => {
  it('has a title and a meaning', () => {
    expect(checkTitle('clock')).toBe('Server clock');
    expect(checkMeaning('clock')).toContain('time server');
  });
});

describe('the disk encryption check (REQ-QUAL-THR-3)', () => {
  it('says what to do when a disk is open, and that all is well when none is', () => {
    const check = { name: 'disk_encryption', ok: false, detail: 'x', warning: true };
    expect(checkMeaning('disk_encryption')).toContain('encrypted');
    expect(plainDetail(check)).toContain('Turn on BitLocker');
    expect(plainDetail({ ...check, ok: true })).toBe(
      'The disks that hold your data are encrypted.',
    );
  });
});

describe('reportAge (REQ-OPS-HLT-18)', () => {
  const at = '2026-12-18T12:00:00Z';
  const now = Date.parse(at);

  it('is fresh within 10 minutes', () => {
    expect(reportAge(at, now + 9 * 60_000, false).stale).toBe(false);
  });

  it('is stale after 10 minutes', () => {
    const age = reportAge(at, now + 11 * 60_000, false);
    expect(age.stale).toBe(true);
    expect(age.reason).toBe('old');
  });

  it('is stale when the server cannot be reached', () => {
    const age = reportAge(at, now + 60_000, true);
    expect(age.stale).toBe(true);
    expect(age.reason).toBe('unreachable');
  });

  it('is stale with no report and no server', () => {
    expect(reportAge(null, now, true)).toEqual({ stale: true, reason: 'unreachable' });
  });
});
