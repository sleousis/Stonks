import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { nextRequest, tick } from '../../../testing/http';
import { book } from '../../../testing/portfolio-fixtures';
import { setTickers, setUnresolved, tickerChips } from '../../../testing/ticker-field';
import type { IntradaySetupView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { focusFirstInvalid } from '../../core/forms/form-focus.service';
import { IntradaySheet, dayResult, intradayCheck, minutes } from './intraday-sheet';

const MAIN = book({ id: 'pf_1', name: 'Main' });
const URL = '/api/portfolios/pf_1/intraday';

const FRESH: IntradaySetupView = {
  portfolio_id: 'pf_1',
  blocked: null,
  strategies: [
    { id: 'intraday_orb', title: 'Opening range breakout', summary: 'Buys above the range.' },
    { id: 'intraday_momentum', title: 'Intraday momentum', summary: 'Buys near the close.' },
  ],
  plan: null,
  on: false,
  trading_now: false,
  next_open: null,
  largest_loss_limit: 0.02,
  usual_loss_limit: 0.01,
  max_tickers: 10,
  checklist: [],
  days: [],
};

const ON: IntradaySetupView = {
  ...FRESH,
  on: true,
  next_open: '2026-12-23T14:30:00Z',
  plan: {
    strategy_id: 'intraday_orb',
    tickers: ['AAPL.US'],
    loss_limit: 0.015,
    close_at_limit: true,
    entry_delay_minutes: 15,
    entry_cutoff_minutes: 30,
    flatten_at_close: false,
  },
  checklist: [
    { name: 'intraday_sessions', passed: false, measured: 3, required: 20 },
    { name: 'intraday_orders', passed: true, measured: 31, required: 30 },
    { name: 'intraday_no_drift', passed: false, measured: null, required: null },
    { name: 'intraday_fill_cost', passed: false, measured: null, required: null },
  ],
  days: [
    {
      day: '2026-12-22',
      finished: true,
      orders: 4,
      filled_orders: 3,
      check: 'differs',
      details: ['14:41 UTC AAPL.US: no order, the replay buy 10'],
    },
  ],
};

describe('intraday words', () => {
  it('words each check from what was measured', () => {
    const detail = (name: string, measured: number | null, required: number | null) =>
      intradayCheck({ name: name as never, passed: false, measured, required }).detail;
    expect(detail('intraday_sessions', 3, 20)).toBe('3 of 20 finished days on real-time prices.');
    expect(detail('intraday_no_drift', null, null)).toBe('No finished day was replayed yet.');
    expect(detail('intraday_no_drift', 2, 0)).toContain('nothing explains: 2.');
    expect(detail('intraday_fill_cost', 9.1, 7.5)).toContain('Orders cost 0.091% on average');
    expect(detail('intraday_fill_cost', null, null)).toBe('No filled order to compare yet.');
  });

  it('says what the replay found', () => {
    expect(dayResult({ ...ON.days![0], check: 'same' })).toBe('The replay decided the same');
    expect(dayResult({ ...ON.days![0], check: 'waiting' })).toContain('after the close');
  });

  it('takes whole minutes from 0 to 180 only', () => {
    expect([minutes('0'), minutes('180')]).toEqual([0, 180]);
    expect([minutes(''), minutes('-1'), minutes('181'), minutes('2.5')]).toEqual([
      null,
      null,
      null,
      null,
    ]);
  });
});

describe('IntradaySheet (REQ-LEAD-INTRA-1)', () => {
  let controller: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    controller = TestBed.inject(HttpTestingController);
  });

  afterEach(() => controller.verify());

  async function opened(view: IntradaySetupView) {
    const fixture = TestBed.createComponent(IntradaySheet);
    fixture.detectChanges();
    void fixture.componentInstance.open(MAIN);
    (await nextRequest(controller, URL)).flush(view);
    await tick();
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    const type = (id: string, value: string) => {
      const field = el.querySelector<HTMLInputElement>(id)!;
      field.value = value;
      field.dispatchEvent(new Event('input'));
      fixture.detectChanges();
    };
    const submit = () => {
      el.querySelector('form.sheet-form')!.dispatchEvent(new Event('submit', { cancelable: true }));
      fixture.detectChanges();
    };
    return { fixture, el, type, submit };
  }

  it('starts with the usual values and sends the plan', async () => {
    const { fixture, el, submit, type } = await opened(FRESH);
    expect(el.querySelector<HTMLInputElement>('#intraday-loss')!.value).toBe('1');
    submit();
    expect(el.textContent).toContain('Choose a strategy.');
    expect(el.textContent).toContain('Add at least one ticker.');
    // The strategy comes first, or a phone would open the ticker list over it.
    document.body.append(el);
    // jsdom has no showModal and will not focus inside a closed dialog: open it as a browser does.
    const dialog = el.querySelector('dialog')!;
    dialog.setAttribute('open', '');
    focusFirstInvalid(el.querySelector<HTMLElement>('form.sheet-form')!);
    expect(document.activeElement?.getAttribute('name')).toBe('intraday-strategy');
    dialog.removeAttribute('open');
    el.querySelector<HTMLInputElement>('input[value="intraday_momentum"]')!.click();
    setTickers(fixture, 'intraday-tickers', ['AAPL.US', 'MSFT.US']);
    type('#intraday-loss', '1.5');
    submit();
    const put = await nextRequest(controller, URL, 'PUT');
    expect(put.request.body).toEqual({
      strategy_id: 'intraday_momentum',
      tickers: ['AAPL.US', 'MSFT.US'],
      loss_limit: 0.015,
      close_at_limit: false,
      entry_delay_minutes: 5,
      entry_cutoff_minutes: 10,
      flatten_at_close: true,
    });
    const told = vi.fn();
    fixture.componentInstance.changed.subscribe(told);
    put.flush(ON);
    await tick();
    fixture.detectChanges();
    expect(told).toHaveBeenCalledTimes(1);
    expect(el.querySelector('form.sheet-form')).toBeNull();
  });

  it('refuses a loss limit above the most and a ticker it does not know', async () => {
    const { fixture, el, submit, type } = await opened(ON);
    type('#intraday-loss', '2.5');
    type('#intraday-delay', '200');
    setUnresolved(fixture, 'intraday-tickers', ['NOPE']);
    submit();
    expect(el.textContent).toContain('Give a number from 0.1 to 2.');
    expect(el.textContent).toContain('Give whole minutes from 0 to 180.');
    expect(el.textContent).toContain('Fix or remove the tickers that were not found.');
  });

  it('shows what is on, the checks and the last days, and turns it off', async () => {
    const { fixture, el } = await opened(ON);
    expect(el.querySelector('[data-testid="state"]')?.textContent).toContain('It trades from');
    expect(tickerChips(el, 'intraday-tickers')).toEqual(['AAPL.US']);
    expect(el.querySelector('[data-testid="checklist"] summary')?.textContent).toContain(
      '1 of 4 checks passed',
    );
    expect(el.querySelector('[data-testid="days"]')?.textContent).toContain(
      'The replay decided something else',
    );
    [...el.querySelectorAll<HTMLButtonElement>('[data-testid="state"] button')][0].click();
    (await nextRequest(controller, URL, 'DELETE')).flush(null, {
      status: 204,
      statusText: 'No Content',
    });
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('[data-testid="state"]')).toBeNull();
    // the ticker field brings a form of its own, so the sheet's button is the last one
    const buttons = [...el.querySelectorAll('button[type="submit"].btn-primary')];
    expect(buttons.at(-1)?.textContent).toContain('Turn on');
  });

  it('says why it cannot, with no form', async () => {
    const { el } = await opened({
      ...FRESH,
      blocked: 'Intraday trading is turned off for this install.',
    });
    expect(el.querySelector('[data-testid="blocked"]')?.textContent).toContain('turned off');
    expect(el.querySelector('#intraday-loss')).toBeNull();
    expect(el.querySelector('button[type="submit"].btn-primary')).toBeNull();
  });

  it('changes nothing while it trades', async () => {
    const { el } = await opened({ ...ON, trading_now: true });
    expect(el.querySelector('[data-testid="state"]')?.textContent).toContain('Trading now.');
    expect(el.querySelector('#intraday-loss')).toBeNull();
    expect(el.querySelector('[data-testid="state"] button')).toBeNull();
  });
});
