import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { StreamStatusView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { StreamService } from '../../api/stream.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { nextRequest, page, tick } from '../../../testing/http';
import { LivePage } from './live.page';
import { engine, pnlRow, status, statusWithPnl } from './live-test-fixtures';

describe('LivePage', () => {
  let fixture: ComponentFixture<LivePage>;
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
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
    const el = await render(status());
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
    expect(el.querySelector('.raw-error')).toBeNull();
  });

  it('keeps the raw stream error an admin gets behind a details line', async () => {
    const stream = {
      ...engine().stream!,
      last_error: 'The price feed had a problem.',
      last_error_detail: 'OSError: gone',
    };
    const el = await render(status({ engines: [engine({ stream })] }));
    expect(el.querySelector('.raw-error code')!.textContent).toBe('OSError: gone');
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

  it('says when no engine runs and when intraday is off', async () => {
    const el = await render(status({ engines: [], streaming_enabled: false }));
    expect(el.textContent).toContain('No intraday engine running');
    expect(el.textContent).toContain('Intraday trading is off');
    // Inside a panel like every other empty state, and never called live.
    expect(el.querySelector('section.panel app-empty-state')).not.toBeNull();
    expect(el.querySelector('h1')!.textContent).toContain('Intraday engine');
    expect(el.textContent).not.toMatch(/live engine/i);
    // One empty state while it is off: no P&L panel, no alarm footnote.
    expect(el.querySelectorAll('section.panel').length).toBe(1);
    expect(el.querySelector('.pnl')).toBeNull();
    expect(el.textContent).not.toContain('closed bar');
  });

  it('points to the schedule when minute prices are on but no engine reported', async () => {
    const el = await render(status({ engines: [], streaming_enabled: true }));
    const link = el.querySelector<HTMLAnchorElement>('a[href="/ops/schedule"]')!;
    expect(link.textContent).toContain('Open schedule');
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
    (await nextRequest(http, '/api/stream/status')).flush(status({ engines: [] }));
    await tick();
    fixture.detectChanges();
    expect(el.textContent).toContain('No intraday engine running');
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
