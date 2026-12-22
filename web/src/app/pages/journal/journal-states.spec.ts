import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type Type, signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { formatDate, isoDay } from '../../core/format/format';
import { ToastService } from '../../core/notify/toast.service';
import { nextRequest, page, tick } from '../../../testing/http';
import { JournalCalendar } from './journal-calendar';
import { JournalDayNote } from './journal-day-note';
import { JournalMistakes } from './journal-mistakes';
import { JournalOrphans } from './journal-orphans';
import { JournalPlaybooks } from './journal-playbooks';
import { JournalResults } from './journal-results';
import { JournalTrades } from './journal-trades';
import { calendar, group } from './journal.fixtures';

const BUSY = { title: 'x', status: 503, detail: 'The database is busy.' };
const UNAVAILABLE = { status: 503, statusText: 'Unavailable' };

/** Loading, partial, stale and failed states of the journal (REQ-BOOKS-ST-1 to ST-5, X-5). */
describe('journal states', () => {
  let http: HttpTestingController;
  let el: HTMLElement;

  function setup<T>(component: Type<T>): ComponentFixture<T> {
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        {
          provide: SessionService,
          useValue: {
            me: signal(null),
            status: signal('signed-in'),
            can: () => true,
            whyNot: () => null,
            csrfToken: () => null,
          },
        },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(component);
    el = fixture.nativeElement;
    fixture.detectChanges();
    return fixture;
  }

  async function settle(fixture: ComponentFixture<unknown>): Promise<void> {
    for (let i = 0; i < 4; i++) {
      await tick(5);
      fixture.detectChanges();
    }
  }

  function retry(): void {
    el.querySelector<HTMLButtonElement>('app-error-state button')!.click();
  }

  function type(selector: string, value: string): void {
    const field = el.querySelector<HTMLInputElement>(selector)!;
    field.value = value;
    field.dispatchEvent(new Event('input'));
  }

  for (const [name, component] of [
    ['trades', JournalTrades],
    ['calendar', JournalCalendar],
    ['results', JournalResults],
    ['playbooks', JournalPlaybooks],
    ['day note', JournalDayNote],
  ] as [string, Type<unknown>][]) {
    it(`shows a skeleton in the ${name} at the first render`, () => {
      setup(component);
      expect(el.querySelector('app-loading-state')).not.toBeNull();
    });
  }

  it('marks a partial calendar and an old rate', async () => {
    const fixture = setup(JournalCalendar);
    (await nextRequest(http, '/api/journal/calendar')).flush(
      calendar({
        unconverted: 1,
        fx_missing: ['CHF'],
        base_currency: 'EUR',
        fx_stale_day: '2026-03-01',
      }),
    );
    await settle(fixture);
    expect(el.querySelector('app-left-out-note')?.textContent).toContain(
      '1 trade is left out: no exchange rate from CHF to EUR.',
    );
    expect(el.querySelector('app-stale-note')?.textContent).toContain(
      `As of ${formatDate('2026-03-01')}`,
    );
  });

  it('marks partial results with the count', async () => {
    const fixture = setup(JournalResults);
    (await nextRequest(http, '/api/journal/breakdown')).flush({
      portfolio_id: 'pf_1',
      base_currency: 'EUR',
      by: 'plan',
      groups: [group()],
      unconverted: 3,
      fx_missing: ['CHF'],
      fx_stale_day: '2026-03-01',
    });
    await settle(fixture);
    expect(el.querySelector('app-left-out-note')?.textContent).toContain(
      '3 trades are left out: no exchange rate from CHF to EUR.',
    );
    expect(el.querySelector('app-stale-note')).not.toBeNull();
  });

  for (const [name, component, url, body] of [
    ['mistakes', JournalMistakes, '/api/journal/mistakes', { flags: [], base_currency: 'USD' }],
    ['gone trades', JournalOrphans, '/api/journal/orphaned-reviews', page([])],
  ] as [string, Type<unknown>, string, object][]) {
    it(`says when the ${name} could not load, with a Retry of their own`, async () => {
      const fixture = setup(component);
      (await nextRequest(http, url)).flush(BUSY, UNAVAILABLE);
      await settle(fixture);
      retry();
      (await nextRequest(http, url)).flush(body);
      await settle(fixture);
      expect(el.querySelector('app-error-state')).toBeNull();
    });
  }

  it('retries only the choices that failed in More filters', async () => {
    const fixture = setup(JournalTrades);
    (await nextRequest(http, '/api/journal/trades')).flush(page([]));
    (await nextRequest(http, '/api/journal/orphaned-reviews')).flush(page([]));
    await settle(fixture);
    const more = el.querySelector('app-journal-filters details') as HTMLDetailsElement;
    more.open = true;
    more.dispatchEvent(new Event('toggle'));
    fixture.detectChanges();
    (await nextRequest(http, '/api/journal/labels')).flush(BUSY, UNAVAILABLE);
    (await nextRequest(http, '/api/journal/playbooks')).flush(page([]));
    await settle(fixture);
    retry();
    (await nextRequest(http, '/api/journal/labels')).flush({ tags: [], mistakes: [] });
    await settle(fixture);
    http.expectNone((r) => r.url.includes('/api/journal/playbooks'));
    expect(el.querySelector('app-error-state')).toBeNull();
  });

  it('never saves over a day note that did not load', async () => {
    const fixture = setup(JournalDayNote);
    (await nextRequest(http, '/api/journal/days')).flush(BUSY, UNAVAILABLE);
    await settle(fixture);
    expect(el.querySelector('#note-plan')).toBeNull();
    el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    await tick(5);
    http.expectNone({ method: 'PUT' });
    retry();
    (await nextRequest(http, '/api/journal/days')).flush([
      { day: isoDay(new Date()), plan: 'Buy the dip.', review: null, updated_at: null },
    ]);
    await settle(fixture);
    expect(el.querySelector<HTMLTextAreaElement>('#note-plan')!.value).toBe('Buy the dip.');
  });

  it('keeps the typed day note when a save fails', async () => {
    const fixture = setup(JournalDayNote);
    (await nextRequest(http, '/api/journal/days')).flush([]);
    await settle(fixture);
    type('#note-plan', 'Trade less.');
    fixture.detectChanges();
    el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    const day = isoDay(new Date());
    (await nextRequest(http, `/api/journal/days/${day}`, 'PUT')).flush(
      { title: 'x', status: 422, detail: 'A note is at most 4000 letters.' },
      { status: 422, statusText: 'Unprocessable' },
    );
    await settle(fixture);
    expect(el.querySelector('app-write-error [role=alert]')?.textContent).toBe(
      'A note is at most 4000 letters. Check the form and try again.',
    );
    expect(el.querySelector<HTMLTextAreaElement>('#note-plan')!.value).toBe('Trade less.');
    expect(TestBed.inject(ToastService).toasts()).toEqual([]);
  });

  it('keeps a typed playbook when adding it fails', async () => {
    const fixture = setup(JournalPlaybooks);
    (await nextRequest(http, '/api/journal/playbooks')).flush(page([]));
    await settle(fixture);
    type('form input', 'Breakout');
    fixture.detectChanges();
    el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    (await nextRequest(http, '/api/journal/playbooks', 'POST')).flush(
      { title: 'x', status: 409, detail: 'You already have a playbook called Breakout.' },
      { status: 409, statusText: 'Conflict' },
    );
    await settle(fixture);
    expect(el.querySelector('form [role=alert]')?.textContent).toBe(
      'You already have a playbook called Breakout. Reload the page to see where it stands, then try again.',
    );
    expect(el.querySelector<HTMLInputElement>('form input')!.value).toBe('Breakout');
    expect(TestBed.inject(ToastService).toasts()).toEqual([]);
  });
});
