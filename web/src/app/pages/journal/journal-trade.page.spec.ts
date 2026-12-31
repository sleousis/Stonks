import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { moneyHidden } from '../../core/format/format';
import { ToastService } from '../../core/notify/toast.service';
import { nextRequest, tick } from '../../../testing/http';
import { JournalTradePage } from './journal-trade.page';
import { detail, leg } from './journal.fixtures';

describe('JournalTradePage', () => {
  let fixture: ComponentFixture<JournalTradePage>;
  let controller: HttpTestingController;
  let el: HTMLElement;

  async function settle(): Promise<void> {
    for (let i = 0; i < 4; i++) {
      await tick(5);
      fixture.detectChanges();
    }
  }

  function create(canWrite: boolean, tradeId = '7') {
    TestBed.configureTestingModule({
      imports: [JournalTradePage],
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        {
          provide: SessionService,
          useValue: {
            me: signal(null),
            can: () => canWrite,
            whyNot: () => (canWrite ? null : 'Traders only.'),
            csrfToken: () => null,
            status: signal('signed-in'),
          },
        },
      ],
    });
    controller = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(JournalTradePage);
    fixture.componentRef.setInput('tradeId', tradeId);
    el = fixture.nativeElement;
    fixture.detectChanges();
  }

  async function load(trade = detail()): Promise<void> {
    (await nextRequest(controller, '/api/journal/trades/7')).flush(trade);
    (await nextRequest(controller, '/api/journal/playbooks')).flush({
      items: [],
      total: 0,
      limit: 500,
      offset: 0,
    });
    (await nextRequest(controller, '/api/journal/labels')).flush({
      tags: ['earnings'],
      mistakes: [],
    });
    await settle();
    (await nextRequest(controller, '/api/journal/trades/7/images')).flush(images);
    await settle();
    for (const r of controller.match((req) => req.url.includes('/api/journal/images/'))) {
      r.flush(new Blob([new Uint8Array([137, 80, 78, 71])], { type: 'image/png' }));
    }
    // The price chart of the trade's period (REQ-BOOKS-JRN-15).
    for (const r of controller.match((req) => req.url.startsWith('/api/charts/'))) {
      chartAsks.push(r.request.urlWithParams);
      r.flush({
        ticker: trade.ticker,
        interval: '1d',
        bars: [],
        truncated: false,
        portfolio_id: null,
        fills: [],
        signals: [],
      });
    }
    await settle();
  }

  let chartAsks: string[] = [];
  beforeEach(() => (chartAsks = []));

  let images: {
    id: string;
    trade_id: number;
    content_type: string;
    size_bytes: number;
    created_at: string;
  }[] = [];
  beforeEach(() => (images = []));

  it('shows the screenshots kept with the review', async () => {
    images = [
      {
        id: 'img_00000000000000aa',
        trade_id: 7,
        content_type: 'image/png',
        size_bytes: 4,
        created_at: '2026-03-06T10:00:00Z',
      },
    ];
    // Vitest 5.1.2 cannot read a Blob made by jsdom 31.3 (its issue 12288).
    const url = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:shot');
    create(true);
    await load();
    expect(el.textContent).toContain('Screenshots');
    expect(el.textContent).toContain('1 of 3');
    const shots = [...el.querySelectorAll<HTMLImageElement>('.shots img')];
    expect(shots.map((shot) => shot.src)).toEqual(['blob:shot']);
    expect(url).toHaveBeenCalledTimes(1);
    url.mockRestore();
  });

  it('keeps a review holding markup as plain text in the form', async () => {
    // REQ-BOOKS-SEC-1: a script payload in a review never runs.
    const payload = '<img src=x onerror="window.__xss=1"><script>window.__xss=1</script>';
    create(true);
    await load(detail({ review: payload }));
    expect(el.querySelector<HTMLTextAreaElement>('#review-text')!.value).toBe(payload);
    expect(el.querySelector('.review-panel img, .review-panel script')).toBeNull();
    expect((window as unknown as { __xss?: number }).__xss).toBeUndefined();
  });

  it('shows the legs with R, excursions and the stop it came from', async () => {
    create(true);
    await load();
    const text = el.textContent ?? '';
    expect(text).toContain('Long AAPL.US');
    expect(text).toContain('+2.0R');
    expect(text).toContain('75.0%');
    expect(text).toContain('the trade plan on the order');
    expect(el.querySelector<HTMLInputElement>('#tags')!.value).toBe('earnings');
    // BOOKS-X-1: the trade's portfolio stamp sits next to the title.
    expect(el.querySelector('app-page-header .title-row app-book-stamp')).not.toBeNull();
  });

  it('shows the day of the close an open leg is marked at', async () => {
    create(true);
    const open = leg({
      is_open: true,
      exit_at: null,
      exit_price: 117,
      mark_date: '2026-03-19',
      exit_trigger: null,
    });
    await load(detail({ legs: [open] }));
    const text = el.textContent ?? '';
    expect(text).toContain('Last close');
    expect(text).toMatch(/on .*19.*2026|on .*2026.*19/);
  });

  it('says why the moves are empty and where an outside trade came from', async () => {
    create(true);
    const gap = leg({
      mae_pct: null,
      mfe_pct: null,
      exit_efficiency: null,
      excursions_missing: 'partial_bars',
    });
    await load(detail({ legs: [gap], source: 'broker' }));
    const text = el.textContent ?? '';
    expect(text).toContain('Daily prices are missing for part of this trade');
    expect(text).toContain('Synced from your broker');
  });

  it('never says a ticker has no prices when none fell inside the trade (U-16)', async () => {
    create(true);
    const none = { mae_pct: null, mfe_pct: null, exit_efficiency: null };
    const day = leg({ ...none, excursions_missing: 'no_bars', is_open: false });
    const open = leg({ ...none, excursions_missing: 'no_bars', is_open: true, mark_date: null });
    await load(detail({ legs: [day, open] }));
    const text = el.textContent ?? '';
    expect(text).toContain('No closing price fell inside this trade, so the moves are not shown.');
    expect(text).toContain('No closing price has come in since this trade opened');
    expect(text).not.toContain('stored for this ticker');
    // A last fill is not called a close, and nothing denies the closes the chart shows.
    expect(text).toContain('Last price');
    expect(text).toContain('No close since this trade opened, last fill price shown');
    expect(text).not.toContain('No close stored');
  });

  it('saves the review with parsed labels and the plan flag', async () => {
    create(true);
    await load();
    const mistakes = el.querySelector<HTMLInputElement>('#mistakes')!;
    mistakes.value = 'Late entry, sized too big';
    mistakes.dispatchEvent(new Event('input'));
    const broke = Array.from(el.querySelectorAll<HTMLButtonElement>('[role=radio]')).find(
      (b) => b.textContent?.trim() === 'Broke it',
    )!;
    broke.click();
    fixture.detectChanges();
    el.querySelector<HTMLFormElement>('form.review')!.dispatchEvent(new Event('submit'));
    const put = await nextRequest(controller, '/api/journal/trades/7/review', 'PUT');
    expect(put.request.body).toEqual({
      tags: ['earnings'],
      mistakes: ['late entry', 'sized too big'],
      playbook_id: null,
      followed_plan: false,
      review: null,
    });
    put.flush({});
    await settle();
    for (const r of controller.match(() => true))
      r.flush(r.request.url.endsWith('/7') ? detail() : {});
  });

  it('asks for the prices of the trade period', async () => {
    create(true);
    await load();
    expect(chartAsks.length).toBe(1);
    expect(chartAsks[0]).toContain('/api/charts/AAPL.US');
    expect(chartAsks[0]).toContain('start=2026-02-20');
    expect(chartAsks[0]).toContain('end=2026-03-15');
    expect(el.textContent).toContain('Price while held');
  });

  it('shows the earlier versions of the review with who saved them', async () => {
    create(true);
    await load();
    const history = el.querySelector<HTMLDetailsElement>('details.review-history')!;
    history.open = true;
    history.dispatchEvent(new Event('toggle'));
    fixture.detectChanges();
    (await nextRequest(controller, '/api/journal/trades/7/review-history')).flush({
      items: [
        {
          version: 2,
          tags: ['earnings'],
          mistakes: ['late entry'],
          playbook_id: null,
          playbook_name: null,
          followed_plan: false,
          review: 'chased it',
          saved_by: 'user:u1',
          saved_at: '2026-03-06T10:00:00Z',
        },
        {
          version: 1,
          tags: [],
          mistakes: [],
          playbook_id: null,
          playbook_name: null,
          followed_plan: null,
          review: 'first look',
          saved_by: 'user:u1',
          saved_at: '2026-03-05T10:00:00Z',
        },
      ],
      total: 2,
      limit: 500,
      offset: 0,
    });
    await settle();
    const text = history.textContent ?? '';
    expect(text).toContain('Version 2');
    expect(text).toContain('Version 1');
    expect(text).toContain('chased it');
    expect(text).toContain('first look');
    expect(text).toContain('user:u1');
    expect(text).toContain('Broke the plan');
  });

  it('shows an earlier version holding markup as text, never as HTML', async () => {
    // REQ-BOOKS-SEC-1: a script payload in a saved version never runs.
    const payload = '<img src=x onerror="window.__xss=1"><script>window.__xss=1</script>';
    create(true);
    await load();
    const history = el.querySelector<HTMLDetailsElement>('details.review-history')!;
    history.open = true;
    history.dispatchEvent(new Event('toggle'));
    fixture.detectChanges();
    (await nextRequest(controller, '/api/journal/trades/7/review-history')).flush({
      items: [
        {
          version: 1,
          tags: [payload],
          mistakes: [],
          playbook_id: null,
          playbook_name: null,
          followed_plan: null,
          review: payload,
          saved_by: 'user:u1',
          saved_at: '2026-03-05T10:00:00Z',
        },
      ],
      total: 1,
      limit: 500,
      offset: 0,
    });
    await settle();
    expect(history.querySelector('.history-text')?.textContent).toBe(payload);
    expect(history.querySelector('img, script')).toBeNull();
    expect((window as unknown as { __xss?: number }).__xss).toBeUndefined();
  });

  it('offers labels to pick from, and keeps Save in a bar of its own (REQ-BOOKS-PERF-2)', async () => {
    create(true);
    await load(detail({ tags: [] }));
    const pill = (name: string) =>
      [...el.querySelectorAll<HTMLButtonElement>('app-label-picks button')].find(
        (b) => b.textContent?.trim() === name,
      )!;
    pill('earnings').click();
    // No mistakes used yet: a few common ones to start from.
    pill('late entry').click();
    fixture.detectChanges();
    expect(el.querySelector<HTMLInputElement>('#tags')!.value).toBe('earnings');
    expect(el.querySelector<HTMLInputElement>('#mistakes')!.value).toBe('late entry');
    const save = el.querySelector('.save-bar button[type=submit]')!;
    expect(save.textContent).toContain('Save review');
    // Pressing it keeps the field's focus, or the bar moves away before the tap lands.
    const press = new MouseEvent('mousedown', { bubbles: true, cancelable: true });
    save.dispatchEvent(press);
    expect(press.defaultPrevented).toBe(true);
  });

  it('masks amounts in a review while money is hidden (REQ-BOOKS-X-10)', async () => {
    moneyHidden.set(true);
    try {
      create(false);
      await load(detail({ review: 'lost $1,250.00 on a 2R idea' }));
      expect(el.textContent).not.toContain('1,250');
      expect(el.textContent).toContain('on a 2R idea');
    } finally {
      moneyHidden.set(false);
    }
  });

  it('reads only without portfolio.manage', async () => {
    create(false);
    await load(detail({ review: 'held to plan' }));
    expect(el.querySelector('form.review')).toBeNull();
    expect(el.querySelector('.review-panel')!.textContent).toContain('held to plan');
    expect(el.querySelector('.review-panel')!.textContent).toContain('Followed the plan');
    expect(el.querySelector('app-permission-note')).not.toBeNull();
  });

  it('treats a link with no trade number as not found, without asking the API', async () => {
    create(true, 'abc');
    // The labels and playbooks still load; the trade itself is never asked for.
    (await nextRequest(controller, '/api/journal/playbooks')).flush({
      items: [],
      total: 0,
      limit: 500,
      offset: 0,
    });
    (await nextRequest(controller, '/api/journal/labels')).flush({ tags: [], mistakes: [] });
    await settle();
    controller.expectNone((r) => r.url.includes('/api/journal/trades/'));
    expect(el.textContent).toContain('This trade is not in your journal');
    expect(el.querySelector('app-error-state')).toBeNull();
    expect(el.querySelector('app-empty-state a')?.getAttribute('href')).toBe('/journal');
  });

  it('keeps the typed review and says why a save failed (REQ-BOOKS-ST-5)', async () => {
    create(true);
    expect(el.querySelector('app-loading-state')).not.toBeNull();
    await load();
    const mistakes = el.querySelector<HTMLInputElement>('#mistakes')!;
    mistakes.value = 'late entry';
    mistakes.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    const submit = () =>
      el.querySelector<HTMLFormElement>('form.review')!.dispatchEvent(new Event('submit'));
    submit();
    (await nextRequest(controller, '/api/journal/trades/7/review', 'PUT')).flush(
      { title: 'x', status: 422, detail: 'A label is at most 40 letters.' },
      { status: 422, statusText: 'Unprocessable' },
    );
    await settle();
    expect(el.querySelector('form.review [role=alert]')?.textContent).toBe(
      'A label is at most 40 letters. Check the form and try again.',
    );
    expect(el.querySelector<HTMLInputElement>('#mistakes')!.value).toBe('late entry');
    expect(TestBed.inject(ToastService).toasts()).toEqual([]);

    // REQ-BOOKS-ST-4: a save that works reads the trade and the labels again.
    submit();
    (await nextRequest(controller, '/api/journal/trades/7/review', 'PUT')).flush({});
    (await nextRequest(controller, '/api/journal/trades/7')).flush(
      detail({ mistakes: ['late entry'] }),
    );
    (await nextRequest(controller, '/api/journal/labels')).flush({
      tags: ['earnings'],
      mistakes: ['late entry'],
    });
    await settle();
    expect(el.querySelector('form.review [role=alert]')).toBeNull();
  });
});
