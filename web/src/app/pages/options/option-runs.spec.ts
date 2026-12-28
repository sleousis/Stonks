import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { nextRequest, page, tick } from '../../../testing/http';
import { EVIDENCE_DONE, optionRun } from '../../../testing/option-run-fixtures';
import { setTickers } from '../../../testing/ticker-field';
import type { OptionRunView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { OptionRuns } from './option-runs';
import {
  buildPaperRun,
  dayText,
  defaultPaperRunForm,
  evidenceItems,
  paperRunErrors,
  tapeCells,
  worstLossText,
} from './option-runs-view';
import { STRATEGIES, UNDERLYING } from './options-test-fixtures';

describe('option runs words', () => {
  it('says what each step of the evidence found', () => {
    const steps = evidenceItems(optionRun().evidence!);
    expect(steps.map((s) => [s.key, s.state])).toEqual([
      ['backtest', 'not_run'],
      ['paper_days', 'not_run'],
      ['expiry', 'not_run'],
    ]);
    expect(steps[1].detail).toBe('3 of 20 days counted.');
    expect(steps[2].detail).toContain('The next expiry is');
    const failed = evidenceItems([
      { id: 'backtest', done: false, code: 'failed', text: '', on: '2026-03-02' },
    ]);
    expect(failed[0].state).toBe('failed');
    const few = evidenceItems([
      { id: 'backtest', done: false, code: 'few_quotes', text: '', have: 12, need: 60 },
    ]);
    expect([few[0].state, few[0].detail]).toEqual([
      'not_run',
      'It passed on 12 days of real quotes. It needs 60.',
    ]);
    expect(evidenceItems(EVIDENCE_DONE).every((s) => s.state === 'passed')).toBe(true);
  });

  it('prints one tape cell for each day that counted', () => {
    const cells = tapeCells(optionRun().evidence!);
    expect(cells.length).toBe(20);
    expect(cells.filter(Boolean).length).toBe(3);
    expect(tapeCells([])).toEqual([]);
  });

  it('says why a day did not count', () => {
    const [ok, none] = optionRun().days!;
    expect(dayText(ok, 'USD')).toMatch(/^New orders: 1\. Filled: 2\. Worth .*100,250/);
    expect(dayText(none, 'USD')).toContain('does not count');
  });

  it('states the worst loss in euro and what covers it', () => {
    expect(worstLossText({ max_loss_eur: 163.64, covered_by: 'cash' })).toBe(
      '€163.64, covered by cash',
    );
    expect(worstLossText({ max_loss_eur: 900, covered_by: 'shares' })).toContain('shares held');
    expect(worstLossText({ max_loss_eur: null, covered_by: null })).toBeNull();
  });

  it('checks the form before anything is sent', () => {
    const form = { ...defaultPaperRunForm(), underlyings: 'SAP.XETRA', cash: 0 };
    expect(Object.keys(paperRunErrors(form)).sort()).toEqual(['cash', 'strategy', 'underlyings']);
    expect(paperRunErrors(form)['underlyings']).toContain('SAP.XETRA');
    const good = { strategy: 'vertical_spread', underlyings: 'AAPL.US, MSFT.US', cash: 50000 };
    expect(paperRunErrors(good)).toEqual({});
    expect(buildPaperRun(good, { width: 5 })).toEqual({
      strategy: 'vertical_spread',
      underlyings: ['AAPL.US', 'MSFT.US'],
      params: { width: 5 },
      cash: 50000,
    });
  });
});

describe('OptionRuns', () => {
  let fixture: ComponentFixture<OptionRuns>;
  let http: HttpTestingController;
  let el: HTMLElement;
  let allowed: boolean;
  let why: ReturnType<typeof vi.spyOn>;

  beforeEach(() => {
    allowed = true;
    TestBed.configureTestingModule({
      providers: [...provideApi(), provideHttpClientTesting(), provideRouter([])],
    });
    http = TestBed.inject(HttpTestingController);
    const session = TestBed.inject(SessionService);
    vi.spyOn(session, 'can').mockImplementation(() => allowed);
    vi.spyOn(session, 'whyNot').mockImplementation(() => (allowed ? null : 'Traders only.'));
    why = vi
      .spyOn(TestBed.inject(ConfirmService), 'confirmWithReason')
      .mockResolvedValue('enough evidence');
  });

  afterEach(() => http.verify());

  async function settle(): Promise<void> {
    await tick();
    fixture.detectChanges();
  }

  async function render(
    runs: OptionRunView[] | null,
    underlyings = [{ ...UNDERLYING, synthetic: false }],
  ): Promise<void> {
    fixture = TestBed.createComponent(OptionRuns);
    fixture.componentRef.setInput('strategies', STRATEGIES);
    fixture.componentRef.setInput('underlyings', underlyings);
    el = fixture.nativeElement;
    fixture.detectChanges();
    const req = await nextRequest(http, '/api/options/runs');
    if (runs) req.flush(page(runs));
    else req.flush({ detail: 'busy' }, { status: 500, statusText: 'Server Error' });
    await settle();
  }

  function button(text: string): HTMLButtonElement {
    return [...el.querySelectorAll('button')].find((b) => b.textContent!.trim() === text)!;
  }

  it('shows a run with its paper tape, evidence and the worst loss of its orders', async () => {
    await render([optionRun()]);
    const run = el.querySelector('article')!;
    expect(run.querySelector('h3')!.textContent).toContain('Cash secured put');
    expect(run.querySelector('app-mode-stamp')!.textContent).toMatch(/paper/i);
    const tape = run.querySelector('.tape')!;
    expect(tape.getAttribute('aria-label')).toBe('3 of 20 trading days on paper counted');
    expect(tape.querySelectorAll('.on').length).toBe(3);
    expect(run.querySelector('[data-testid="run-last-day"]')!.textContent).toContain(
      'New orders: 1.',
    );
    expect(run.textContent).toContain('1 recent day did not count.');
    expect(run.textContent).toContain('Before real money');
    expect(run.querySelector('.most')!.textContent).toContain('€163.64, covered by cash');
    // With a run there, the start form waits folded.
    expect(el.querySelector('details.starter')!.hasAttribute('open')).toBe(false);
  });

  it('says when a run is ready for real money, and folds the stopped ones', async () => {
    await render([
      optionRun({ evidence: EVIDENCE_DONE, ready_for_real_money: true }),
      optionRun({ id: 'osr_0', status: 'stopped', stop_reason: 'too few trades' }),
    ]);
    expect(el.textContent).toContain('Ready for real money');
    const stopped = el.querySelector('details.stopped')!;
    expect(stopped.querySelector('summary')!.textContent).toContain('1 stopped strategy');
    expect(stopped.textContent).toContain('Why it stopped: too few trades');
  });

  it('stops a run with a reason', async () => {
    await render([optionRun()]);
    button('Stop').click();
    const req = await nextRequest(http, '/api/options/runs/osr_1/stop', 'POST');
    expect(req.request.body).toEqual({ reason: 'enough evidence' });
    req.flush(optionRun({ status: 'stopped', stop_reason: 'enough evidence' }));
    await settle();
    expect(why).toHaveBeenCalledTimes(1);
    expect(el.querySelector('details.stopped')).not.toBeNull();
  });

  it('starts a strategy on paper with its settings', async () => {
    await render([]);
    expect(el.querySelector('details.starter')!.hasAttribute('open')).toBe(true);
    button('Start on paper').click();
    await settle();
    await settle();
    expect(el.textContent).toContain('Pick a strategy.');

    const pick = el.querySelector<HTMLSelectElement>('#orun-strategy')!;
    pick.value = 'cash_secured_put';
    pick.dispatchEvent(new Event('change'));
    setTickers(fixture, 'orun-underlyings', ['AAPL.US']);
    button('Start on paper').click();
    const req = await nextRequest(http, '/api/options/runs', 'POST');
    expect(req.request.body).toEqual({
      strategy: 'cash_secured_put',
      underlyings: ['AAPL.US'],
      params: { delta: 0.3 },
      cash: 100000,
    });
    req.flush(optionRun({ days: [], orders: [] }), { status: 201, statusText: 'Created' });
    await settle();
    expect(el.querySelector('article')!.textContent).toContain(
      'Its first day runs after the next US close.',
    );
  });

  it('says that days need stored chains, and why someone cannot start', async () => {
    allowed = false;
    await render([], []);
    expect(el.querySelector('.callout')!.textContent).toContain('No option chains are stored');
    expect(button('Start on paper').disabled).toBe(true);
    expect(el.textContent).toContain('Traders only.');
  });

  it('offers a retry when the list does not load', async () => {
    await render(null);
    expect(el.textContent).toContain('Could not load your strategies');
  });
});
