import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { MONEY_MASK, moneyHidden } from '../../core/format/format';
import { nextRequest, page, tick } from '../../../testing/http';
import { JournalCalendar } from './journal-calendar';
import { LabelPicks } from './label-picks';
import { calendar, leg } from './journal.fixtures';

async function settle(fixture: ComponentFixture<unknown>): Promise<void> {
  for (let i = 0; i < 4; i++) {
    await tick(5);
    fixture.detectChanges();
  }
}

/** The calendar of March 2026, as a person who may or may not write. */
async function openCalendar(canWrite = true, view = calendar()) {
  TestBed.configureTestingModule({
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
        },
      },
    ],
  });
  const http = TestBed.inject(HttpTestingController);
  const fixture = TestBed.createComponent(JournalCalendar);
  fixture.componentInstance.month.set('2026-03');
  fixture.detectChanges();
  (await nextRequest(http, '/api/journal/calendar')).flush(view);
  await settle(fixture);
  const notes = (items: unknown[] = []) =>
    http
      .match((r) => r.url.split('?')[0].endsWith('/api/journal/days'))
      .forEach((r) => r.flush(items));
  notes();
  await settle(fixture);
  return { http, fixture, notes, el: fixture.nativeElement as HTMLElement };
}

function dayButton(el: HTMLElement, day: string): HTMLButtonElement {
  return [...el.querySelectorAll<HTMLButtonElement>('table.cal button')].find(
    (b) => b.textContent?.trim() === day,
  )!;
}

describe('JournalCalendar days (REQ-BOOKS-PERF-1)', () => {
  afterEach(() => moneyHidden.set(false));

  it('opens the trades of a tapped day in a sheet', async () => {
    const { http, fixture, notes, el } = await openCalendar();
    expect(el.querySelector('app-journal-day-sheet .sheet-form')).toBeNull();
    dayButton(el, '5').click();
    fixture.detectChanges();
    const asked = new URL(
      (
        await nextRequest(http, '/api/journal/trades').then((r) => {
          r.flush(page([leg(), leg({ leg_id: '8.1', trade_id: 8, ticker: 'MSFT.US', pnl: -20 })]));
          return r;
        })
      ).request.urlWithParams,
      'http://x',
    ).searchParams;
    expect(asked.get('status')).toBe('closed');
    expect(asked.get('since')).toBe('2026-03-05');
    expect(asked.get('until')).toBe('2026-03-05');
    notes();
    await settle(fixture);
    const sheet = el.querySelector('app-journal-day-sheet')!;
    const links = [...sheet.querySelectorAll('a')].map((a) => a.getAttribute('href'));
    expect(links).toContain('/journal/trades/7');
    expect(links).toContain('/journal/trades/8');
    expect(sheet.textContent).toContain('+$100.00');
    expect(sheet.textContent).toContain('+2.0R');
  });

  it('says so when no trade closed on the day', async () => {
    const { http, fixture, notes, el } = await openCalendar();
    dayButton(el, '9').click();
    fixture.detectChanges();
    (await nextRequest(http, '/api/journal/trades')).flush(page([]));
    notes();
    await settle(fixture);
    expect(el.querySelector('app-journal-day-sheet')!.textContent).toContain(
      'No trade closed on this day',
    );
  });

  it('names each day with the number it shows', async () => {
    const { el } = await openCalendar();
    expect(dayButton(el, '5').getAttribute('aria-label')).toMatch(/^5, Trades of /);
  });

  it('lists the week totals for phones, where the week column is hidden', async () => {
    const { el } = await openCalendar();
    const weeks = el.querySelector('.by-week')!;
    expect(weeks.textContent).toContain('By week');
    expect(weeks.querySelectorAll('li')).toHaveLength(1);
    expect(weeks.textContent).toContain('+$100.00');
  });

  it('masks the short figures too while money is hidden (REQ-BOOKS-X-10)', async () => {
    moneyHidden.set(true);
    const { el } = await openCalendar();
    expect(el.querySelector('td.traded .amt-short')?.textContent?.trim()).toBe(MONEY_MASK);
    expect(el.querySelector('table.cal')!.textContent).not.toContain('100');
  });
});

describe('JournalCalendar for a viewer (REQ-BOOKS-ROLE-2)', () => {
  it('shows the day note as text, with no form', async () => {
    const view = await openCalendar(false);
    dayButton(view.el, '5').click();
    view.fixture.detectChanges();
    (await nextRequest(view.http, '/api/journal/trades')).flush(page([leg()]));
    await settle(view.fixture);
    view.notes([
      {
        day: '2026-03-05',
        plan: 'wait for the open',
        review: 'took it late',
        updated_at: '2026-03-05T20:00:00Z',
      },
    ]);
    await settle(view.fixture);
    expect(view.el.querySelector('textarea, form.day-note')).toBeNull();
    expect(view.el.textContent).toContain('wait for the open');
    expect(view.el.textContent).toContain('took it late');
  });
});

describe('LabelPicks (REQ-BOOKS-PERF-2)', () => {
  function render(value: string, options: string[]) {
    const fixture = TestBed.createComponent(LabelPicks);
    fixture.componentRef.setInput('value', value);
    fixture.componentRef.setInput('options', options);
    fixture.componentRef.setInput('label', 'Tags used before');
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    const pill = (name: string) =>
      [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === name)!;
    return { fixture, pill };
  }

  it('adds and takes off a label with one tap', () => {
    const { fixture, pill } = render('earnings', ['breakout', 'earnings']);
    expect(pill('earnings').getAttribute('aria-pressed')).toBe('true');
    pill('breakout').click();
    fixture.detectChanges();
    expect(fixture.componentInstance.value()).toBe('earnings, breakout');
    expect(pill('breakout').getAttribute('aria-pressed')).toBe('true');
    pill('earnings').click();
    expect(fixture.componentInstance.value()).toBe('breakout');
  });

  it('keeps a half typed label when a pill is tapped', () => {
    const { fixture, pill } = render('earnings, Gap  Up', ['breakout']);
    pill('breakout').click();
    expect(fixture.componentInstance.value()).toBe('earnings, gap up, breakout');
  });
});
