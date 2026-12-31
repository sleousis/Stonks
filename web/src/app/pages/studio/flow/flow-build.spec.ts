import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ApplicationRef, Component, inject } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';

import type { FlowValues } from '../../../api/models';
import { provideApi } from '../../../api/provide-api';
import { CATALOGUE, dipFlow, saved } from '../../../../testing/block-fixtures';
import { MEANING_OPS, type MeaningOp } from '../../../../testing/edit-walk';
import { nextRequest, tick } from '../../../../testing/http';
import { FlowBuild, VIEW_KEY } from './flow-build';
import { FlowEditor } from './flow-editor';
import { SETTLE_MS } from './flow-live';
import type { FlowEdit } from './flow-model';
import { FlowWhy } from './flow-why';

const DRAFT = 'draft_abc123';
const EDIT_URL = `/api/studio/drafts/${DRAFT}/flow/edits`;

@Component({
  selector: 'app-host',
  imports: [FlowBuild],
  providers: [FlowEditor],
  template: `<app-flow-build />`,
})
class Host {
  readonly editor = inject(FlowEditor);
}

function stubWidth(wide: boolean): void {
  (globalThis as { matchMedia?: unknown }).matchMedia = () => ({
    matches: wide,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  });
}

describe('FlowBuild, the step list', () => {
  let fixture: ComponentFixture<Host>;
  let controller: HttpTestingController;
  let el: HTMLElement;

  async function setup(wide = true): Promise<void> {
    stubWidth(wide);
    // These walk the step list; the map has its own spec.
    localStorage.setItem(VIEW_KEY, 'steps');
    TestBed.configureTestingModule({
      imports: [Host],
      providers: [...provideApi(), provideHttpClientTesting(), FlowWhy],
    });
    controller = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(Host);
    el = fixture.nativeElement;
    const opening = fixture.componentInstance.editor.open(DRAFT);
    (await nextRequest(controller, `/api/studio/drafts/${DRAFT}/flow`)).flush(dipFlow());
    (await nextRequest(controller, '/api/studio/blocks')).flush(CATALOGUE);
    await opening;
    await settle();
  }

  afterEach(() => {
    delete (globalThis as { matchMedia?: unknown }).matchMedia;
    localStorage.removeItem(VIEW_KEY);
    localStorage.removeItem(`${VIEW_KEY}.narrow`);
    // Block values are asked for on their own: they are tested where they are drawn.
    controller.match((r) => r.url.endsWith('/flow/values'));
    controller.verify();
  });

  async function settle(): Promise<void> {
    for (let i = 0; i < 3; i++) {
      await tick(2);
      fixture.detectChanges();
      TestBed.inject(ApplicationRef).tick();
    }
  }

  /** The next edit sent, answered with no undo. */
  async function sent(): Promise<FlowEdit[]> {
    const req = await nextRequest(controller, EDIT_URL, 'POST');
    const body = req.request.body as { edits: FlowEdit[] };
    req.flush(saved(fixture.componentInstance.editor.flow()!, [{ op: 'set_text', name: 'x' }]));
    await settle();
    return body.edits;
  }

  function row(name: string): HTMLButtonElement {
    const rows = [...el.querySelectorAll<HTMLButtonElement>('.step-main')];
    const found = rows.find((r) => r.querySelector('.step-name')?.textContent?.trim() === name);
    if (!found) throw new Error(`no row ${name}: ${rows.map((r) => r.textContent).join(' | ')}`);
    return found;
  }

  function button(name: string, root: ParentNode = el): HTMLButtonElement {
    const found = [...root.querySelectorAll<HTMLButtonElement>('button')].find(
      (b) => b.textContent?.trim() === name,
    );
    if (!found) throw new Error(`no button ${name}`);
    return found;
  }

  function change(
    control: HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement,
    value: string,
  ) {
    control.value = value;
    control.dispatchEvent(new Event('change'));
  }

  async function open(name: string): Promise<HTMLElement> {
    row(name).click();
    await settle();
    return el.querySelector<HTMLElement>('app-block-form')!;
  }

  it('shows the day of a block’s value as a word and a figure date (REQ-FLOW-LIVE-1)', async () => {
    await setup();
    const flow = fixture.componentInstance.editor.flow()!;
    await tick(SETTLE_MS + 5);
    (await nextRequest(controller, `/api/studio/drafts/${DRAFT}/flow/values`, 'POST')).flush({
      status: 'ready',
      revision: flow.revision,
      ticker: 'AAA.US',
      day: '2026-03-31',
      days: ['2026-03-30', '2026-03-31'],
      names: [{ ticker: 'AAA.US', chosen_by: 'stonks', has_bars: true }],
      shown: 1,
      total: 1,
      missing: [],
      blocks: [{ id: 'buy', kind: 'yes_no', current: false, chart: [true, false] }],
    });
    await settle();
    const form = await open('Buy when');
    const day = form.querySelector('.value-day')!;
    expect(day.textContent).toMatch(/^\s*On\s+2026-03-31\s*$/);
    expect(day.querySelector('time.value-date')?.getAttribute('datetime')).toBe('2026-03-31');
    expect(form.querySelector('app-block-value .said')?.textContent).toBe('No');
  });

  it('keeps the minus and plus of a limit in use while its values update (REQ-FLOW-A11Y-4, REQ-FLOW-PHONE-4)', async () => {
    await setup();
    const flow = fixture.componentInstance.editor.flow()!;
    await tick(SETTLE_MS + 5);
    const row = { path: 'all[0]', reads: 'rsi14', op: '<', limit: 30 };
    (await nextRequest(controller, `/api/studio/drafts/${DRAFT}/flow/values`, 'POST')).flush({
      status: 'ready',
      revision: flow.revision,
      ticker: 'AAA.US',
      day: '2026-03-31',
      days: ['2026-03-30', '2026-03-31'],
      names: [{ ticker: 'AAA.US', chosen_by: 'stonks', has_bars: true }],
      shown: 1,
      total: 1,
      missing: [],
      blocks: [
        { id: 'rsi14', kind: 'number', current: 35, chart: [28, 35, 41, 60] },
        { id: 'close', kind: 'number', current: 12, chart: [10, 11, 12, 12] },
        {
          id: 'buy',
          kind: 'yes_no',
          current: false,
          chart: [true, false, false, false],
          count: { yes: 0, of: 1 },
          // The second condition compared a price with 11 when these were worked out.
          rows: [row, { path: 'all[1]', reads: 'close', op: '>', limit: 11 }],
        },
      ],
    });
    await settle();
    const form = await open('Buy when');
    const plus = () => form.querySelectorAll<HTMLButtonElement>('app-limit-line .nudge-btn')[1];
    const shown = () => form.querySelector('.nudge-figure')?.textContent?.trim();
    expect(shown()).toBe('30');
    const lines = [...form.querySelectorAll('app-limit-line')];
    const pinned = () => lines.map((l) => l.classList.contains('pinned'));
    expect(pinned()).toEqual([true, false]);
    // Its condition compares two measures now, so its line waits for new values.
    expect(lines[1].querySelector<HTMLButtonElement>('.nudge-btn')!.disabled).toBe(true);
    // The limit of the condition in use is the one a phone's sheet keeps in view.
    form.querySelector<HTMLElement>('[data-focus="rows.1"] select')!.focus();
    await settle();
    expect(pinned()).toEqual([false, true]);
    plus().focus();
    await settle();
    expect(pinned()).toEqual([true, false]);
    plus().click();
    await settle();
    await sent();
    // The values are older than the strategy now, and the next tap still counts.
    expect(form.querySelector('app-limit-line .count')?.classList.contains('stale')).toBe(true);
    expect(plus().disabled).toBe(false);
    const one = shown();
    plus().click();
    await settle();
    expect(shown()).not.toBe(one);
    await sent();
  });

  it('splits the money another way without wiring anything again (REQ-FLOW-BLOCK-8)', async () => {
    await setup();
    const form = await open('Equal parts');
    const picker = form.querySelector<HTMLSelectElement>('#size-kind')!;
    expect([...picker.options].map((o) => o.value)).toEqual([
      'size.equal',
      'size.volatility',
      'size.stop',
      'size.score',
    ]);
    change(picker, 'size.volatility');
    const edits = await sent();
    expect(edits.map((e) => e.op)).toEqual(['remove_block', 'add_block', 'connect']);
    expect(edits[1]).toMatchObject({
      block: { id: 'size', kind: 'size.volatility', in: { picks: 'hold' } },
    });
    expect(edits[2]).toMatchObject({ to: 'out', input: 'weights', from: 'size' });
  });

  it('shows what each held name takes, the biggest first (REQ-FLOW-BLOCK-8)', async () => {
    await setup();
    const flow = fixture.componentInstance.editor.flow()!;
    await tick(SETTLE_MS + 5);
    (await nextRequest(controller, `/api/studio/drafts/${DRAFT}/flow/values`, 'POST')).flush({
      status: 'ready',
      revision: flow.revision,
      ticker: 'AAA.US',
      day: '2026-03-31',
      days: ['2026-03-31'],
      names: [{ ticker: 'AAA.US', chosen_by: 'stonks', has_bars: true }],
      shown: 1,
      total: 1,
      missing: [],
      blocks: [
        {
          id: 'size',
          kind: 'holdings',
          holdings: {
            places: 5,
            held: ['AAA.US', 'BBB.US'],
            weight: 0.2,
            weights: { 'AAA.US': 0.125, 'BBB.US': 0.25 },
          },
        },
      ],
    });
    await settle();
    const form = await open('Equal parts');
    const sizes = [...form.querySelectorAll('.size')].map((s) =>
      s.textContent!.replace(/\s+/g, ' ').trim(),
    );
    expect(sizes).toEqual(['BBB.US25%', 'AAA.US12.5%']);
  });

  /** A ready answer for one stock that was not bought, with the reason. */
  function notBought(revision: string, over: Partial<FlowValues> = {}): FlowValues {
    return {
      status: 'ready',
      revision,
      ticker: 'AAA.US',
      day: '2026-03-31',
      days: ['2026-03-30', '2026-03-31'],
      names: [{ ticker: 'AAA.US', chosen_by: 'stonks', has_bars: true }],
      shown: 1,
      total: 1,
      missing: [],
      blocks: [{ id: 'buy', kind: 'yes_no', current: false, chart: [true, false] }],
      prices: [10, 11],
      trace: {
        decision: 'not_bought',
        path: ['names', 'buy'],
        first_no: 'buy',
        steps: [
          {
            id: 'buy',
            name: { en: 'When', el: '' },
            said: 'no',
            text: { en: 'It said no.', el: '' },
          },
        ],
        sentence: { en: 'Not bought because RSI was 41.', el: '' },
      },
      ...over,
    };
  }

  const VALUES_URL = `/api/studio/drafts/${DRAFT}/flow/values`;

  it('puts the strategy right under the values, and the day view after it, one tap away', async () => {
    await setup();
    const parts = [...el.querySelector('app-flow-build')!.children].map((c) =>
      c.classList.contains('build') ? 'build' : c.tagName.toLowerCase(),
    );
    const at = (name: string) => parts.indexOf(name);
    expect(at('app-values-strip')).toBeLessThan(at('build'));
    expect(at('build')).toBeLessThan(at('app-flow-day'));

    await tick(SETTLE_MS + 5);
    const revision = fixture.componentInstance.editor.flow()!.revision;
    (await nextRequest(controller, VALUES_URL, 'POST')).flush(notBought(revision));
    await settle();
    // The answer in a few words above the strategy, the whole reason under it.
    const strip = el.querySelector<HTMLElement>('app-values-strip')!;
    expect(strip.querySelector('.verdict')?.textContent).toContain('AAA.US was not bought');
    button('See why', strip).click();
    await settle();
    expect(document.activeElement?.id).toBe('day-title');
  });

  it('"Why did it buy this?" goes to the day view once its answer is in (REQ-FLOW-TRACE-2)', async () => {
    await setup();
    await tick(SETTLE_MS + 5);
    const revision = fixture.componentInstance.editor.flow()!.revision;
    (await nextRequest(controller, VALUES_URL, 'POST')).flush(notBought(revision));
    await settle();
    TestBed.inject(FlowWhy).ask({ test: 'job1', ticker: 'BBB.US', bought: '2026-03-31' });
    await settle();
    expect(document.activeElement?.id).not.toBe('day-title');
    await tick(SETTLE_MS + 5);
    (await nextRequest(controller, VALUES_URL, 'POST')).flush(
      notBought(revision, { ticker: 'BBB.US' }),
    );
    await settle();
    expect(document.activeElement?.id).toBe('day-title');
    expect(el.querySelector('app-flow-steps .said-no')?.textContent).toContain('Buy when');
  });

  it('leaves focus alone when the first answer about a trade has no reason', async () => {
    await setup();
    await tick(SETTLE_MS + 5);
    const revision = fixture.componentInstance.editor.flow()!.revision;
    (await nextRequest(controller, VALUES_URL, 'POST')).flush(notBought(revision));
    await settle();
    TestBed.inject(FlowWhy).ask({ test: 'job1', ticker: 'BBB.US', bought: '2026-03-31' });
    await settle();
    await tick(SETTLE_MS + 5);
    (await nextRequest(controller, VALUES_URL, 'POST')).flush(
      notBought(revision, { ticker: 'BBB.US', trace: null }),
    );
    await settle();
    // A later edit brings an answer with a reason: the person is elsewhere by now.
    const form = await open('How hard it fell or rose');
    const period = form.querySelector<HTMLInputElement>('#set-period')!;
    period.focus();
    change(period, '10');
    await sent();
    await tick(SETTLE_MS + 5);
    const now = fixture.componentInstance.editor.flow()!.revision;
    (await nextRequest(controller, VALUES_URL, 'POST')).flush(notBought(now, { ticker: 'BBB.US' }));
    await settle();
    expect(document.activeElement?.id).toBe('set-period');
  });

  it('says a failure once, never beside "Updating" or an old answer (REQ-FLOW-LIVE-2)', async () => {
    await setup();
    await tick(SETTLE_MS + 5);
    const revision = fixture.componentInstance.editor.flow()!.revision;
    (await nextRequest(controller, VALUES_URL, 'POST')).flush(notBought(revision));
    await settle();
    const form = await open('How hard it fell or rose');
    change(form.querySelector<HTMLInputElement>('#set-period')!, '10');
    await sent();
    await tick(SETTLE_MS + 5);
    (await nextRequest(controller, VALUES_URL, 'POST')).flush(
      { title: 'x', status: 500 },
      { status: 500, statusText: 'x' },
    );
    await settle();
    const strip = el.querySelector<HTMLElement>('app-values-strip')!;
    expect(strip.querySelector('[role="alert"]')).not.toBeNull();
    expect(strip.querySelector('.now')?.textContent).not.toContain('Updating');
    expect(strip.querySelector('.verdict')).toBeNull();
  });

  it('keeps the place of the answer while the values update, so nothing jumps (REQ-FLOW-MAP-7)', async () => {
    await setup();
    await tick(SETTLE_MS + 5);
    const revision = fixture.componentInstance.editor.flow()!.revision;
    (await nextRequest(controller, VALUES_URL, 'POST')).flush(notBought(revision));
    await settle();
    const strip = el.querySelector<HTMLElement>('app-values-strip')!;
    const rows = () => strip.querySelectorAll('.line, .now').length;
    const settled = rows();
    const form = await open('How hard it fell or rose');
    change(form.querySelector<HTMLInputElement>('#set-period')!, '10');
    await sent();
    // "Updating" takes the place of the old answer, which is never shown as current.
    expect(strip.querySelector('.now')?.textContent).toContain('Updating the values');
    expect(strip.querySelector('.verdict')).toBeNull();
    expect(rows()).toBe(settled);
    // Only the one summary after an edit is said aloud (REQ-FLOW-A11Y-4).
    expect(strip.querySelector('[role="status"]')?.textContent?.trim()).toBe('');
  });

  it('asks for a stock of your own only when you want one (REQ-FLOW-LIVE-9)', async () => {
    await setup();
    await tick(SETTLE_MS + 5);
    const revision = fixture.componentInstance.editor.flow()!.revision;
    (await nextRequest(controller, VALUES_URL, 'POST')).flush(notBought(revision));
    await settle();
    const strip = el.querySelector<HTMLElement>('app-values-strip')!;
    expect(strip.querySelector('#values-own')).toBeNull();
    button('Add a stock', strip).click();
    await settle();
    expect(document.activeElement?.id).toBe('values-own');
  });

  it('lists the blocks as ordered steps with name, sentence and state (REQ-FLOW-STEP-2, REQ-FLOW-A11Y-3)', async () => {
    await setup();
    const lanes = [...el.querySelectorAll('ol.lanes > li .lane-name')].map((h) =>
      h.textContent?.trim(),
    );
    expect(lanes).toEqual(['Choose from', 'Measure', 'Decide', 'How much', 'Holdings']);
    const buy = row('Buy when');
    expect(buy.textContent).toContain('“How hard it fell or rose” is under 30');
    expect(buy.textContent).toContain('Ready');
    // A screen reader hears what it reads, too.
    expect(buy.querySelector('.visually-hidden')!.textContent).toContain(
      'Reads Price, How hard it fell or rose, Average price.',
    );
    expect(el.querySelector('.sells')!.textContent).toContain('Sells when the sell rule says yes');
  });

  it('walks every change the map allows through the step list (REQ-FLOW-STEP-1)', async () => {
    await setup();
    const seen = new Set<MeaningOp>();
    const note = (edits: FlowEdit[]) => edits.forEach((e) => seen.add(e.op as MeaningOp));

    // add_block: the Add list of a lane.
    button('Add a measure').click();
    await settle();
    const choice = [...document.querySelectorAll<HTMLButtonElement>('.choice')].find((b) =>
      b.textContent?.includes('Usual move'),
    )!;
    choice.click();
    note(await sent());

    // set_fields: a setting.
    let form = await open('How hard it fell or rose');
    change(form.querySelector<HTMLInputElement>('#set-period')!, '10');
    const fields = await sent();
    expect(fields).toEqual([{ op: 'set_fields', id: 'rsi14', set: { period: 10 } }]);
    note(fields);

    // set_try: a range the lab may try.
    button('Try a range', form).click();
    note(await sent());

    // connect and disconnect: what a block reads.
    form = await open('Hold');
    change(form.querySelector<HTMLSelectElement>('#in-rank')!, 'sma50');
    note(await sent());
    change(form.querySelector<HTMLSelectElement>('#in-sell')!, '');
    note(await sent());

    // set_text and set_interval: the head of the list.
    button('Describe it in your words').click();
    await settle();
    change(el.querySelector<HTMLTextAreaElement>('#flow-description')!, 'Buys a dip.');
    note(await sent());
    change(el.querySelector<HTMLSelectElement>('#flow-interval')!, '1w');
    note(await sent());

    // set_off: one optional block (REQ-FLOW-WIRE-6).
    form = await open('Sell when');
    button('Switch it off', form).click();
    note(await sent());

    // remove_block.
    form = await open('Price');
    button('Remove this block', form).click();
    note(await sent());

    expect([...seen].sort()).toEqual([...MEANING_OPS].sort());
  });

  it('shows a block that is off as Off, with one way back (REQ-FLOW-WIRE-6)', async () => {
    await setup();
    // Only a block the strategy works without can be switched off.
    expect((await open('Hold')).querySelector('#block-switch')).toBeNull();
    const form = await open('Sell when');
    form.querySelector<HTMLButtonElement>('#block-switch')!.click();
    const req = await nextRequest(controller, EDIT_URL, 'POST');
    const edits = (req.request.body as { edits: FlowEdit[] }).edits;
    expect(edits).toEqual([{ op: 'set_off', id: 'sell', off: true }]);
    const flow = structuredClone(fixture.componentInstance.editor.flow()!);
    flow.document.blocks!.find((b) => b.id === 'sell')!.off = true;
    flow.check.off = ['sell'];
    flow.check.optional = [];
    req.flush(saved(flow, [{ op: 'set_off', id: 'sell', off: false }]));
    await settle();
    expect(row('Sell when').querySelector('app-block-state')?.textContent).toContain('Off');
    expect(row('Sell when').closest('.step')?.getAttribute('data-state')).toBe('off');
    expect(form.textContent).toContain('This step is off');
    button('Switch it on', form).click();
    expect(await sent()).toEqual([{ op: 'set_off', id: 'sell', off: false }]);
  });

  it('offers a few blocks that fit an open connection and connects the picked one (REQ-FLOW-WIRE-4)', async () => {
    await setup();
    const form = await open('Hold');
    const fits = [...form.querySelectorAll<HTMLButtonElement>('.fit')];
    expect(fits.length).toBeGreaterThan(0);
    const calm = fits.find((b) => b.textContent?.trim() === 'Market is calm')!;
    calm.click();
    const edits = await sent();
    expect(edits).toEqual([
      { op: 'add_block', block: { id: 'market', kind: 'decide.market' } },
      { op: 'connect', to: 'hold', input: 'market', from: 'market' },
    ]);
  });

  it('warns beside the candle that the daily run is slower, with the daily version one tap away (REQ-FLOW-TEST-6)', async () => {
    await setup();
    change(el.querySelector<HTMLSelectElement>('#flow-interval')!, '1h');
    const req = await nextRequest(controller, EDIT_URL, 'POST');
    const flow = structuredClone(fixture.componentInstance.editor.flow()!);
    flow.document.decides = { interval: '1h' };
    flow.check.problems = [
      {
        code: 'daily_run_is_slower',
        weight: 'warning',
        blocks: [],
        field: null,
        message: { en: 'The daily trading run decides once a day.', el: '' },
        fix: {
          text: { en: 'Use the daily version.', el: '' },
          edits: [{ op: 'set_interval', interval: '1d' }],
        },
      } as unknown as (typeof flow.check.problems)[number],
    ];
    req.flush(saved(flow, [{ op: 'set_interval', interval: '1d' }]));
    await settle();
    const pace = el.querySelector<HTMLElement>('.pace')!;
    expect(pace.textContent).toContain('once a day');
    button('Use the daily version.', pace).click();
    expect(await sent()).toEqual([{ op: 'set_interval', interval: '1d' }]);
  });

  it('edits nested conditions in the same form as the map (REQ-FLOW-MAP-4)', async () => {
    await setup();
    const form = await open('Buy when');
    change(form.querySelector<HTMLSelectElement>('#rule-form')!, 'any');
    const edits = await sent();
    expect(edits[0]).toEqual({
      op: 'set_fields',
      id: 'buy',
      set: {
        all: null,
        any: [
          ['rsi14', '<', 30],
          ['close', '>', 'sma50'],
        ],
        not: null,
        is: null,
      },
    });
    // The answer kept "all": a group goes on the end of it.
    button('+ Add a group', form).click();
    const group = await sent();
    expect((group[0] as unknown as { set: { all: unknown[] } }).set.all.at(-1)).toEqual({
      any: [['rsi14', '>', 0]],
    });
  });

  it('opens the settings beside the list on a wide screen and in a sheet on a narrow one', async () => {
    await setup(true);
    await open('Buy when');
    expect(el.querySelector('aside.panel app-block-form')).not.toBeNull();
    expect(el.querySelector('app-sheet')).toBeNull();
    // Block values are asked for on their own: they are tested where they are drawn.
    controller.match((r) => r.url.endsWith('/flow/values'));
    controller.verify();
    TestBed.resetTestingModule();

    await setup(false);
    await open('Buy when');
    expect(el.querySelector('aside.panel')).toBeNull();
    expect(el.querySelector('app-sheet app-block-form')).not.toBeNull();
  });

  it('undoes and redoes from the keyboard, but leaves a text field its own undo (REQ-FLOW-A11Y-1)', async () => {
    await setup();
    const form = await open('How hard it fell or rose');
    change(form.querySelector<HTMLInputElement>('#set-period')!, '10');
    await sent();
    const host = el.querySelector('app-flow-build')!;
    // In a number field Ctrl+Z is the field's.
    form
      .querySelector('#set-period')!
      .dispatchEvent(new KeyboardEvent('keydown', { key: 'z', ctrlKey: true, bubbles: true }));
    expect(controller.match(EDIT_URL)).toHaveLength(0);
    row('Price').dispatchEvent(
      new KeyboardEvent('keydown', { key: 'z', ctrlKey: true, bubbles: true }),
    );
    expect((await sent())[0].op).toBe('set_text');
    host.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'z', ctrlKey: true, shiftKey: true, bubbles: true }),
    );
    await sent();
  });

  it('says "Never sells by its own rule" when nothing sells (REQ-FLOW-STEP-5)', async () => {
    await setup();
    const form = await open('Hold');
    change(form.querySelector<HTMLSelectElement>('#in-sell')!, '');
    const req = await nextRequest(controller, EDIT_URL, 'POST');
    const flow = dipFlow();
    const hold = flow.document.blocks!.find((b) => b.id === 'hold')!;
    delete hold.in!['sell'];
    delete hold.set!['stop_loss'];
    req.flush(saved(flow, []));
    await settle();
    expect(el.querySelector('.sells')!.textContent).toContain('Never sells by its own rule.');
  });

  it('shows each block’s problem with its one-tap fix in the same place (REQ-FLOW-START-4)', async () => {
    await setup();
    const editor = fixture.componentInstance.editor;
    const flow = dipFlow();
    flow.check = {
      ...flow.check,
      ready: false,
      problems: [
        {
          code: 'no_rank',
          blocks: ['hold'],
          field: 'rank',
          weight: 'unfinished',
          message: { en: 'Hold needs a measure to pick the best by.', el: 'x' },
          fix: {
            text: { en: 'Use How hard it fell or rose.', el: 'y' },
            edits: [{ op: 'connect', to: 'hold', input: 'rank', from: 'rsi14' }],
          },
        },
      ],
    };
    editor.flow.set(flow);
    await settle();
    expect(row('Hold').textContent).toContain('Needs setup');
    const form = await open('Hold');
    button('Use How hard it fell or rose.', form).click();
    expect(await sent()).toEqual([{ op: 'connect', to: 'hold', input: 'rank', from: 'rsi14' }]);
  });

  it('keeps focus in the rule when a change swaps the control in use (REQ-FLOW-A11Y-1)', async () => {
    await setup();
    const form = await open('Buy when');
    const turn = button('Turn into “is not”', form);
    turn.focus();
    turn.click();
    const req = await nextRequest(controller, EDIT_URL, 'POST');
    const flow = dipFlow();
    const buy = flow.document.blocks!.find((b) => b.id === 'buy')!;
    buy.set = { all: [{ not: ['rsi14', '<', 30] }, ['close', '>', 'sma50']] };
    req.flush(saved(flow, []));
    await settle();
    await settle();
    expect(form.textContent).toContain('This is not true:');
    expect(form.contains(document.activeElement)).toBe(true);
    expect(document.activeElement?.textContent).toContain('Remove “is not”');
  });

  it('leaves focus alone when the settings close before a change is answered', async () => {
    await setup();
    const failed = vi.fn();
    interface Events {
      on(event: string, call: () => void): void;
      off(event: string, call: () => void): void;
    }
    const process = (globalThis as unknown as { process: Events }).process;
    process.on('unhandledRejection', failed);
    try {
      const form = await open('Buy when');
      const turn = button('Turn into “is not”', form);
      turn.focus();
      turn.click();
      const req = await nextRequest(controller, EDIT_URL, 'POST');
      fixture.destroy();
      req.flush(saved(dipFlow(), []));
      await tick(5);
      await new Promise((done) => setTimeout(done));
      expect(failed).not.toHaveBeenCalled();
    } finally {
      process.off('unhandledRejection', failed);
    }
  });

  it('a second change to a rule before the first is answered keeps the first (no lost edit)', async () => {
    await setup();
    const form = await open('Buy when');
    const left = form.querySelector<HTMLSelectElement>('[aria-label="Left side of condition 1"]')!;
    change(left, 'sma50');
    await settle();
    const op = form.querySelector<HTMLSelectElement>('[aria-label="Comparison of condition 1"]')!;
    change(op, '>=');
    const first = await sent();
    const second = await sent();
    expect((first[0] as unknown as { set: { all: unknown[] } }).set.all[0]).toEqual([
      'sma50',
      '<',
      30,
    ]);
    expect((second[0] as unknown as { set: { all: unknown[] } }).set.all[0]).toEqual([
      'sma50',
      '>=',
      30,
    ]);
  });

  it('switches between Map, Steps and In words and keeps the block, the edits and undo (REQ-FLOW-STEP-4)', async () => {
    await setup();
    const editor = fixture.componentInstance.editor;
    const form = await open('How hard it fell or rose');
    change(form.querySelector<HTMLInputElement>('#set-period')!, '10');
    await sent();
    expect(editor.undoDepth()).toBe(1);

    button('In words').click();
    await settle();
    expect(el.querySelector('app-flow-steps')).toBeNull();
    const said = el.querySelector<HTMLElement>('app-flow-words [data-block="rsi14"]')!;
    expect(said.getAttribute('aria-current')).toBe('true');
    expect(el.querySelector('aside.panel app-block-form')).not.toBeNull();
    expect(editor.undoDepth()).toBe(1);
    expect(localStorage.getItem(VIEW_KEY)).toBe('words');

    button('Steps').click();
    await settle();
    expect(row('How hard it fell or rose').getAttribute('aria-current')).toBe('true');
    expect(editor.undoDepth()).toBe(1);
    expect(localStorage.getItem(VIEW_KEY)).toBe('steps');
    expect(localStorage.getItem(`${VIEW_KEY}.narrow`)).toBeNull();
  });

  it('keeps the view of a narrow screen apart from the wide one (REQ-FLOW-STEP-4)', async () => {
    await setup(false);
    button('In words').click();
    await settle();
    expect(localStorage.getItem(`${VIEW_KEY}.narrow`)).toBe('words');
    expect(localStorage.getItem(VIEW_KEY)).toBe('steps');
    controller.match((r) => r.url.endsWith('/flow/values'));
    controller.verify();
    TestBed.resetTestingModule();
    await setup(false);
    expect(el.querySelector('app-flow-words')).not.toBeNull();
  });

  it('tapping a sentence in words opens its block (REQ-FLOW-STEP-3)', async () => {
    await setup();
    button('In words').click();
    await settle();
    el.querySelector<HTMLButtonElement>('app-flow-words [data-block="hold"]')!.click();
    await settle();
    expect(el.querySelector('aside.panel app-block-form .form-title')!.textContent).toContain(
      'Hold',
    );
  });

  it('names the blocks that are not used before a test, and keeps them (REQ-FLOW-WIRE-5)', async () => {
    await setup();
    const editor = fixture.componentInstance.editor;
    const flow = dipFlow();
    flow.check = { ...flow.check, unused: ['sma50'] };
    editor.flow.set(flow);
    await settle();
    expect(row('Average price').textContent).toContain('Not used');
    const panel = el.querySelector('aside.panel')!;
    expect(panel.textContent).toContain('1 block is not used, so a test leaves it out:');
    button('Average price', panel).click();
    await settle();
    // Its settings are all still there.
    expect(el.querySelector<HTMLInputElement>('aside.panel #set-period')!.value).toBe('50');
  });

  it('moves focus to the reason when a change is refused (REQ-FLOW-A11Y-4)', async () => {
    await setup();
    const form = await open('How hard it fell or rose');
    change(form.querySelector<HTMLInputElement>('#set-period')!, '0');
    const req = await nextRequest(controller, EDIT_URL, 'POST');
    req.flush(
      { title: 'The strategy has problems', detail: 'Length must be at least 1.', errors: [] },
      { status: 422, statusText: 'Unprocessable' },
    );
    await settle();
    await settle();
    expect(document.activeElement?.classList.contains('refusal')).toBe(true);
  });

  it('after a delete, focus goes to the Add of the block’s lane (REQ-FLOW-A11Y-4)', async () => {
    await setup();
    const form = await open('Price');
    button('Remove this block', form).click();
    await sent();
    await settle();
    const lane = document.activeElement?.closest('[data-lane]');
    expect(lane?.getAttribute('data-lane')).toBe('measure');
    expect(document.activeElement?.classList.contains('add-btn')).toBe(true);
  });
});
