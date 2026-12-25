import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import type { FlowTrace, FlowValues } from '../../../api/models';
import { provideApi } from '../../../api/provide-api';
import { CATALOGUE, dipFlow } from '../../../../testing/block-fixtures';
import { nextRequest, tick } from '../../../../testing/http';
import { FlowDay } from './flow-day';
import { FlowEditor } from './flow-editor';
import { FlowLive, SETTLE_MS } from './flow-live';

const DRAFT = 'draft_abc123';
const FLOW_URL = `/api/studio/drafts/${DRAFT}/flow`;
const VALUES_URL = `${FLOW_URL}/values`;

const TRACE: FlowTrace = {
  decision: 'bought',
  path: ['names', 'rsi14', 'sma50', 'close', 'buy', 'hold', 'size'],
  steps: [
    { id: 'names', said: 'value', text: { en: 'AAA.US was one of the 20 stocks shown.', el: '' } },
    { id: 'rsi14', said: 'value', text: { en: 'RSI was 27.4.', el: '' } },
    { id: 'sma50', said: 'value', text: { en: 'The average was 148.1.', el: '' } },
    { id: 'close', said: 'value', text: { en: 'The price was 152.3.', el: '' } },
    {
      id: 'buy',
      said: 'yes',
      text: { en: 'RSI was 27.4, under your limit of 30. It said yes.', el: '' },
    },
    {
      id: 'hold',
      said: 'value',
      text: { en: 'It was first of 3 candidates for 2 free places.', el: '' },
    },
    { id: 'size', said: 'value', text: { en: 'Each held stock gets 20%.', el: '' } },
  ],
  sentence: {
    en: 'Bought because RSI was 27.4, under your limit of 30. It was first of 3 candidates for 2 free places.',
    el: '',
  },
  first_no: null,
};

function values(over: Partial<FlowValues> = {}): FlowValues {
  return {
    status: 'ready',
    revision: 'rev1',
    ticker: 'AAA.US',
    day: '2026-03-30',
    practice_end: '2026-03-31',
    days: ['2026-03-27', '2026-03-30'],
    names: [{ ticker: 'AAA.US', chosen_by: 'stonks', has_bars: true }],
    shown: 1,
    total: 40,
    missing: [],
    blocks: [{ id: 'rsi14', kind: 'number', current: 27.4, chart: [31, 27.4] }],
    prices: [150, 152.3],
    previous_signal: '2026-03-02',
    next_signal: '2026-03-31',
    trace: TRACE,
    ...over,
  };
}

describe('FlowDay', () => {
  let live: FlowLive;
  let controller: HttpTestingController;

  beforeEach(async () => {
    TestBed.configureTestingModule({
      imports: [FlowDay],
      providers: [...provideApi(), provideHttpClientTesting(), FlowEditor, FlowLive],
    });
    const editor = TestBed.inject(FlowEditor);
    live = TestBed.inject(FlowLive);
    controller = TestBed.inject(HttpTestingController);
    const opening = editor.open(DRAFT);
    (await nextRequest(controller, FLOW_URL)).flush(dipFlow());
    (await nextRequest(controller, '/api/studio/blocks')).flush(CATALOGUE);
    await opening;
    TestBed.tick();
  });

  afterEach(() => controller.verify());

  async function answer(over: Partial<FlowValues> = {}) {
    await tick(SETTLE_MS + 5);
    const req = await nextRequest(controller, VALUES_URL, 'POST');
    req.flush(values(over));
    await tick();
    return req.request.body;
  }

  function render() {
    const fixture = TestBed.createComponent(FlowDay);
    fixture.detectChanges();
    return { fixture, el: fixture.nativeElement as HTMLElement };
  }

  it('asks for a trade of a test with its names, the day it filled and what came next (REQ-FLOW-TRACE-2, REQ-FLOW-TRACE-5)', async () => {
    await answer();
    live.explain({ test: 'job1', ticker: 'BBB.US', bought: '2026-03-31' });
    TestBed.tick();
    const body = await answer({
      ticker: 'BBB.US',
      test: 'job1',
      later: { days: ['2026-03-31'], prices: [153] },
    });
    expect(body).toEqual({
      ticker: 'BBB.US',
      day: null,
      later: true,
      test: 'job1',
      bought: '2026-03-31',
    });
    expect([...(live.path() ?? [])]).toEqual(TRACE.path);
  });

  it('says why in one sentence and lists the same path in order (REQ-FLOW-TRACE-2)', async () => {
    await answer();
    const { fixture, el } = render();
    expect(el.querySelector('.sentence')?.textContent).toContain('Bought because RSI was 27.4');
    const names = [...el.querySelectorAll('.path .step')].map((li) => li.textContent ?? '');
    expect(names).toHaveLength(TRACE.path.length);
    expect(names[4]).toContain('It said yes.');
    const opened: string[] = [];
    fixture.componentInstance.opened.subscribe((id) => opened.push(id));
    el.querySelectorAll<HTMLButtonElement>('.path .step-open')[1].click();
    expect(opened).toEqual(['rsi14']);
  });

  it('says the reason aloud for another day, not after an edit, which has its own summary (REQ-FLOW-A11Y-4)', async () => {
    await answer();
    const { fixture, el } = render();
    const live$ = () => el.querySelector('.sentence')?.getAttribute('aria-live');
    live.goToDay('2026-03-27');
    TestBed.tick();
    await answer({ day: '2026-03-27' });
    fixture.detectChanges();
    expect(live$()).toBe('polite');
    TestBed.inject(FlowEditor).announcement.set('Saved. Ready to test.');
    TestBed.tick();
    live.refresh();
    await answer();
    fixture.detectChanges();
    expect(live$()).toBe('off');
  });

  it('marks the days the buy rule said yes under the price, and says how many (REQ-FLOW-TRACE-4)', async () => {
    const said = (chart: (boolean | null)[]) => ({
      blocks: [{ id: 'buy', kind: 'yes_no' as const, current: chart.at(-1), chart }],
    });
    await answer({
      days: ['2026-03-26', '2026-03-27', '2026-03-30'],
      prices: [149, 150, 152.3],
      ...said([true, null, true]),
    });
    const { fixture, el } = render();
    expect(el.querySelectorAll('rect.signal')).toHaveLength(2);
    expect(el.querySelector('.marks')?.textContent).toContain(
      'Marked: the 2 of 3 days the buy rule said yes.',
    );
    // Days in a row are one bar.
    live.refresh();
    await answer({
      days: ['2026-03-26', '2026-03-27', '2026-03-30'],
      prices: [149, 150, 152.3],
      ...said([true, true, false]),
    });
    fixture.detectChanges();
    expect(el.querySelectorAll('rect.signal')).toHaveLength(1);
    expect(el.querySelector('.marks')?.textContent).toContain('the 2 of 3 days');
    live.refresh();
    await answer(said([false, false]));
    fixture.detectChanges();
    expect(el.querySelectorAll('rect.signal')).toHaveLength(0);
    expect(el.querySelector('.marks')?.textContent).toContain(
      'The buy rule said yes on none of these 2 days.',
    );
    // A chart for other days marks nothing, so no mark ever stands under a wrong day.
    live.refresh();
    await answer(said([true]));
    fixture.detectChanges();
    expect(el.querySelector('.marks')).toBeNull();
  });

  it('lights the path on the map only while asked to', async () => {
    await answer();
    expect(live.path()).toBeNull();
    const { fixture, el } = render();
    const light = [...el.querySelectorAll<HTMLButtonElement>('.why button')][0];
    light.click();
    fixture.detectChanges();
    expect(live.path()?.has('buy')).toBe(true);
    expect(light.getAttribute('aria-pressed')).toBe('true');
  });

  it('steps to the next signal and back, which drops a trade’s fill day (REQ-FLOW-TRACE-4)', async () => {
    await answer();
    const { el } = render();
    const [before, next] = [...el.querySelectorAll<HTMLButtonElement>('.moves button')];
    next.click();
    TestBed.tick();
    expect((await answer()).day).toBe('2026-03-31');
    before.click();
    TestBed.tick();
    const body = await answer();
    expect(body.day).toBe('2026-03-02');
    expect(body.bought).toBeUndefined();
  });

  it('shows what happened next only when asked, for free (REQ-FLOW-TRACE-5)', async () => {
    await answer();
    const { fixture, el } = render();
    expect(el.querySelector('polyline.after')).toBeNull();
    el.querySelector<HTMLButtonElement>('.next')!.click();
    TestBed.tick();
    expect((await answer({ later: { days: ['2026-03-31'], prices: [149] } })).later).toBe(true);
    fixture.detectChanges();
    expect(el.querySelector('polyline.after')).not.toBeNull();
    expect(el.querySelector('svg.plot')?.getAttribute('aria-label')).toContain(
      'the last day shown',
    );
  });

  it('marks the step that stopped every stock (REQ-FLOW-TRACE-3)', async () => {
    await answer({
      trace: { ...TRACE, decision: 'not_bought', first_no: 'buy' },
      stopped_by: {
        id: 'buy',
        text: { en: 'In the 2 days shown, this never said yes for any of these 1 stocks.', el: '' },
      },
    });
    const { el } = render();
    expect(el.querySelector('.stopped')?.textContent).toContain('never said yes');
    expect(el.querySelector('.path .first-no')?.textContent).toContain('It said yes.');
  });
});
