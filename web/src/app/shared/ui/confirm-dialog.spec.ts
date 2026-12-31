import { TestBed } from '@angular/core/testing';

import { ConfirmService } from '../../core/confirm/confirm.service';
import { ConfirmDialog } from './confirm-dialog';

describe('ConfirmDialog', () => {
  async function setup() {
    const fixture = TestBed.createComponent(ConfirmDialog);
    const confirm = TestBed.inject(ConfirmService);
    await fixture.whenStable();
    const el: HTMLElement = fixture.nativeElement;
    const button = (label: string) =>
      [...el.querySelectorAll<HTMLButtonElement>('button')].find(
        (b) => b.textContent?.trim() === label,
      )!;
    return { fixture, confirm, el, button };
  }

  it('resolves true on confirm and false on cancel', async () => {
    const { fixture, confirm, button } = await setup();

    const yes = confirm.confirm({ title: 'Retire x?', message: 'm', confirmLabel: 'Retire' });
    await fixture.whenStable();
    button('Retire').click();
    await expect(yes).resolves.toBe(true);

    const no = confirm.confirm({ title: 'Retire x?', message: 'm', confirmLabel: 'Retire' });
    await fixture.whenStable();
    button('Cancel').click();
    await expect(no).resolves.toBe(false);
  });

  it('lists what else to know, and reads it out with the message', async () => {
    const { fixture, confirm, el, button } = await setup();
    const answer = confirm.confirm({
      title: 'Put x on trial?',
      message: 'm',
      points: ['Everyone sees it.', 'Approval needs a lab run.'],
      confirmLabel: 'Go',
    });
    await fixture.whenStable();
    const points = [...el.querySelectorAll('#confirm-points li')].map((li) => li.textContent);
    expect(points).toEqual(['Everyone sees it.', 'Approval needs a lab run.']);
    expect(el.querySelector('dialog')!.getAttribute('aria-describedby')).toBe(
      'confirm-message confirm-points',
    );
    button('Cancel').click();
    await answer;
  });

  it('requires the exact typed confirmation', async () => {
    const { fixture, confirm, el, button } = await setup();
    const answer = confirm.confirm({
      title: 'Promote momentum-v3?',
      message: 'It becomes active on the next tick.',
      confirmLabel: 'Promote',
      typedConfirmation: 'momentum-v3',
    });
    await fixture.whenStable();

    const input = el.querySelector<HTMLInputElement>('#confirm-typed')!;
    expect(el.querySelector('label[for="confirm-typed"]')?.textContent).toContain('momentum-v3');
    expect(button('Promote').disabled).toBe(true);

    input.value = 'momentum';
    input.dispatchEvent(new Event('input'));
    await fixture.whenStable();
    expect(button('Promote').disabled).toBe(true);

    input.value = 'momentum-v3';
    input.dispatchEvent(new Event('input'));
    await fixture.whenStable();
    expect(button('Promote').disabled).toBe(false);
    button('Promote').click();
    await expect(answer).resolves.toBe(true);
  });

  it('shows a money action as an order ticket', async () => {
    const { fixture, confirm, el, button } = await setup();
    const answer = confirm.confirm({
      title: 'Place this order?',
      message: 'It goes to the broker now.',
      confirmLabel: 'Place order',
      ticket: {
        side: 'buy',
        live: true,
        lines: [
          { label: 'Ticker', value: 'AAPL.US' },
          { label: 'Quantity', value: '10' },
        ],
      },
    });
    await fixture.whenStable();

    const ticket = el.querySelector('[aria-label="Order ticket"]')!;
    expect(ticket.querySelector('app-side-tag')?.textContent).toContain('Buy');
    expect(ticket.querySelector('app-mode-stamp')?.textContent).toContain('LIVE');
    const values = [...ticket.querySelectorAll('dd')].map((d) => d.textContent?.trim());
    expect(values).toEqual(['AAPL.US', '10']);
    expect(ticket.querySelector('dd')?.classList).toContain('num');
    expect(button('Place order').classList).toContain('btn-live');
    expect(button('Place order').classList).not.toContain('btn-danger');

    button('Place order').click();
    await expect(answer).resolves.toBe(true);
  });

  it('gives a live run of orders the brass confirm too', async () => {
    const { fixture, confirm, button } = await setup();
    void confirm.confirm({
      title: 'Approve 2 orders in Real?',
      message: 'm',
      confirmLabel: 'Approve 2',
      ticket: { kind: 'Approve a trading run', orders: true, live: true, lines: [] },
    });
    await fixture.whenStable();
    expect(button('Approve 2').classList).toContain('btn-live');
  });

  it('wraps a free text line instead of keeping it on one line', async () => {
    const { fixture, confirm, el } = await setup();
    const reason = 'The paper soak ran clean for a month and the costs matched the test book.';
    void confirm.confirm({
      title: 't',
      message: 'm',
      confirmLabel: 'Go',
      ticket: {
        live: false,
        lines: [
          { label: 'Next', value: 'Broker paper' },
          { label: 'Reason', value: reason, text: true },
        ],
      },
    });
    await fixture.whenStable();
    const [next, why] = [...el.querySelectorAll('.ticket dd')];
    expect(next.classList).toContain('num');
    expect(why.classList).not.toContain('num');
    expect(why.classList).toContain('ticket-text');
    expect(why.textContent?.trim()).toBe(reason);
  });

  it('shows a paper ticket without a side', async () => {
    const { fixture, confirm, el } = await setup();
    void confirm.confirm({
      title: 't',
      message: 'm',
      confirmLabel: 'Go',
      ticket: { live: false, lines: [{ label: 'Portfolio', value: 'pf_default' }] },
    });
    await fixture.whenStable();
    expect(el.querySelector('app-mode-stamp')?.textContent).toContain('PAPER');
    expect(el.querySelector('app-side-tag')).toBeNull();
  });

  it('has no ticket for plain confirmations', async () => {
    const { fixture, confirm, el } = await setup();
    void confirm.confirm({ title: 't', message: 'm', confirmLabel: 'Go' });
    await fixture.whenStable();
    expect(el.querySelector('[aria-label="Order ticket"]')).toBeNull();
  });

  it('cancels a pending request when a new one arrives', async () => {
    const { confirm } = await setup();
    const first = confirm.confirm({ title: 'a', message: 'a', confirmLabel: 'A' });
    void confirm.confirm({ title: 'b', message: 'b', confirmLabel: 'B' });
    await expect(first).resolves.toBe(false);
  });

  it('treats Escape as cancel', async () => {
    const { fixture, confirm, el } = await setup();
    const answer = confirm.confirm({ title: 'a', message: 'a', confirmLabel: 'A' });
    await fixture.whenStable();
    el.querySelector('dialog')!.dispatchEvent(new Event('cancel', { cancelable: true }));
    await expect(answer).resolves.toBe(false);
  });

  it('asks for a reason and gives it back with the answer', async () => {
    const { fixture, confirm, el, button } = await setup();
    const answer = confirm.confirmWithReason({
      title: 'Resume x?',
      message: 'm',
      confirmLabel: 'Resume',
      reason: { label: 'Reason' },
    });
    await fixture.whenStable();
    const box = el.querySelector<HTMLTextAreaElement>('#confirm-reason')!;
    expect(box).not.toBeNull();
    expect(button('Resume').disabled).toBe(true);
    box.value = '  Checked the fills ';
    box.dispatchEvent(new Event('input'));
    await fixture.whenStable();
    expect(button('Resume').disabled).toBe(false);
    button('Resume').click();
    await expect(answer).resolves.toBe('Checked the fills');
  });

  it('waits for a reason the server takes, and says how long it must be', async () => {
    const { fixture, confirm, el, button } = await setup();
    const answer = confirm.confirmWithReason({
      title: 'Decline?',
      message: 'm',
      confirmLabel: 'Decline',
      reason: { hint: 'They read it.' },
    });
    await fixture.whenStable();
    const box = el.querySelector<HTMLTextAreaElement>('#confirm-reason')!;
    const hint = () => el.querySelector('#confirm-reason-hint')!.textContent!.trim();
    expect(hint()).toBe('They read it.');
    expect(box.maxLength).toBe(500);
    box.value = 'ok';
    box.dispatchEvent(new Event('input'));
    await fixture.whenStable();
    expect(button('Decline').disabled).toBe(true);
    expect(hint()).toBe('Say why in a few words (at least 3 characters).');
    box.value = 'too new';
    box.dispatchEvent(new Event('input'));
    await fixture.whenStable();
    expect(button('Decline').disabled).toBe(false);
    expect(hint()).toBe('They read it.');
    button('Decline').click();
    await expect(answer).resolves.toBe('too new');
  });

  it('stops typing where a route with a shorter limit does', async () => {
    const { fixture, confirm, el, button } = await setup();
    const answer = confirm.confirmWithReason({
      title: 't',
      message: 'm',
      confirmLabel: 'Go',
      reason: { max: 300 },
    });
    await fixture.whenStable();
    expect(el.querySelector<HTMLTextAreaElement>('#confirm-reason')!.maxLength).toBe(300);
    button('Cancel').click();
    await answer;
  });

  it('gives null back when a reason ticket is cancelled', async () => {
    const { fixture, confirm, button } = await setup();
    const answer = confirm.confirmWithReason({ title: 't', message: 'm', confirmLabel: 'Go' });
    await fixture.whenStable();
    button('Cancel').click();
    await expect(answer).resolves.toBeNull();
  });
});
