import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { auditTable } from '../../shared/ui/data-table/table-audit';
import { SessionService } from '../../core/auth/session.service';
import { nextRequest, page, tick } from '../../../testing/http';
import { book } from '../../../testing/portfolio-fixtures';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { PortfoliosPanel } from './portfolios-panel';

const MAIN = book({
  id: 'pf_1',
  name: 'Main',
  is_default: true,
  value: 10_500,
  cash: 2_000,
  holdings: 2,
  day_change_pct: 0.012,
  total_return: 0.05,
  following: ['Momentum'],
});
const LIVE = book({ id: 'pf_2', name: 'Broker', kind: 'broker', trading: 'live' });

describe('PortfoliosPanel', () => {
  let fixture: ComponentFixture<PortfoliosPanel>;
  let controller: HttpTestingController;
  let allowed: boolean;

  beforeEach(() => {
    allowed = true;
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    controller = TestBed.inject(HttpTestingController);
    const session = TestBed.inject(SessionService);
    vi.spyOn(session, 'can').mockImplementation(() => allowed);
    vi.spyOn(session, 'whyNot').mockImplementation(() =>
      allowed ? null : 'Traders and admins only.',
    );
  });

  afterEach(() => controller.verify());

  async function render(list = [MAIN, LIVE]) {
    fixture = TestBed.createComponent(PortfoliosPanel);
    fixture.detectChanges();
    (await nextRequest(controller, '/api/portfolios')).flush(page(list));
    await tick();
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  /** One read after a change: the panel shows the context's list, like the picker (UX-69). */
  async function flushLists(list: unknown[]) {
    (await nextRequest(controller, '/api/portfolios')).flush(page(list));
    await tick();
    fixture.detectChanges();
  }

  function button(root: Element, text: string) {
    return [...root.querySelectorAll('button')].find((b) => b.textContent?.trim() === text)!;
  }

  function rows(root: Element) {
    return [...root.querySelectorAll('tbody tr')].filter((r) => !r.querySelector('td[colspan]'));
  }

  /** Opens a row's detail band, where Rename and the real-money settings live. */
  function openDetail(root: HTMLElement, name: string) {
    const toggle = [...root.querySelectorAll<HTMLButtonElement>('button[aria-expanded]')].find(
      (b) => b.getAttribute('aria-label')?.includes(name),
    )!;
    toggle.click();
    fixture.detectChanges();
  }

  function type(el: HTMLElement, selector: string, value: string) {
    const input = el.querySelector<HTMLInputElement>(selector)!;
    input.value = value;
    input.dispatchEvent(new Event('input'));
  }

  it('opens what a portfolio may trade and who reads its approvals from its detail', async () => {
    const el = await render();
    openDetail(el, 'Main');
    button(el, 'What it may trade').click();
    (await nextRequest(controller, '/api/portfolios/pf_1/trading-scope')).flush({
      portfolio_id: 'pf_1',
      asset_classes: null,
      markets: null,
    });
    await tick();
    fixture.detectChanges();
    expect(el.textContent).toContain('What Main may trade');
    button(el, 'Share approvals').click();
    (await nextRequest(controller, '/api/portfolios/pf_1/shares')).flush(page([]));
    await tick();
    fixture.detectChanges();
    expect(el.textContent).toContain('You share it with nobody.');
  });

  it('dates a value that rests on an old price (REQ-DATA-LOSS-4)', async () => {
    const old = { ...MAIN, stale: true, prices_from: '2026-12-01' };
    const el = await render([old, LIVE]);
    const notes = [...el.querySelectorAll('.old-prices')].map((n) => n.textContent?.trim());
    expect(new Set(notes)).toEqual(new Set(['Prices from 2026-12-01']));
  });

  it("opens a portfolio's own limits from its detail (PF-6)", async () => {
    const el = await render();
    openDetail(el, 'Main');
    button(el, 'Limits').click();
    (await nextRequest(controller, '/api/portfolios/pf_1/risk-limits')).flush({
      portfolio_id: 'pf_1',
      system: { max_open_positions: 10 },
      owner: {},
      mine: {},
      effective: { max_open_positions: 10 },
      ignored: [],
    });
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('#book-limits-title')?.textContent).toContain('Limits of Main');
  });

  it('lists your portfolios with a paper or live stamp', async () => {
    const el = await render();
    const list = rows(el);
    expect(list[0].textContent).toContain('Main');
    expect(list[0].textContent).toContain('PAPER');
    // "Default" once, as a tag on its own row (not a column)
    expect(list[0].querySelector('.tag')?.textContent?.trim()).toBe('Default');
    expect(list[1].querySelector('.tag')).toBeNull();
    expect(list[1].textContent).toContain('LIVE');
  });

  it("shows each book's figures in its own currency", async () => {
    const el = await render();
    const text = rows(el)[0].textContent ?? '';
    expect(text).toContain('$10,500.00');
    expect(text).toContain('+1.2');
    expect(text).toContain('+5');
    expect(text).toContain('$2,000.00');
    // a book before its first snapshot shows the one empty mark, never 0
    expect(rows(el)[1].querySelector('.num')?.textContent?.trim()).toBe('–');
    expect(auditTable(el)).toEqual([]);
  });

  it('keeps real-money figures brass and paper ones plain', async () => {
    const live = { ...LIVE, value: 5_000 };
    const el = await render([MAIN, live]);
    expect(rows(el)[0].querySelector('.brass')).toBeNull();
    expect(rows(el)[1].querySelector('.brass')?.textContent).toContain('$5,000.00');
  });

  it('names the strategies a book follows in its detail', async () => {
    const el = await render();
    openDetail(el, 'Main');
    expect(el.textContent).toContain('Momentum');
    expect(el.textContent).toContain('Paper, simulated fills');
  });

  it('links a live portfolio, and only a live one, to its live settings', async () => {
    const el = await render();
    openDetail(el, 'Main');
    expect(el.textContent).not.toContain('Real-money settings');
    openDetail(el, 'Broker');
    const links = [...el.querySelectorAll<HTMLAnchorElement>('a')].filter(
      (a) => a.textContent?.trim() === 'Real-money settings',
    );
    expect(links.length).toBe(1);
    // Straight to its Going live page, not through the old address (F3).
    expect(links[0].getAttribute('href')).toBe('/going-live?portfolio=pf_2');
  });

  it('opens a paper portfolio and reloads the picker', async () => {
    const el = await render();
    type(el, '#new-portfolio-name', '  Swing ');
    type(el, '#new-portfolio-cash', '25000');
    el.querySelector<HTMLFormElement>('form.new')!.dispatchEvent(new Event('submit'));
    const req = await nextRequest(controller, '/api/portfolios', 'POST');
    expect(req.request.body).toEqual({ name: 'Swing', initial_cash: 25000 });
    req.flush(book({ id: 'pf_3', name: 'Swing', initial_cash: 25000 }));
    await flushLists([MAIN, LIVE, book({ id: 'pf_3', name: 'Swing' })]);
    expect(rows(el).length).toBe(3);
  });

  it('checks the name before sending', async () => {
    const el = await render();
    el.querySelector<HTMLFormElement>('form.new')!.dispatchEvent(new Event('submit'));
    fixture.detectChanges();
    expect(el.textContent).toContain('Enter a name.');
    controller.expectNone({ method: 'POST', url: '/api/portfolios' });
  });

  it('renames a portfolio', async () => {
    const el = await render();
    openDetail(el, 'Main');
    button(el, 'Rename').click();
    fixture.detectChanges();
    const sheet = el.querySelector('#rename-portfolio-form')!;
    expect(button(sheet, 'Rename').disabled).toBe(true);
    type(el, '#rename-portfolio', 'Core');
    fixture.detectChanges();
    button(sheet, 'Rename').click();
    const req = await nextRequest(controller, '/api/portfolios/pf_1', 'PATCH');
    expect(req.request.body).toEqual({ name: 'Core' });
    req.flush({ ...MAIN, name: 'Core' });
    await flushLists([{ ...MAIN, name: 'Core' }, LIVE]);
    expect(el.querySelector('#rename-portfolio-form')).toBeNull();
    expect(el.textContent).toContain('Core');
  });

  it('locks the actions without portfolio.manage', async () => {
    allowed = false;
    const el = await render();
    openDetail(el, 'Main');
    expect(button(el, 'Rename').disabled).toBe(true);
    expect(button(el, 'Open portfolio').disabled).toBe(true);
    expect(el.textContent).toContain('Traders and admins only.');
  });

  it('lets a viewer open and rename paper portfolios, never one at a broker (U-02)', async () => {
    vi.spyOn(TestBed.inject(SessionService), 'can').mockImplementation(
      (p) => p === 'paper.manage',
    );
    const el = await render();
    expect(button(el, 'Open portfolio').disabled).toBe(false);
    openDetail(el, 'Main');
    expect(button(el, 'Rename').disabled).toBe(false);
    openDetail(el, LIVE.name);
    expect(
      [...el.querySelectorAll('button')]
        .filter((b) => b.textContent?.trim() === 'Rename')
        .map((b) => b.disabled),
    ).toContain(true);
  });

  it('shows the same list as the portfolio picker (UX-69)', async () => {
    await render();
    const ctx = TestBed.inject(PortfolioContextService);
    expect(ctx.options().map((p) => p.id)).toEqual(['pf_1', 'pf_2']);
  });

  it('says what a portfolio is and offers to open one when you have none (PF-11)', async () => {
    const el = await render([]);
    const empty = el.querySelector('app-empty-state')!;
    expect(empty.textContent).toContain('No portfolio yet');
    expect(empty.textContent).toContain('A portfolio holds the money strategies trade.');
    expect(rows(el).length).toBe(0);
    button(empty, 'Open a paper portfolio').click();
    expect(document.activeElement?.id).toBe('new-portfolio-name');
  });

  it('shows a retry, never a blank list, when the list fails to load (PF-11)', async () => {
    fixture = TestBed.createComponent(PortfoliosPanel);
    fixture.detectChanges();
    (await nextRequest(controller, '/api/portfolios')).flush(
      { title: 'x', status: 500 },
      { status: 500, statusText: 'x' },
    );
    await tick();
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.textContent).toContain('Could not load your portfolios');
    expect(el.querySelector('app-empty-state')).toBeNull();
    expect(el.querySelector('form.new')).toBeNull();
    button(el, 'Try again').click();
    await flushLists([MAIN]);
    expect(rows(el).length).toBe(1);
  });

  it('pauses a portfolio with a reason (PF-5)', async () => {
    const el = await render();
    openDetail(el, 'Main');
    expect(button(el, 'Resume')).toBeUndefined();
    button(el, 'Pause').click();
    fixture.detectChanges();
    const sheet = el.querySelector('#portfolio-status-form')!;
    expect(sheet.textContent).toContain('Pause Main?');
    // no reason, no change
    expect(button(sheet, 'Pause').disabled).toBe(true);
    type(el, '#portfolio-status-reason', '  away for a week ');
    fixture.detectChanges();
    button(sheet, 'Pause').click();
    const req = await nextRequest(controller, '/api/portfolios/pf_1/status', 'PUT');
    expect(req.request.body).toEqual({ status: 'paused', reason: 'away for a week' });
    const paused = { ...MAIN, status: 'paused' as const };
    req.flush(paused);
    await flushLists([paused, LIVE]);
    expect(el.querySelector('#portfolio-status-form')).toBeNull();
    expect([...rows(el)[0].querySelectorAll('.tag')].map((t) => t.textContent?.trim())).toEqual([
      'Default',
      'Paused',
    ]);
  });

  it('keeps an archived portfolio read-only until it is resumed (PF-5)', async () => {
    const archived = { ...MAIN, is_default: false, status: 'archived' as const };
    const el = await render([archived, LIVE]);
    expect(rows(el)[0].querySelector('.tag')?.textContent?.trim()).toBe('In the archive');
    openDetail(el, 'Main');
    expect(button(el, 'Rename').disabled).toBe(true);
    expect(button(el, 'What it may trade').disabled).toBe(true);
    expect(button(el, 'Limits').disabled).toBe(true);
    expect(button(el, 'Pause')).toBeUndefined();
    expect(button(el, 'Archive')).toBeUndefined();
    button(el, 'Resume').click();
    fixture.detectChanges();
    type(el, '#portfolio-status-reason', 'need it again');
    fixture.detectChanges();
    button(el.querySelector('#portfolio-status-form')!, 'Resume').click();
    const req = await nextRequest(controller, '/api/portfolios/pf_1/status', 'PUT');
    expect(req.request.body).toEqual({ status: 'active', reason: 'need it again' });
    req.flush({ ...archived, status: 'active' });
    await flushLists([{ ...archived, status: 'active' }, LIVE]);
  });

  it("an invalid field's describedby resolves to the error (UX-61)", async () => {
    const el = await render();
    type(el, '#new-portfolio-cash', '-5');
    el.querySelector<HTMLFormElement>('form.new')!.dispatchEvent(new Event('submit'));
    fixture.detectChanges();
    const name = el.querySelector<HTMLInputElement>('#new-portfolio-name')!;
    expect(name.getAttribute('aria-invalid')).toBe('true');
    expect(el.querySelector('#' + name.getAttribute('aria-describedby'))?.textContent).toContain(
      'Enter a name.',
    );
    const cash = el.querySelector<HTMLInputElement>('#new-portfolio-cash')!;
    expect(el.querySelector('#' + cash.getAttribute('aria-describedby'))?.textContent).toContain(
      'above 0',
    );
  });
});
