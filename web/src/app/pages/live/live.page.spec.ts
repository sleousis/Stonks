import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { StreamStatusView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { StreamService } from '../../api/stream.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { nextRequest, page, tick } from '../../../testing/http';
import { refreshFails } from '../../../testing/refresh';
import { EngineControlPanel } from './engine-control-panel';
import { LivePage } from './live.page';
import { engine, pnlRow, status, statusWithPnl } from './live-test-fixtures';

/** The admin control panel has its own spec; here it stays quiet. */
@Component({ selector: 'app-engine-control-panel', template: '' })
class QuietControlPanel {}

describe('LivePage', () => {
  let fixture: ComponentFixture<LivePage>;
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    TestBed.overrideComponent(LivePage, {
      remove: { imports: [EngineControlPanel] },
      add: { imports: [QuietControlPanel] },
    });
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  async function render(view: StreamStatusView): Promise<HTMLElement> {
    fixture = TestBed.createComponent(LivePage);
    fixture.detectChanges();
    (await nextRequest(http, '/api/stream/status')).flush(view);
    await tick();
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('shows a running engine with its stream and speed', async () => {
    const el = await render(status({ engines: [engine({ real_money: true })] }));
    const card = el.querySelector('.engine')!;
    // It leads with what it serves, its id on a quiet line (F123).
    expect(card.querySelector('h2')!.textContent).toContain('Real-money books, US market');
    expect(card.querySelector('.engine-id')!.textContent).toContain('intraday');
    // An engine that drives real money: the LIVE stamp and the brass frame (F9).
    expect(card.querySelector('app-mode-stamp')!.textContent).toContain('LIVE');
    expect(card.classList).toContain('live-frame');
    expect(card.textContent).toContain('Minutes processed');
    expect(card.textContent).not.toContain('Bars closed');
    expect(card.textContent).toContain('Running');
    expect(card.textContent).toContain('Price stream');
    expect(card.textContent).toContain('Connected');
    expect(card.textContent).toContain('3 s ago');
    expect(card.textContent).toContain('175');
    expect(card.textContent).toContain('Median under 50 ms, 95% under 250 ms');
    expect(card.textContent).toContain('Median under 500 ms, 95% under 1 s');
    expect(el.querySelector('.banner')).toBeNull();
    // The standfirst is built from the data.
    expect(el.querySelector('.standfirst')!.textContent).toContain('1 engine reports.');
  });

  it('keeps the engines when a refresh fails, and says how old they are', async () => {
    const el = await render(status({ engines: [engine({ real_money: true })] }));
    await refreshFails(fixture, http, '/api/stream/status');
    expect(el.querySelector('.engine h2')!.textContent).toContain('Real-money books');
    expect(el.querySelector('app-error-state')).toBeNull();
    expect(el.querySelector('app-refresh-note')!.textContent).toContain('Could not refresh');
  });

  it('flags a silent engine and lists failed steps', async () => {
    const el = await render(
      status({
        engines: [
          engine({ deadman: 'silent', silent_seconds: 420, handler_errors: { decide: 2 } }),
        ],
      }),
    );
    expect(el.querySelector('.banner')!.textContent).toContain('1 engine needs');
    const card = el.querySelector('.engine')!;
    expect(card.getAttribute('data-tone')).toBe('negative');
    expect(card.textContent).toContain('Silent');
    expect(card.textContent).toContain('7 min');
    expect(card.textContent).toContain('Steps that failed');
    expect(card.textContent).toContain('decide');
    expect(card.textContent).toContain('2 times');
  });

  it('shows a stream problem as a note', async () => {
    const base = engine();
    const el = await render(
      status({
        engines: [engine({ stream: { ...base.stream!, last_error: 'connect refused' } })],
      }),
    );
    expect(el.querySelector('.problem[role="note"]')!.textContent).toContain('connect refused');
  });

  it('shows no raw stream error when the server sends none', async () => {
    const stream = { ...engine().stream!, last_error: 'The price feed had a problem.' };
    const el = await render(status({ engines: [engine({ stream })] }));
    expect(el.querySelector('.problem')!.textContent).toContain('The price feed had a problem.');
    expect(el.querySelector('app-admin-detail details')).toBeNull();
  });

  it('keeps the raw stream error an admin gets behind a details line', async () => {
    const stream = {
      ...engine().stream!,
      last_error: 'The price feed had a problem.',
      last_error_detail: 'OSError: gone',
    };
    vi.spyOn(TestBed.inject(SessionService), 'isAdmin').mockReturnValue(true);
    const el = await render(status({ engines: [engine({ stream })] }));
    expect(el.querySelector('app-admin-detail code')!.textContent).toBe('OSError: gone');
  });

  it('names the price feed that went silent and counts the gaps still open', async () => {
    const stream = { ...engine().stream!, silent_feeds: ['us'], gaps: 3, gaps_open: 2 };
    const el = await render(status({ engines: [engine({ stream })] }));
    const note = el.querySelector('.problem[role="note"]')!;
    expect(note.textContent).toContain('No prices right now: US shares.');
    const open = [...el.querySelectorAll('.fact-list > div')].find(
      (row) => row.querySelector('dt')!.textContent === 'Gaps still open',
    )!;
    expect(open.querySelector('dd')!.textContent).toBe('2');
  });

  it('says nothing about silent feeds while all of them send prices', async () => {
    const el = await render(status());
    expect(el.textContent).not.toContain('No prices right now');
  });

  it('says when the stream sends only delayed prices', async () => {
    const base = engine();
    const el = await render(
      status({
        engines: [engine({ stream: { ...base.stream!, delayed_only: true, delayed_events: 12 } })],
      }),
    );
    expect(el.querySelector('.problem[role="note"]')!.textContent).toContain('Delayed prices only');
  });

  it('says the engine is turned off and how an admin turns it on', async () => {
    const el = await render(status({ engines: [], engine_enabled: false, engine_state: 'off' }));
    expect(el.textContent).toContain('The intraday engine is turned off');
    expect(el.querySelector('.standfirst')!.textContent).toContain('Intraday trading is off');
    const steps = el.querySelector('ol.first-steps')!;
    expect(steps.querySelectorAll('li').length).toBe(3);
    expect(steps.querySelector('a[href="/ops/settings"]')!.textContent).toContain(
      'System settings',
    );
    // Inside a panel like every other empty state, and never called live or an error.
    expect(el.querySelector('section.panel app-empty-state')).not.toBeNull();
    expect(el.querySelector('h1')!.textContent).toContain('Intraday engine');
    expect(el.textContent).not.toMatch(/live engine/i);
    expect(el.querySelector('app-error-state')).toBeNull();
    // One empty state while it is off: no P&L panel, no alarm footnote.
    expect(el.querySelectorAll('section.panel').length).toBe(1);
    expect(el.querySelector('.pnl')).toBeNull();
  });

  it('points to the schedule while it waits for the open', async () => {
    const el = await render(status({ engines: [], engine_state: 'not_started' }));
    const link = el.querySelector<HTMLAnchorElement>('a[href="/ops/schedule"]')!;
    expect(link.textContent).toContain('Open schedule');
    expect(el.querySelector('.first-steps')).toBeNull();
  });

  it('keeps the stopped engine on the page while it is turned off', async () => {
    const stopped = engine({ stage: 'stopped', deadman: 'stopped', live: false });
    const el = await render(status({ engine_state: 'off', engines: [stopped] }));
    expect(el.textContent).toContain('The intraday engine is turned off');
    expect(el.querySelector('.engine')!.textContent).toContain('Stopped');
  });

  it('never shows a paper engine that runs as real money', async () => {
    const el = await render(status());
    const card = el.querySelector('.engine')!;
    expect(card.querySelector('h2')!.textContent).toContain('Paper books');
    expect(card.querySelector('app-mode-stamp')!.textContent).toContain('PAPER');
    expect(card.classList).not.toContain('live-frame');
  });

  it('announces a change of state politely, and nothing on the first load', async () => {
    const el = await render(status());
    const region = el.querySelector('[role="status"][aria-live="polite"]')!;
    expect(region.textContent!.trim()).toBe('');
    Array.from(el.querySelectorAll('button'))
      .find((b) => b.textContent!.includes('Refresh'))!
      .click();
    fixture.detectChanges();
    const crashed = engine({ stage: 'crashed', live: false });
    (await nextRequest(http, '/api/stream/status')).flush(
      status({ engine_state: 'crashed', engines: [crashed] }),
    );
    await tick();
    fixture.detectChanges();
    expect(region.textContent).toContain('Crashed');
    expect(el.querySelector('.banner')!.textContent).toContain('1 engine needs');
  });

  it('says when intraday P&L is not kept, and reads no rows', async () => {
    const el = await render(status());
    const pnl = el.querySelector('.pnl')!;
    expect(pnl.querySelector('h2')!.textContent).toContain('Intraday P&L by portfolio');
    expect(pnl.textContent).toContain('not kept');
    expect(pnl.querySelector('.pnl-line')).toBeNull();
    expect(el.querySelector('.footnote')).toBeNull();
  });

  it('shows the latest intraday P&L of the default portfolio', async () => {
    const el = await render(statusWithPnl());
    const req = await nextRequest(http, '/api/risk/intraday');
    expect(req.request.urlWithParams).toContain('limit=1');
    expect(req.request.urlWithParams).not.toContain('portfolio_id');
    req.flush(page([pnlRow({ stale_marks: 1, unmarked: 1 })]));
    await tick();
    fixture.detectChanges();
    const line = el.querySelector('.pnl-line')!;
    expect(line.querySelector('h3')!.textContent).toContain('Your portfolio');
    expect(line.textContent).toContain('+1.25%');
    expect(line.textContent).toContain('-0.25%');
    expect(line.textContent).toContain('1,250');
    // The P&L chart names each portfolio and its figure for screen readers.
    const chart = el.querySelector('.pnl-chart')!;
    expect(chart.getAttribute('role')).toBe('img');
    expect(chart.getAttribute('aria-label')).toContain('Your portfolio');
    expect(line.querySelector('.problem')!.textContent).toContain('2 held names');
  });

  it('marks a real-money portfolio with the LIVE stamp, brass figures and frame (F9)', async () => {
    const ctx = TestBed.inject(PortfolioContextService);
    Object.defineProperty(ctx, 'options', {
      value: signal([
        { id: 'pf_live', name: 'Real book', trading: 'live', live_stage: 'live_small' },
        { id: 'pf_paper', name: 'Practice', trading: 'paper' },
      ]),
    });
    const el = await render(statusWithPnl());
    let pending = http.match((r) => r.url.includes('/api/risk/intraday'));
    for (let i = 0; i < 5 && pending.length < 2; i++) {
      await tick();
      pending = [...pending, ...http.match((r) => r.url.includes('/api/risk/intraday'))];
    }
    expect(pending.length).toBe(2);
    for (const req of pending) req.flush(page([pnlRow()]));
    await tick();
    fixture.detectChanges();
    const [live, paper] = [...el.querySelectorAll('.pnl-line')];
    expect(live.classList).toContain('live');
    expect(live.querySelector('h3 app-mode-stamp')!.textContent).toContain('LIVE');
    expect(live.querySelector('.pnl-facts dd')!.classList).toContain('brass');
    expect(paper.classList).not.toContain('live');
    expect(paper.querySelector('h3 app-mode-stamp')!.textContent).toContain('PAPER');
    expect(paper.querySelector('.pnl-facts dd')!.classList).not.toContain('brass');
  });

  it('never stamps a portfolio PAPER when the portfolio list could not be read', async () => {
    const loading = TestBed.inject(PortfolioContextService).load();
    (await nextRequest(http, '/api/portfolios')).flush(
      { title: 'x', status: 503 },
      { status: 503, statusText: 'Unavailable' },
    );
    await loading;
    const el = await render(statusWithPnl());
    (await nextRequest(http, '/api/risk/intraday')).flush(page([pnlRow()]));
    await tick();
    fixture.detectChanges();
    const line = el.querySelector('.pnl-line')!;
    expect(line.querySelector('h3 app-mode-stamp')!.textContent).toContain('LIVE');
    expect(line.textContent).not.toContain('PAPER');
  });

  it('stamps nothing LIVE for someone who has no portfolio', async () => {
    const loading = TestBed.inject(PortfolioContextService).load();
    (await nextRequest(http, '/api/portfolios')).flush(page([]));
    await loading;
    const el = await render(statusWithPnl());
    (await nextRequest(http, '/api/risk/intraday')).flush(page([]));
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('.pnl-line')!.textContent).not.toContain('LIVE');
  });

  it('waits for the first read of the portfolio list before it shows P&L', async () => {
    const loading = TestBed.inject(PortfolioContextService).load();
    const list = await nextRequest(http, '/api/portfolios');
    await render(statusWithPnl());
    http.expectNone((r) => r.url.includes('/api/risk/intraday'));
    list.flush(page([{ id: 'pf_1', name: 'Practice', trading: 'paper', is_default: true }]));
    await loading;
    fixture.detectChanges();
    (await nextRequest(http, '/api/risk/intraday')).flush(page([pnlRow()]));
    await tick();
    fixture.detectChanges();
    const line = (fixture.nativeElement as HTMLElement).querySelector('.pnl-line')!;
    expect(line.querySelector('h3')!.textContent).toContain('Practice');
    expect(line.querySelector('h3 app-mode-stamp')!.textContent).toContain('PAPER');
  });

  it('says when a portfolio has no intraday rows yet', async () => {
    const el = await render(statusWithPnl());
    (await nextRequest(http, '/api/risk/intraday')).flush(page([]));
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('.pnl-line')!.textContent).toContain('No intraday rows yet');
  });

  it('labels each engine section by its heading and its id', async () => {
    const el = await render(status({ engines: [engine({ live: false })] }));
    const section = el.querySelector('.engine > section')!;
    const name = section
      .getAttribute('aria-labelledby')!
      .split(' ')
      .map((id) => el.querySelector(`#${id}`)!.textContent?.trim())
      .join(' ');
    expect(name).toContain('Paper books, US market');
    expect(name).toContain('intraday');
    expect(el.querySelector('.engine')!.classList).not.toContain('live-frame');
    expect(el.querySelector('.engine app-mode-stamp')!.textContent).toContain('PAPER');
  });

  it('refreshes on demand', async () => {
    const el = await render(status());
    const button = Array.from(el.querySelectorAll('button')).find((b) =>
      b.textContent!.includes('Refresh'),
    )!;
    button.click();
    fixture.detectChanges();
    (await nextRequest(http, '/api/stream/status')).flush(
      status({ engines: [], engine_state: 'not_started' }),
    );
    await tick();
    fixture.detectChanges();
    expect(el.textContent).toContain('The engine is not running');
  });

  it('shows an error with a retry', async () => {
    fixture = TestBed.createComponent(LivePage);
    fixture.detectChanges();
    (await nextRequest(http, '/api/stream/status')).flush(
      { title: 'Boom', status: 500, detail: 'down' },
      { status: 500, statusText: 'Server Error' },
    );
    await tick();
    fixture.detectChanges();
    expect((fixture.nativeElement as HTMLElement).textContent).toContain(
      'Could not load the intraday engine',
    );
  });
});

describe('StreamService', () => {
  it('reads the status route', async () => {
    TestBed.configureTestingModule({ providers: [...provideApi(), provideHttpClientTesting()] });
    const http = TestBed.inject(HttpTestingController);
    const pending = TestBed.inject(StreamService).status();
    (await nextRequest(http, '/api/stream/status')).flush(status());
    expect((await pending).deadman_minutes).toBe(5);
    http.verify();
  });
});
