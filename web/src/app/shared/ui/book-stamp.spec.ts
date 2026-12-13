import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import type { PortfolioRef } from '../../api/portfolios.service';
import { provideApi } from '../../api/provide-api';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { nextRequest, page, tick } from '../../../testing/http';
import { book } from '../../../testing/portfolio-fixtures';
import { BookStamp } from './book-stamp';

/** BOOKS-X-1: a books page title carries the shown portfolio's stamp. */
describe('BookStamp', () => {
  let http: HttpTestingController;

  beforeEach(() => {
    localStorage.removeItem('stonks.portfolio');
    TestBed.configureTestingModule({ providers: [...provideApi(), provideHttpClientTesting()] });
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  async function render(books: PortfolioRef[]) {
    const fixture = TestBed.createComponent(BookStamp);
    void TestBed.inject(PortfolioContextService).load();
    fixture.detectChanges();
    (await nextRequest(http, '/api/portfolios')).flush(page(books));
    await tick(2);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  const stamp = (el: HTMLElement) => el.querySelector('app-mode-stamp .stamp');

  it('stamps a paper portfolio PAPER with screen reader text', async () => {
    const el = await render([book({ id: 'pf_1', name: 'Main', is_default: true })]);
    expect(stamp(el)?.getAttribute('data-mode')).toBe('paper');
    expect(stamp(el)?.textContent).toContain('PAPER');
    expect(stamp(el)?.textContent).toContain('simulated money');
  });

  it('stamps a real-money portfolio LIVE', async () => {
    const el = await render([
      book({ id: 'pf_1', name: 'Real', is_default: true, trading: 'live' }),
    ]);
    expect(stamp(el)?.getAttribute('data-mode')).toBe('live');
    expect(stamp(el)?.textContent).toContain('real money');
  });

  it('stamps Broker paper BROKER PAPER, never LIVE', async () => {
    const el = await render([
      book({
        id: 'pf_1',
        name: 'IBKR paper',
        is_default: true,
        kind: 'broker',
        trading: 'paper',
        live_stage: 'broker_paper',
      }),
    ]);
    expect(stamp(el)?.getAttribute('data-mode')).toBe('paper');
    expect(stamp(el)?.textContent).toContain('BROKER PAPER');
  });

  it('stamps a read-only broker account READ ONLY', async () => {
    const el = await render([
      book({ id: 'pf_1', name: 'Degiro', is_default: true, kind: 'broker', trading: 'paper' }),
    ]);
    expect(stamp(el)?.getAttribute('data-mode')).toBe('read-only');
  });

  it('shows nothing before a portfolio is known', async () => {
    const el = await render([]);
    expect(stamp(el)).toBeNull();
  });
});
