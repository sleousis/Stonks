import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import type { FlowValues } from '../../../api/models';
import { provideApi } from '../../../api/provide-api';
import { CATALOGUE, dipFlow } from '../../../../testing/block-fixtures';
import { nextRequest, tick } from '../../../../testing/http';
import { FlowEditor } from './flow-editor';
import { FETCH_POLL_MS, FlowLive, SETTLE_MS, STEP_SETTLE_MS, WAIT_AGAIN_MS } from './flow-live';

const DRAFT = 'draft_abc123';
const FLOW_URL = `/api/studio/drafts/${DRAFT}/flow`;
const VALUES_URL = `${FLOW_URL}/values`;

function values(revision: string, over: Partial<FlowValues> = {}): FlowValues {
  return {
    status: 'ready',
    revision,
    ticker: 'AAA.US',
    day: '2026-03-31',
    days: ['2026-03-30', '2026-03-31'],
    names: [{ ticker: 'AAA.US', chosen_by: 'stonks', has_bars: true }],
    shown: 1,
    total: 40,
    missing: [],
    blocks: [{ id: 'rsi14', kind: 'number', current: 28.5, chart: [31, 28.5] }],
    ...over,
  };
}

describe('FlowLive', () => {
  let editor: FlowEditor;
  let live: FlowLive;
  let controller: HttpTestingController;

  beforeEach(async () => {
    TestBed.configureTestingModule({
      providers: [...provideApi(), provideHttpClientTesting(), FlowEditor, FlowLive],
    });
    editor = TestBed.inject(FlowEditor);
    live = TestBed.inject(FlowLive);
    controller = TestBed.inject(HttpTestingController);
    const opening = editor.open(DRAFT);
    (await nextRequest(controller, FLOW_URL)).flush(dipFlow());
    (await nextRequest(controller, '/api/studio/blocks')).flush(CATALOGUE);
    await opening;
    TestBed.tick();
  });

  afterEach(() => controller.verify());

  async function ask() {
    await tick(SETTLE_MS + 5);
    return nextRequest(controller, VALUES_URL, 'POST');
  }

  it('asks for the values once the flow opens, and shows each block’s value (REQ-FLOW-LIVE-1)', async () => {
    const req = await ask();
    expect(req.request.body).toEqual({ ticker: null, day: null });
    req.flush(values('rev1'));
    await tick();
    expect(live.state()).toBe('ready');
    expect(live.byId().get('rsi14')?.current).toBe(28.5);
    expect(live.stale()).toBe(false);
  });

  it('greys the values while a change is on its way, and says why (REQ-FLOW-LIVE-2)', async () => {
    (await ask()).flush(values('rev1'));
    await tick();
    live.ticker.set('BBB.US');
    TestBed.tick();
    expect(live.stale()).toBe(true);
    expect(live.staleWords()).toContain('Updating');
    (await ask()).flush(values('rev1', { ticker: 'BBB.US' }));
    await tick();
    expect(live.stale()).toBe(false);
    expect(live.answer()?.ticker).toBe('BBB.US');
  });

  it('drops an older answer that arrives after a newer question (REQ-FLOW-LIVE-6)', async () => {
    (await ask()).flush(values('rev1'));
    await tick();
    live.ticker.set('OLD.US');
    TestBed.tick();
    const older = await ask();
    live.ticker.set('NEW.US');
    TestBed.tick();
    const newer = await ask();
    newer.flush(values('rev1', { ticker: 'NEW.US' }));
    await tick();
    older.flush(values('rev1', { ticker: 'OLD.US' }));
    await tick();
    expect(live.answer()?.ticker).toBe('NEW.US');
  });

  it('says the values are waiting and asks again, the editor untouched (REQ-FLOW-LIVE-10)', async () => {
    (await ask()).flush(
      values('rev1', {
        status: 'waiting',
        message: { en: 'Values are waiting for a free moment.', el: '' },
      }),
    );
    await tick();
    expect(live.state()).toBe('waiting');
    expect(live.staleWords()).toBe('Values are waiting for a free moment.');
    expect(editor.saving()).toBe(false);
    await tick(WAIT_AGAIN_MS + 5);
    (await nextRequest(controller, VALUES_URL, 'POST')).flush(values('rev1'));
    await tick();
    expect(live.state()).toBe('ready');
  });

  it('keeps at most five names of your own, in capitals (REQ-FLOW-LIVE-9)', async () => {
    (await ask()).flush(values('rev1'));
    await tick();
    live.addOwn('a.us, b.us c.us;d.us e.us f.us');
    expect(live.own()).toEqual(['A.US', 'B.US', 'C.US', 'D.US', 'E.US']);
    expect(live.leftOut()).toBe('The list is full. Left out: F.US.');
    TestBed.tick();
    const req = await ask();
    expect(req.request.body.own).toHaveLength(5);
    req.flush(values('rev1'));
    await tick();
  });

  it('fetches the missing names as one job and asks again when it is done (REQ-FLOW-LIVE-8)', async () => {
    (await ask()).flush(values('rev1', { missing: ['NOPE.US'] }));
    await tick();
    const fetching = live.fetchMissing();
    const req = await nextRequest(controller, `${VALUES_URL}/fetch`, 'POST');
    expect(req.request.body).toEqual({ tickers: ['NOPE.US'], day: '2026-03-31' });
    req.flush({ id: 'job1', kind: 'lab_ensure', status: 'queued' });
    await fetching;
    expect(live.fetching()).toBe(true);
    await tick(2005);
    (await nextRequest(controller, '/api/jobs/job1')).flush({
      id: 'job1',
      kind: 'lab_ensure',
      status: 'succeeded',
    });
    await tick();
    expect(live.fetching()).toBe(false);
    (await nextRequest(controller, VALUES_URL, 'POST')).flush(values('rev1'));
    await tick();
    expect(live.fetched()).toContain('prices are in');
  });

  it('never says the prices are in for a name the download found nothing for', async () => {
    (await ask()).flush(values('rev1', { missing: ['NEW.US', 'NOPE.US'] }));
    await tick();
    const fetching = live.fetchMissing();
    (await nextRequest(controller, `${VALUES_URL}/fetch`, 'POST')).flush({
      id: 'job1',
      kind: 'lab_ensure',
      status: 'queued',
    });
    await fetching;
    await tick(FETCH_POLL_MS + 5);
    (await nextRequest(controller, '/api/jobs/job1')).flush({
      id: 'job1',
      kind: 'lab_ensure',
      status: 'succeeded',
    });
    await tick();
    (await ask()).flush(values('rev1', { missing: ['NOPE.US'] }));
    await tick();
    expect(live.fetched()).toBe(
      'No prices came for NOPE.US. Check the spelling, or pick a later day.',
    );
  });

  it('marks only the blocks whose value changed once values settle (REQ-FLOW-MAP-7)', async () => {
    (await ask()).flush(
      values('rev1', {
        blocks: [
          { id: 'rsi14', kind: 'number', current: 28.5, chart: [31, 28.5] },
          { id: 'sma50', kind: 'number', current: 101, chart: [100, 101] },
        ],
      }),
    );
    await tick();
    expect(live.flashes()).toBe(0);
    expect(live.changed().size).toBe(0);
    live.ticker.set('BBB.US');
    TestBed.tick();
    (await ask()).flush(
      values('rev1', {
        ticker: 'BBB.US',
        blocks: [
          { id: 'rsi14', kind: 'number', current: 44.1, chart: [40, 44.1] },
          { id: 'sma50', kind: 'number', current: 101, chart: [100, 101] },
        ],
      }),
    );
    await tick();
    expect(live.flashes()).toBe(1);
    expect([...live.changed()]).toEqual(['rsi14']);
  });

  it('says one summary once the values settle after an edit, never one per block (REQ-FLOW-A11Y-4)', async () => {
    (await ask()).flush(values('rev1', { summary: { buy: 5, of: 20, ticker_says_buy: false } }));
    await tick();
    expect(live.spoken()).toBe('');
    // An edit is saved: the editor's own words wait for the values.
    editor.flow.update((f) => (f ? { ...f, revision: 'rev2' } : f));
    editor.announcement.set('Saved. Ready to test.');
    TestBed.tick();
    expect(live.spoken()).toBe('');
    (await ask()).flush(values('rev2', { summary: { buy: 2, of: 20, ticker_says_buy: false } }));
    await tick();
    expect(live.spoken()).toBe('Saved. Ready to test. Updated. 2 of 20 stocks say buy, was 5.');
  });

  it('still says the change when the values do not come (REQ-FLOW-A11Y-4)', async () => {
    (await ask()).flush(values('rev1'));
    await tick();
    editor.flow.update((f) => (f ? { ...f, revision: 'rev2' } : f));
    editor.announcement.set('Saved. Ready to test.');
    TestBed.tick();
    (await ask()).flush({ detail: 'down' }, { status: 400, statusText: 'Bad Request' });
    await tick();
    expect(live.spoken()).toBe('Saved. Ready to test.');
  });

  it('greys the values and never says "Updating" once a newer answer failed (REQ-FLOW-LIVE-2)', async () => {
    (await ask()).flush(values('rev1'));
    await tick();
    expect(live.stale()).toBe(false);
    live.ticker.set('BBB.US');
    TestBed.tick();
    expect(live.staleWords()).toContain('Updating');
    (await ask()).flush({ title: 'x', status: 500 }, { status: 500, statusText: 'x' });
    await tick();
    expect(live.state()).toBe('failed');
    // Still the old stock's values, so they stay grey, beside the reason and Retry.
    expect(live.stale()).toBe(true);
    expect(live.staleWords()).toBe('');
  });

  it('steps one trading day back and one forward, never past the practice end (REQ-FLOW-PHONE-3)', async () => {
    (await ask()).flush(
      values('rev1', {
        day: '2026-03-30',
        days: ['2026-03-26', '2026-03-27', '2026-03-30'],
        practice_end: '2026-03-31',
        next_day: '2026-03-31',
      }),
    );
    await tick();
    expect(live.canStepBack()).toBe(true);
    live.stepDay(-1);
    expect(live.day()).toBe('2026-03-27');
    TestBed.tick();
    (await ask()).flush(
      values('rev1', {
        day: '2026-03-27',
        days: ['2026-03-26', '2026-03-27'],
        practice_end: '2026-03-31',
        next_day: '2026-03-30',
      }),
    );
    await tick();
    // Friday to Monday: a weekend has no candles.
    live.stepDay(1);
    expect(live.day()).toBe('2026-03-30');
    TestBed.tick();
    (await ask()).flush(
      values('rev1', { day: '2026-03-31', days: ['2026-03-31'], practice_end: '2026-03-31' }),
    );
    await tick();
    expect(live.canStepForward()).toBe(false);
  });

  it('steps over a holiday to the next day with a price, also while an answer is on its way', async () => {
    (await ask()).flush(
      values('rev1', {
        day: '2026-04-02',
        days: ['2026-04-01', '2026-04-02'],
        practice_end: '2026-04-30',
        next_day: '2026-04-07',
      }),
    );
    await tick();
    // Good Friday and Easter Monday: a weekday with no candle would answer with Thursday again.
    live.stepDay(1);
    expect(live.day()).toBe('2026-04-07');
    TestBed.tick();
    // Pressed again before the answer: past the days known, the next weekday.
    expect(live.canStepForward()).toBe(true);
    live.stepDay(1);
    expect(live.day()).toBe('2026-04-08');
    TestBed.tick();
    (await ask()).flush(
      values('rev1', { day: '2026-04-08', days: ['2026-04-07', '2026-04-08'], next_day: null }),
    );
    await tick();
    expect(live.canStepForward()).toBe(false);
  });

  it('gives Fetch data back when its job is gone, and after a break only once it lasts', async () => {
    (await ask()).flush(values('rev1', { missing: ['NOPE.US'] }));
    await tick();
    const fetching = live.fetchMissing();
    (await nextRequest(controller, `${VALUES_URL}/fetch`, 'POST')).flush({
      id: 'job1',
      kind: 'lab_ensure',
      status: 'queued',
    });
    await fetching;
    await tick(FETCH_POLL_MS + 5);
    (await nextRequest(controller, '/api/jobs/job1')).flush(null, {
      status: 503,
      statusText: 'Unavailable',
    });
    await tick();
    expect(live.fetching()).toBe(true);
    await tick(FETCH_POLL_MS + 5);
    (await nextRequest(controller, '/api/jobs/job1')).flush(
      { title: 'Not found', status: 404, detail: 'no job', code: 'not_found' },
      { status: 404, statusText: 'Not Found' },
    );
    await tick();
    expect(live.fetching()).toBe(false);
    expect(live.fetched()).toContain('lost sight of this download');
    (await ask()).flush(values('rev1'));
    await tick();
  });

  it('asks for a new day at once, and one question for a run of quick steps (REQ-FLOW-TRACE-4)', async () => {
    expect(STEP_SETTLE_MS).toBeLessThan(100);
    (await ask()).flush(
      values('rev1', {
        day: '2026-03-31',
        days: ['2026-03-26', '2026-03-27', '2026-03-30', '2026-03-31'],
      }),
    );
    await tick();
    // A held arrow key on the slider: three days in a row, one question.
    live.goToDay('2026-03-30');
    TestBed.tick();
    live.goToDay('2026-03-27');
    TestBed.tick();
    live.goToDay('2026-03-26');
    TestBed.tick();
    await tick(STEP_SETTLE_MS + 5);
    const req = await nextRequest(controller, VALUES_URL, 'POST');
    expect(req.request.body.day).toBe('2026-03-26');
    req.flush(values('rev1', { day: '2026-03-26', days: ['2026-03-26'] }));
    await tick();
    expect(live.answer()?.day).toBe('2026-03-26');
    // Other changes still wait for the next one.
    live.ticker.set('BBB.US');
    TestBed.tick();
    await tick(STEP_SETTLE_MS + 5);
    controller.expectNone((r) => r.url === VALUES_URL);
    (await ask()).flush(values('rev1', { ticker: 'BBB.US' }));
    await tick();
  });
});
