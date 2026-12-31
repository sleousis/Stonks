import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { nextRequest, page, tick } from '../../../testing/http';
import { EVIDENCE_DONE, optionRun } from '../../../testing/option-run-fixtures';
import { setTickers } from '../../../testing/ticker-field';
import type { OptionDocumentsView, OptionRunView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { StepUpService } from '../../core/auth/step-up.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { LiveOptionStrategy } from './live-option-strategy';

const READY = optionRun({ evidence: EVIDENCE_DONE, ready_for_real_money: true });

describe('LiveOptionStrategy', () => {
  let fixture: ComponentFixture<LiveOptionStrategy>;
  let http: HttpTestingController;
  let el: HTMLElement;
  let ask: ReturnType<typeof vi.spyOn>;
  let ensure: ReturnType<typeof vi.spyOn>;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [...provideApi(), provideHttpClientTesting(), provideRouter([])],
    });
    http = TestBed.inject(HttpTestingController);
    const session = TestBed.inject(SessionService);
    vi.spyOn(session, 'can').mockReturnValue(true);
    vi.spyOn(session, 'whyNot').mockReturnValue(null);
    ask = vi
      .spyOn(TestBed.inject(ConfirmService), 'confirmWithReason')
      .mockResolvedValue('It passed everything');
    ensure = vi.spyOn(TestBed.inject(StepUpService), 'ensure').mockResolvedValue(true);
  });

  afterEach(() => http.verify());

  async function settle(): Promise<void> {
    await tick();
    fixture.detectChanges();
  }

  async function render(
    runs: OptionRunView[],
    docs: OptionDocumentsView = { needed: true, documents: [] },
  ): Promise<void> {
    fixture = TestBed.createComponent(LiveOptionStrategy);
    fixture.componentRef.setInput('portfolioId', 'pf_live');
    fixture.componentRef.setInput('portfolioName', 'Main live');
    el = fixture.nativeElement;
    fixture.detectChanges();
    (await nextRequest(http, '/api/options/runs')).flush(page(runs));
    (await nextRequest(http, '/api/portfolios/pf_live/live/options/documents')).flush(docs);
    await settle();
  }

  function submit(selector: string): void {
    el.querySelector<HTMLFormElement>(selector)!.dispatchEvent(new Event('submit'));
  }

  it('offers nothing to start until a paper run has all its evidence', async () => {
    await render([optionRun()]);
    expect(el.querySelector('form.start')).toBeNull();
    expect(el.textContent).toContain('No strategy is ready for real money yet.');
    expect(el.textContent).toContain('1 runs on paper now.');
    expect(el.querySelector('a')!.getAttribute('href')).toBe('/options#runs-title');
  });

  it('starts a tested strategy after a live ticket, a reason and a fresh code', async () => {
    await render([READY]);
    submit('form.start');
    const req = await nextRequest(http, '/api/portfolios/pf_live/live/options/strategy', 'POST');
    expect(req.request.body).toEqual({
      paper_run_id: 'osr_1',
      reason: 'It passed everything',
    });
    const asked = ask.mock.calls[0][0] as { tone: string; ticket: { live: boolean } };
    expect(asked.tone).toBe('danger');
    expect(asked.ticket.live).toBe(true);
    expect(ensure).toHaveBeenCalledTimes(1);
    req.flush(
      optionRun({
        id: 'osr_2',
        portfolio_id: 'pf_live',
        portfolio_name: 'Main live',
        paper: false,
      }),
      { status: 201, statusText: 'Created' },
    );
    await settle();
    // The run took the form's place, with the real-money stamp and no paper tape.
    expect(el.querySelector('form.start')).toBeNull();
    expect(el.querySelector('article .tape')).toBeNull();
    expect(el.querySelector('article app-mode-stamp')!.textContent).toMatch(/live/i);
  });

  it('sends nothing without the code', async () => {
    ensure.mockResolvedValue(false);
    await render([READY]);
    submit('form.start');
    await settle();
    expect(ask).toHaveBeenCalledTimes(1);
  });

  it('records a key information document', async () => {
    await render([]);
    expect(el.querySelector('details.docs')!.hasAttribute('open')).toBe(true);
    submit('form.doc-form');
    await settle();
    await settle();
    expect(el.textContent).toContain('Name the underlying, such as AAPL.US.');
    expect(el.textContent).toContain('Say where you found it.');

    setTickers(fixture, 'odoc-ticker', ['AAPL.US']);
    const note = el.querySelector<HTMLInputElement>('#odoc-note')!;
    note.value = 'Listed under Documents';
    note.dispatchEvent(new Event('input'));
    submit('form.doc-form');
    const req = await nextRequest(http, '/api/portfolios/pf_live/live/options/documents', 'POST');
    expect(req.request.body).toEqual({
      underlying: 'AAPL.US',
      known: true,
      note: 'Listed under Documents',
    });
    req.flush({
      needed: true,
      documents: [
        {
          underlying: 'AAPL.US',
          status: 'known',
          note: 'Listed under Documents',
          at: '2026-03-05T10:00:00Z',
          by_broker: false,
        },
      ],
    });
    await settle();
    expect(el.querySelector('.doc-list')!.textContent).toContain('Found');
  });

  it('asks a US account for nothing', async () => {
    await render([], { needed: false, documents: [] });
    expect(el.querySelector('[data-testid="documents-need"]')!.textContent).toContain(
      'needs none of these documents',
    );
    expect(el.querySelector('form.doc-form')).toBeNull();
    expect(el.querySelector('details.docs')!.hasAttribute('open')).toBe(false);
  });
});
