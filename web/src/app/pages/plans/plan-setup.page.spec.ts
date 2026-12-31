import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { nextRequest, page, tick } from '../../../testing/http';
import { book } from '../../../testing/portfolio-fixtures';
import { PlanSetupPage } from './plan-setup.page';

describe('PlanSetupPage (REQ-LEAD-EASE-1)', () => {
  let fixture: ComponentFixture<PlanSetupPage>;
  let http: HttpTestingController;
  let navigate: ReturnType<typeof vi.spyOn>;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
    const session = TestBed.inject(SessionService);
    vi.spyOn(session, 'can').mockReturnValue(true);
    vi.spyOn(session, 'whyNot').mockReturnValue(null);
    navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
  });

  async function render(books = [book({ id: 'pf_1', name: 'Savings', base_currency: 'EUR' })]) {
    fixture = TestBed.createComponent(PlanSetupPage);
    fixture.detectChanges();
    (await nextRequest(http, '/api/portfolios')).flush(page(books));
    await settle();
    return fixture.nativeElement as HTMLElement;
  }

  async function settle() {
    await tick();
    fixture.detectChanges();
  }

  /** The address moved to a screen, as the router tells the page. */
  async function open(step: number) {
    fixture.componentRef.setInput('step', String(step));
    await settle();
  }

  const button = (el: HTMLElement, words: string) =>
    [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === words)!;

  it('walks through four screens and saves an equal mix', async () => {
    const el = await render();
    expect(el.querySelector('h2')!.textContent).toBe('How much');
    expect(el.textContent).toContain('Step 1 of 4');
    el.querySelectorAll<HTMLButtonElement>('.amounts button')[2].click();
    button(el, 'Next').click();
    expect(navigate).toHaveBeenLastCalledWith(['/plans/new'], { queryParams: { step: 2 } });

    await open(2);
    expect(el.querySelector('h2')!.textContent).toBe('When');
    expect(document.activeElement).toBe(el.querySelector('h2'));
    button(el, 'Next').click();

    await open(3);
    fixture.componentInstance.tickers.set(['AAA.US', 'BBB.US']);
    button(el, 'Next').click();
    expect(navigate).toHaveBeenLastCalledWith(['/plans/new'], { queryParams: { step: 4 } });

    await open(4);
    const text = el.textContent ?? '';
    expect(text).toContain('Every month, from');
    expect(text).toContain('AAA.US, BBB.US, in equal parts');
    expect(text).toContain('Savings');
    button(el, 'Save plan').click();
    const req = await nextRequest(http, '/api/plans', 'POST');
    expect(req.request.body).toMatchObject({
      amount: 200,
      currency: 'EUR',
      cadence: 'monthly',
      portfolio_id: 'pf_1',
      target: { kind: 'mix', weights: { 'AAA.US': 0.5, 'BBB.US': 0.5 } },
    });
    req.flush({ id: 'pln_1', next: { due_date: '2026-12-31' } });
    await tick();
    expect(navigate).toHaveBeenLastCalledWith(['/plans', 'pln_1']);
  });

  it('stays on a screen that still needs an answer, and says what it needs', async () => {
    const el = await render();
    await open(4);
    expect(el.querySelector('h2')!.textContent).toBe('Into what');
    button(el, 'Next').click();
    fixture.detectChanges();
    expect(el.querySelector('[role="alert"]')!.textContent).toContain('Pick what the plan buys.');
    expect(navigate).not.toHaveBeenCalled();
  });

  it('asks which portfolio when there are several and none is the default', async () => {
    await render([book({ id: 'pf_1', name: 'A' }), book({ id: 'pf_2', name: 'B' })]);
    expect(fixture.componentInstance.portfolio()).toBe('');
  });

  it('keeps every answer and says why when the save fails', async () => {
    const el = await render();
    fixture.componentInstance.tickers.set(['AAA.US']);
    await open(4);
    button(el, 'Save plan').click();
    (await nextRequest(http, '/api/plans', 'POST')).flush(
      { title: 'x', status: 422, detail: 'The first date is in the past.' },
      { status: 422, statusText: 'Unprocessable' },
    );
    await settle();
    expect(el.querySelector('[role="alert"]')!.textContent).toContain('in the past');
    expect(fixture.componentInstance.tickers()).toEqual(['AAA.US']);
  });
});
