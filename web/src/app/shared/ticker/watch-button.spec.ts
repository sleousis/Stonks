import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { TRADER, VIEWER } from '../../../testing/auth-fixtures';
import { nextRequest, page, tick } from '../../../testing/http';
import { WatchButton } from './watch-button';

const TECH = {
  id: 'wl_1',
  name: 'Tech',
  tickers: ['AAPL.US'],
  created_at: '2026-12-15T00:00:00Z',
  updated_at: '2026-12-15T00:00:00Z',
};

describe('WatchButton (REQ-UX-NAV-10)', () => {
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({ providers: [...provideApi(), provideHttpClientTesting()] });
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  async function render(me: typeof TRADER | null, compact = false) {
    if (me) {
      const session = TestBed.inject(SessionService);
      const loading = session.load();
      (await nextRequest(http, '/api/auth/me')).flush(me);
      await loading;
    }
    const fixture = TestBed.createComponent(WatchButton);
    fixture.componentRef.setInput('ticker', 'MSFT.US');
    fixture.componentRef.setInput('compact', compact);
    fixture.detectChanges();
    (await nextRequest(http, '/api/watchlists')).flush(page([TECH]));
    await tick();
    fixture.detectChanges();
    return { fixture, el: fixture.nativeElement as HTMLElement };
  }

  it('adds the ticker to your list in one tap and says so', async () => {
    const { fixture, el } = await render(TRADER);
    const button = el.querySelector<HTMLButtonElement>('button')!;
    expect(button.getAttribute('aria-pressed')).toBe('false');
    expect(button.title).toBe('Add to Tech');
    button.click();
    (await nextRequest(http, '/api/watchlists')).flush(page([TECH]));
    const put = await nextRequest(http, '/api/watchlists/wl_1', 'PATCH');
    expect(put.request.body).toEqual({ tickers: ['AAPL.US', 'MSFT.US'] });
    put.flush({ ...TECH, tickers: ['AAPL.US', 'MSFT.US'] });
    await tick();
    fixture.detectChanges();
    expect(button.getAttribute('aria-pressed')).toBe('true');
    expect(button.textContent).toContain('Watching');
    expect(el.querySelector('[role="status"]')?.textContent).toBe('MSFT.US added to Tech');
  });

  it('says the list did not change when the save fails', async () => {
    const { fixture, el } = await render(TRADER);
    el.querySelector<HTMLButtonElement>('button')!.click();
    (await nextRequest(http, '/api/watchlists')).flush(page([TECH]));
    (await nextRequest(http, '/api/watchlists/wl_1', 'PATCH')).flush(null, {
      status: 500,
      statusText: 'Server Error',
    });
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('did not change');
  });

  it('shows nothing to someone who cannot change lists', async () => {
    const { el } = await render(null);
    expect(el.querySelector('button')).toBeNull();
  });

  it('tells a viewer which role watching needs (REQ-UX-ROLE-10)', async () => {
    const { el } = await render(VIEWER);
    expect(el.querySelector('button.watch')).toBeNull();
    expect(el.querySelector('.permission-note')?.textContent).toContain('Watch:');
  });

  it('keeps a compact row quiet for a viewer, the page says it once', async () => {
    const { el } = await render(VIEWER, true);
    expect(el.querySelector('button.watch')).toBeNull();
    expect(el.querySelector('.permission-note')).toBeNull();
  });
});
