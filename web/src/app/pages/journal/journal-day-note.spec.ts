import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { formatDate } from '../../core/format/format';
import { ToastService } from '../../core/notify/toast.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { nextRequest, page, tick } from '../../../testing/http';
import { book } from '../../../testing/portfolio-fixtures';
import { JournalCalendar } from './journal-calendar';
import { calendar } from './journal.fixtures';

/** Text typed in a day note is kept for its own day and portfolio until it is saved. */
describe('JournalDayNote in the calendar', () => {
  let http: HttpTestingController;
  let fixture: ComponentFixture<JournalCalendar>;
  let el: HTMLElement;
  /** Stored notes by portfolio (empty: the default one) and day. */
  let stored: Record<string, { plan: string | null; review: string | null }>;

  beforeEach(async () => {
    localStorage.removeItem('stonks.portfolio');
    stored = {};
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        {
          provide: SessionService,
          useValue: {
            me: signal(null),
            can: () => true,
            whyNot: () => null,
            csrfToken: () => null,
          },
        },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    const loading = TestBed.inject(PortfolioContextService).load();
    (await nextRequest(http, '/api/portfolios')).flush(
      page([
        book({ id: 'pf_main', name: 'Main', is_default: true }),
        book({ id: 'pf_two', name: 'Second' }),
      ]),
    );
    await loading;
    await open();
  });

  async function open(): Promise<void> {
    fixture = TestBed.createComponent(JournalCalendar);
    fixture.componentInstance.month.set('2026-03');
    el = fixture.nativeElement;
    fixture.detectChanges();
    await settle();
  }

  /** Answer every waiting read of the page, the way the server would. */
  async function settle(): Promise<void> {
    for (let i = 0; i < 5; i++) {
      await tick(5);
      http
        .match((r) => r.method === 'GET' && r.url.includes('/api/journal/calendar'))
        .forEach((r) => r.flush(calendar()));
      http
        .match((r) => r.method === 'GET' && r.url.includes('/api/journal/trades'))
        .forEach((r) => r.flush(page([])));
      http
        .match((r) => r.method === 'GET' && r.url.includes('/api/journal/days'))
        .forEach((r) => {
          const q = new URL(r.request.urlWithParams, 'http://x').searchParams;
          const day = q.get('since')!;
          const id = q.get('portfolio_id') ?? '';
          const note = stored[`${id === 'pf_main' ? '' : id} ${day}`];
          r.flush(note ? [{ day, updated_at: null, ...note }] : []);
        });
      fixture.detectChanges();
    }
  }

  async function pickDay(day: string): Promise<void> {
    [...el.querySelectorAll<HTMLButtonElement>('table.cal button')]
      .find((b) => b.textContent?.trim() === day)!
      .click();
    fixture.detectChanges();
    await settle();
  }

  async function type(selector: string, value: string): Promise<void> {
    const field = el.querySelector<HTMLTextAreaElement>(selector)!;
    field.value = value;
    field.dispatchEvent(new Event('input'));
    fixture.detectChanges();
  }

  const text = (selector: string) => el.querySelector<HTMLTextAreaElement>(selector)!.value;
  /**
   * The text holds back a reload: the browser asks first and a new version
   * waits (`UnsavedWorkService`). Not `inUse()`, which is also true for the
   * sheet with the trades of the picked day.
   */
  const held = () => !window.dispatchEvent(new Event('beforeunload', { cancelable: true }));

  function submit(): void {
    el.querySelector<HTMLFormElement>('form.day-note')!.dispatchEvent(new Event('submit'));
    fixture.detectChanges();
  }

  it('keeps what you typed while you look at another day with a note', async () => {
    stored[' 2026-03-04'] = { plan: 'Wait for the open.', review: null };
    await pickDay('5');
    await type('#note-review', 'Sold too early.');
    await pickDay('4');
    expect(text('#note-plan')).toBe('Wait for the open.');
    expect(text('#note-review')).toBe('');
    // The day with unsaved text is named, and one press goes back to it.
    const back = [...el.querySelectorAll<HTMLButtonElement>('form.day-note button')].find((b) =>
      b.textContent?.includes(formatDate('2026-03-05')),
    )!;
    back.click();
    fixture.detectChanges();
    await settle();
    expect(text('#note-review')).toBe('Sold too early.');
    // The pressed button is gone: the keyboard goes on from the note's title.
    expect(document.activeElement?.textContent).toBe('Day note');
  });

  it('never saves the text of one day on another day', async () => {
    // Neither day has a note yet.
    await pickDay('5');
    await type('#note-plan', 'Trade less.');
    await pickDay('4');
    expect(text('#note-plan')).toBe('');
    await pickDay('5');
    expect(text('#note-plan')).toBe('Trade less.');
    submit();
    const put = await nextRequest(http, '/api/journal/days/2026-03-05', 'PUT');
    expect(put.request.body).toEqual({ plan: 'Trade less.', review: null });
    put.flush({ day: '2026-03-05', plan: 'Trade less.', review: null, updated_at: null });
    stored[' 2026-03-05'] = { plan: 'Trade less.', review: null };
    await settle();
    expect(text('#note-plan')).toBe('Trade less.');
    // Saved: nothing is left to warn about.
    expect(held()).toBe(false);
    expect(el.querySelector('form.day-note')!.textContent).not.toContain('Unsaved changes');
  });

  it('keeps the text apart for each portfolio, the default one picked or not', async () => {
    const ctx = TestBed.inject(PortfolioContextService);
    await pickDay('5');
    await type('#note-plan', 'Main plan.');
    ctx.select('pf_two');
    fixture.detectChanges();
    await settle();
    expect(text('#note-plan')).toBe('');
    ctx.select('pf_main');
    fixture.detectChanges();
    await settle();
    expect(text('#note-plan')).toBe('Main plan.');
  });

  it('keeps the text when you open a trade and come back', async () => {
    await pickDay('5');
    await type('#note-review', 'Sold too early.');
    fixture.destroy();
    await open();
    await pickDay('5');
    expect(text('#note-review')).toBe('Sold too early.');
    expect(el.querySelector('form.day-note')!.textContent).toContain('Unsaved changes');
  });

  it('holds a new version back while text waits to be saved', async () => {
    expect(held()).toBe(false);
    await pickDay('5');
    await type('#note-plan', 'x');
    expect(held()).toBe(true);
    // Another portfolio, or another page: the text still waits.
    TestBed.inject(PortfolioContextService).select('pf_two');
    fixture.detectChanges();
    await settle();
    expect(held()).toBe(true);
    TestBed.inject(PortfolioContextService).select(null);
    fixture.destroy();
    expect(held()).toBe(true);
    await open();
    await pickDay('5');
    // Back to what is stored: nothing to lose.
    await type('#note-plan', '');
    expect(held()).toBe(false);
  });

  it('says which day a failed save was for when you have moved on', async () => {
    await pickDay('5');
    await type('#note-plan', 'Trade less.');
    submit();
    const put = await nextRequest(http, '/api/journal/days/2026-03-05', 'PUT');
    await pickDay('4');
    put.flush(
      { title: 'x', status: 503, detail: 'The database is busy.' },
      { status: 503, statusText: 'Unavailable' },
    );
    await settle();
    expect(el.querySelector('app-write-error [role=alert]')).toBeNull();
    const [toast] = TestBed.inject(ToastService).toasts();
    expect(toast.title).toBe(`Could not save the note for ${formatDate('2026-03-05')}`);
    await pickDay('5');
    expect(text('#note-plan')).toBe('Trade less.');
  });

  it('keeps what you typed while the save was on its way', async () => {
    await pickDay('5');
    await type('#note-plan', 'First.');
    submit();
    const put = await nextRequest(http, '/api/journal/days/2026-03-05', 'PUT');
    await type('#note-plan', 'First. And more.');
    put.flush({ day: '2026-03-05', plan: 'First.', review: null, updated_at: null });
    await settle();
    expect(text('#note-plan')).toBe('First. And more.');
    expect(held()).toBe(true);
    // Back to what was just saved: nothing is left to save.
    await type('#note-plan', 'First.');
    expect(held()).toBe(false);
  });

  it('keeps text you took back while the save was on its way', async () => {
    await pickDay('5');
    await type('#note-plan', 'First.');
    submit();
    const put = await nextRequest(http, '/api/journal/days/2026-03-05', 'PUT');
    // Back to the note as it was before the save.
    await type('#note-plan', '');
    put.flush({ day: '2026-03-05', plan: 'First.', review: null, updated_at: null });
    await settle();
    expect(text('#note-plan')).toBe('');
    expect(held()).toBe(true);
  });

  it('opens a day again from the calendar after the date field moved away', async () => {
    await pickDay('5');
    const field = el.querySelector<HTMLInputElement>('#note-day')!;
    field.value = '2026-03-04';
    field.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    await settle();
    await pickDay('5');
    expect(el.querySelector<HTMLInputElement>('#note-day')!.value).toBe('2026-03-05');
  });
});
