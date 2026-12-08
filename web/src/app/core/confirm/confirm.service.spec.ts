import { TestBed } from '@angular/core/testing';

import { activeLanguage } from '../i18n/language';
import { ConfirmService, type ConfirmTicket } from './confirm.service';

describe('ConfirmService', () => {
  let confirm: ConfirmService;

  beforeEach(() => {
    confirm = TestBed.inject(ConfirmService);
  });

  it('passes the ticket and typed confirmation through to the dialog', async () => {
    const ticket: ConfirmTicket = {
      kind: 'Kill switch',
      live: true,
      lines: [{ label: 'Scope', value: 'Every portfolio' }],
    };
    const answer = confirm.confirm({
      title: 'Stop?',
      message: 'x',
      confirmLabel: 'Stop trading',
      ticket,
      typedConfirmation: 'STOP',
    });
    const req = confirm.request()!;
    expect(req.ticket).toEqual(ticket);
    expect(req.typedConfirmation).toBe('STOP');
    req.resolve(true);
    await expect(answer).resolves.toBe(true);
    expect(confirm.request()).toBeNull();
  });

  it('shows its words in the console language, never the typed words', () => {
    activeLanguage.set('el');
    try {
      void confirm.confirm({
        title: 'Orders',
        message: 'Details',
        confirmLabel: 'Approve',
        ticket: { kind: 'Orders', live: false, lines: [{ label: 'Details', value: 'Orders' }] },
        typedConfirmation: 'Approve',
      });
      const req = confirm.request()!;
      expect(req.title).toBe('Εντολές');
      expect(req.message).toBe('Λεπτομέρειες');
      expect(req.confirmLabel).toBe('Έγκριση');
      expect(req.ticket?.kind).toBe('Εντολές');
      // Labels are ours; values are data and stay as given.
      expect(req.ticket?.lines[0]).toEqual({ label: 'Λεπτομέρειες', value: 'Orders' });
      expect(req.typedConfirmation).toBe('Approve');
      req.resolve(false);
    } finally {
      activeLanguage.set('en');
    }
  });

  it('a second request cancels the first instead of stacking', async () => {
    const first = confirm.confirm({ title: 'A', message: 'a', confirmLabel: 'Do A' });
    const second = confirm.confirm({ title: 'B', message: 'b', confirmLabel: 'Do B' });
    await expect(first).resolves.toBe(false);
    expect(confirm.request()!.title).toBe('B');
    confirm.request()!.resolve(false);
    await expect(second).resolves.toBe(false);
  });
});
