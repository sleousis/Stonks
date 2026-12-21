import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { JournalNoteView, MeView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { moneyHidden } from '../../core/format/format';
import { SessionService } from '../../core/auth/session.service';
import { ToastService } from '../../core/notify/toast.service';
import { TRADER } from '../../../testing/auth-fixtures';
import { nextRequest, tick } from '../../../testing/http';
import { CLIENT_ID, entry } from './tca.fixtures';
import { TradeOrderPage } from './trade-order.page';

const VIEWER: MeView = { ...TRADER, user_id: 'usr_v', role: 'viewer', scopes: ['read'] };

function note(overrides: Partial<JournalNoteView> = {}): JournalNoteView {
  return {
    id: 3,
    author: 'user:usr_1',
    note: 'Spread looked wide.',
    order_client_id: CLIENT_ID,
    created_at: '2026-09-26T08:00:00Z',
    updated_at: '2026-09-26T08:00:00Z',
    ...overrides,
  };
}

describe('TradeOrderPage', () => {
  let fixture: ComponentFixture<TradeOrderPage>;
  let controller: HttpTestingController;
  let el: HTMLElement;

  function setup(me: MeView) {
    const canWrite = me.role !== 'viewer';
    TestBed.configureTestingModule({
      imports: [TradeOrderPage],
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        {
          provide: SessionService,
          useValue: {
            me: signal(me),
            can: () => canWrite,
            whyNot: () => (canWrite ? null : 'Traders only.'),
            csrfToken: () => null,
            status: signal('signed-in'),
          },
        },
      ],
    });
    controller = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(TradeOrderPage);
    fixture.componentRef.setInput('clientId', CLIENT_ID);
    el = fixture.nativeElement;
    fixture.detectChanges();
  }

  afterEach(() => controller.verify());

  async function settle(): Promise<void> {
    for (let i = 0; i < 4; i++) {
      await tick(5);
      fixture.detectChanges();
    }
  }

  async function load(notes: JournalNoteView[] = []) {
    const req = await nextRequest(controller, `/api/tca/orders/${encodeURIComponent(CLIENT_ID)}`);
    req.flush(entry({ notes }));
    await settle();
  }

  it('renders the order as a ticket with the shortfall broken down', async () => {
    setup(TRADER);
    await load();
    const ticket = el.querySelector('.ticket')!;
    expect(el.querySelector('h1')?.textContent).toContain('Buy 10 AAPL.US');
    expect(ticket.querySelector('app-side-tag')?.textContent).toContain('Buy');
    expect(ticket.textContent).toContain('$200.00');
    expect(ticket.textContent).toContain('$200.30');
    expect(ticket.textContent).toContain('Market move before the order arrived');
    expect(ticket.textContent).toContain('+5 bps');
    expect(ticket.textContent).toContain('+10 bps');
    expect(ticket.textContent).toContain('+17 bps');
    expect(ticket.textContent).toContain('$3.40');
    expect(ticket.textContent).toContain('Strategy signal');
    // The raw id is only secondary text, never the heading.
    expect(el.querySelector('h1')?.textContent).not.toContain(CLIENT_ID);
    const details = el.querySelector<HTMLDetailsElement>('details.ticket-id')!;
    expect(details.open).toBe(false);
    expect(details.querySelector('summary')?.textContent).toContain('Technical details');
    expect(details.textContent).toContain(CLIENT_ID);
  });

  it('says why an order with no decision price has no shortfall', async () => {
    setup(TRADER);
    const req = await nextRequest(controller, `/api/tca/orders/${encodeURIComponent(CLIENT_ID)}`);
    req.flush(
      entry({ shortfall: null, decision_price: null, shortfall_missing: 'no_decision_price' }),
    );
    await settle();
    expect(el.textContent).toContain('No decision price');
    expect(el.textContent).toContain('cost summaries leave it out');
    expect(el.textContent).not.toContain('No cost yet');
  });

  it('shows a note holding markup as text, never as HTML', async () => {
    // REQ-BOOKS-SEC-1: a script payload in a note never runs.
    setup(VIEWER);
    const payload = '<img src=x onerror="window.__xss=1"><script>window.__xss=1</script>';
    await load([note({ note: payload })]);
    const list = el.querySelector('.note-list')!;
    expect(list.textContent).toContain(payload);
    expect(list.querySelector('img, script')).toBeNull();
    expect((window as unknown as { __xss?: number }).__xss).toBeUndefined();
  });

  it('adds a note with the typed text', async () => {
    setup(TRADER);
    await load();
    const success = vi.spyOn(TestBed.inject(ToastService), 'success');
    const area = el.querySelector<HTMLTextAreaElement>('#new-note')!;
    area.value = '  Filled late.  ';
    area.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    el.querySelector<HTMLButtonElement>('.add-note button[type=submit]')!.click();

    const req = await nextRequest(
      controller,
      `/api/tca/orders/${encodeURIComponent(CLIENT_ID)}/notes`,
      'POST',
    );
    expect(req.request.body).toEqual({ note: 'Filled late.' });
    req.flush(note({ id: 9, note: 'Filled late.' }), { status: 201, statusText: 'Created' });
    await settle();
    expect(el.querySelector('.note-list')?.textContent).toContain('Filled late.');
    expect(success).toHaveBeenCalledWith('Added the note.');
  });

  it('edits my own note with a PUT, and offers no edit on other notes', async () => {
    setup(TRADER);
    await load([note(), note({ id: 4, author: 'user:usr_other', note: 'Not mine.' })]);
    const edits = Array.from(el.querySelectorAll<HTMLButtonElement>('.note button')).filter(
      (b) => b.textContent?.trim() === 'Edit note',
    );
    expect(edits.length).toBe(1);
    edits[0].click();
    fixture.detectChanges();

    const area = el.querySelector<HTMLTextAreaElement>('#edit-3')!;
    area.value = 'Spread was wide, about 8 bps.';
    area.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    Array.from(el.querySelectorAll<HTMLButtonElement>('.note button'))
      .find((b) => b.textContent?.trim() === 'Save note')!
      .click();

    const req = await nextRequest(controller, '/api/tca/notes/3', 'PUT');
    expect(req.request.body).toEqual({ note: 'Spread was wide, about 8 bps.' });
    req.flush(note({ note: 'Spread was wide, about 8 bps.', updated_at: '2026-09-26T09:00:00Z' }));
    await settle();
    expect(el.querySelector('.note-list')?.textContent).toContain('about 8 bps');
    expect(el.querySelector('.note-list')?.textContent).toContain('(edited)');
  });

  it('shows the earlier versions of an edited note when opened', async () => {
    // REQ-BOOKS-TCA-12: the original stays readable.
    setup(VIEWER);
    await load([note({ versions: 2, note: 'Second look.' }), note({ id: 4 })]);
    const histories = el.querySelectorAll<HTMLDetailsElement>('app-note-history details');
    expect(histories.length).toBe(1);
    histories[0].open = true;
    histories[0].dispatchEvent(new Event('toggle'));
    fixture.detectChanges();
    const version = (n: number, text: string) => ({
      version: n,
      note: text,
      saved_by: 'user:usr_1',
      saved_at: '2026-09-26T09:00:00Z',
    });
    (await nextRequest(controller, '/api/tca/notes/3/history')).flush({
      items: [version(2, 'Second look.'), version(1, '<b>First look.</b>')],
      total: 2,
      limit: 500,
      offset: 0,
    });
    await settle();
    expect(histories[0].textContent).toContain('Version 1');
    expect(histories[0].textContent).toContain('<b>First look.</b>');
    expect(histories[0].querySelector('b')).toBeNull();
  });

  it('masks an amount in an earlier version of a note while money is hidden', async () => {
    // REQ-BOOKS-TCA-12 with REQ-BOOKS-X-10.
    moneyHidden.set(true);
    try {
      setup(VIEWER);
      await load([note({ versions: 2, note: 'Second look.' })]);
      const history = el.querySelector<HTMLDetailsElement>('app-note-history details')!;
      history.open = true;
      history.dispatchEvent(new Event('toggle'));
      fixture.detectChanges();
      (await nextRequest(controller, '/api/tca/notes/3/history')).flush({
        items: [
          {
            version: 1,
            note: 'Paid $1,250.00 too much.',
            saved_by: 'user:usr_1',
            saved_at: '2026-09-26T09:00:00Z',
          },
        ],
        total: 1,
        limit: 500,
        offset: 0,
      });
      await settle();
      expect(history.textContent).not.toContain('1,250');
      expect(history.textContent).toContain('too much');
    } finally {
      moneyHidden.set(false);
    }
  });

  it('masks an amount written in a note while money is hidden (REQ-BOOKS-X-10)', async () => {
    moneyHidden.set(true);
    try {
      setup(VIEWER);
      await load([{ ...note(), note: 'Paid $1,250.00 too much.' }]);
      expect(el.textContent).not.toContain('1,250');
      expect(el.textContent).toContain('too much');
    } finally {
      moneyHidden.set(false);
    }
  });

  it('shows a viewer the notes but no Add note', async () => {
    setup(VIEWER);
    await load([note()]);
    expect(el.textContent).toContain('Spread looked wide.');
    expect(el.querySelector('#new-note')).toBeNull();
    expect(el.textContent).not.toContain('Add note');
    expect(el.textContent).not.toContain('Edit note');
    expect(el.textContent).toContain('Traders only.');
  });

  it('says the order is not there, with a way back and no retry, when the API knows no such order', async () => {
    setup(TRADER);
    const req = await nextRequest(controller, `/api/tca/orders/${encodeURIComponent(CLIENT_ID)}`);
    req.flush(
      { title: 'Not Found', status: 404, detail: `order '${CLIENT_ID}' not found` },
      { status: 404, statusText: 'Not Found' },
    );
    await settle();
    expect(el.textContent).toContain('No access');
    expect(el.textContent).toContain('We could not find this order');
    expect(el.querySelector('app-error-state')).toBeNull();
    expect(el.querySelector('app-empty-state a')?.getAttribute('href')).toBe('/orders');
    // The order lives under Orders: the way back leads there (F17).
    const back = el.querySelector('app-page-header a.back');
    expect(back?.getAttribute('href')).toBe('/orders');
    expect(back?.textContent).toContain('Orders');
  });

  it('keeps the typed note and says why it was not added (REQ-BOOKS-ST-5)', async () => {
    setup(TRADER);
    await load();
    const area = el.querySelector<HTMLTextAreaElement>('#new-note')!;
    area.value = 'Filled late.';
    area.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    el.querySelector<HTMLButtonElement>('.add-note button[type=submit]')!.click();
    const url = `/api/tca/orders/${encodeURIComponent(CLIENT_ID)}/notes`;
    (await nextRequest(controller, url, 'POST')).flush(
      { title: 'x', status: 422, detail: 'A note is at most 4000 letters.' },
      { status: 422, statusText: 'Unprocessable' },
    );
    await settle();
    expect(el.querySelector('.add-note [role=alert]')?.textContent).toBe(
      'A note is at most 4000 letters. Check the form and try again.',
    );
    expect(el.querySelector<HTMLTextAreaElement>('#new-note')!.value).toBe('Filled late.');
    expect(TestBed.inject(ToastService).toasts()).toEqual([]);
  });
});
