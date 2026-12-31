import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { SuggestedOrder } from '../../../../api/assistant-events';
import { activeFormat, browserFormat } from '../../../../core/format/format';
import { COPY } from '../copy';
import { order } from '../testing';
import { SuggestedOrderCard, approvalsLink, orderName } from './suggested-order-card';

function mount(o: SuggestedOrder, now = 0) {
  TestBed.configureTestingModule({ providers: [provideRouter([])] });
  const f = TestBed.createComponent(SuggestedOrderCard);
  f.componentRef.setInput('order', o);
  f.componentRef.setInput('now', now);
  f.detectChanges();
  return { f, el: f.nativeElement as HTMLElement };
}

describe('SuggestedOrderCard', () => {
  beforeEach(() =>
    activeFormat.set({ locale: 'en-GB', timeZone: 'Europe/Berlin', dateStyle: 'iso' }),
  );
  afterEach(() => activeFormat.set(browserFormat()));

  it('CHAT-GENUI-1: the only primary action is Review in Approvals, linked to the draft; there is no Approve', () => {
    const { el } = mount(order());
    const link = el.querySelector('a.btn') as HTMLAnchorElement;
    expect(link.textContent?.trim()).toBe(COPY['C-ORD-2-review']);
    expect(link.getAttribute('href')).toBe('/approvals?draft=drf_1');
    expect(approvalsLink(order()).query).toEqual({ draft: 'drf_1' });
    const words = Array.from(el.querySelectorAll('button, a')).map((b) =>
      b.textContent?.trim().toLowerCase(),
    );
    expect(words.some((w) => w?.includes('approve') && !w.includes('approvals'))).toBe(false);
    expect(el.textContent).toContain(COPY['C-ORD-head']);
  });

  it('CHAT-GENUI-7: the card carries a PAPER or LIVE text stamp; only LIVE has the brass frame', () => {
    const paper = mount(order()).el;
    expect(paper.querySelector('app-mode-stamp')?.textContent).toContain('PAPER');
    expect(paper.querySelector('.ticket')?.classList.contains('live')).toBe(false);
    TestBed.resetTestingModule();
    const live = mount(order({ stamp: 'LIVE' })).el;
    expect(live.querySelector('app-mode-stamp')?.textContent).toContain('LIVE');
    expect(live.querySelector('.ticket')?.classList.contains('live')).toBe(true);
  });

  it('CHAT-GENUI-8: shows instrument, side, quantity, limit and distance, quote age, value, caps, portfolio and expiry as a clock time', () => {
    const { el } = mount(order());
    const t = el.textContent ?? '';
    expect(t).toContain('AAPL.US');
    expect(t).toContain('Apple Inc');
    expect(el.querySelector('app-side-tag')).toBeTruthy();
    expect(t).toContain('10');
    expect(t).toMatch(/Limit .*190/);
    expect(t).toContain('+0.26%');
    expect(t).toContain('as of');
    expect(t).toContain('Core');
    expect(t).toContain('per order');
    expect(t).toContain('left today');
    expect(el.querySelector('.expiry')?.textContent).toBe(COPY['C-ORD-17']('15:42'));
  });

  it('CHAT-GENUI-9: failed risk checks are red lines and the card links to its source steps', () => {
    const { f, el } = mount(
      order({
        risk: {
          passed: false,
          checks: [{ name: 'Per order cap', ok: false, reason: 'Over the per order cap' }],
        },
      }),
    );
    expect(el.querySelector('[data-failed-check]')?.textContent).toBe('Over the per order cap');
    const spy = vi.fn();
    f.componentInstance.source.subscribe(spy);
    (el.querySelector('.src') as HTMLButtonElement).click();
    expect(spy).toHaveBeenCalledWith('call_p');
  });

  it('says before the review that a large order asks for its amount (REQ-PORT-PRE-14)', () => {
    const risk = { ...order().risk, largeOrder: { notional: 2500, currency: 'USD' } };
    const { el } = mount(order({ risk }));
    expect(el.querySelector('[data-large-order]')?.textContent).toContain('type its amount');
    TestBed.resetTestingModule();
    expect(mount(order()).el.querySelector('[data-large-order]')).toBeNull();
  });

  it('CHAT-A11Y-17: a failed check has a mark and an edge as well as colour, so forced colours keep it', () => {
    const { el } = mount(
      order({
        risk: {
          passed: false,
          checks: [{ name: 'Per order cap', ok: false, reason: 'Over the per order cap' }],
        },
      }),
    );
    const line = el.querySelector('[data-failed-check]')!.closest('p')!;
    expect(line.querySelector('.mark[aria-hidden="true"]')?.textContent?.trim()).toBeTruthy();
    const css = Array.from(document.querySelectorAll('style'))
      .map((s) => s.textContent ?? '')
      .join('\n');
    expect(css).toMatch(/\.failed[^{]*\{[^}]*border-left:\s*3px solid/);
  });

  it('CHAT-GENUI-18: Discard has the same size and weight as Review in Approvals and no countdown is shown', () => {
    const { f, el } = mount(order());
    const review = el.querySelector('a.btn')!;
    const discard = el.querySelector('button.btn')!;
    expect(discard.textContent?.trim()).toBe(COPY['C-ORD-2-discard']);
    expect(review.className).toBe(discard.className);
    expect(el.textContent).not.toMatch(/\d+:\d\d left|seconds left|minutes left/);
    const spy = vi.fn();
    f.componentInstance.discard.subscribe(spy);
    (discard as HTMLButtonElement).click();
    expect(spy).toHaveBeenCalledWith('drf_1');
  });

  it('CHAT-A11Y-16: the accessible name starts with the stamp, then side, quantity and instrument', () => {
    const { el } = mount(order({ stamp: 'LIVE', side: 'sell', quantity: 5 }));
    expect(el.querySelector('article')?.getAttribute('aria-label')).toBe('LIVE sell 5 AAPL.US');
    expect(orderName(order())).toBe('PAPER buy 10 AAPL.US');
  });

  it('CHAT-A11Y-15: the expiry is a fixed clock time outside every live region and does not change as time passes', () => {
    const o = order();
    const { f, el } = mount(o, o.expiresAt - 120_000);
    const expiry = el.querySelector('.expiry')!;
    const before = expiry.textContent;
    expect(
      expiry.closest('[aria-live], [role="status"], [role="alert"], [role="timer"]'),
    ).toBeNull();
    expect(el.querySelector('[aria-live], [role="status"], [role="timer"]')).toBeNull();
    f.componentRef.setInput('now', o.expiresAt - 60_000);
    f.detectChanges();
    expect(el.querySelector('.expiry')!.textContent).toBe(before);
  });

  it('CHAT-GENUI-8: an expired card says when it expired', () => {
    const o = order({ status: 'expired' });
    const { el } = mount(o, o.expiresAt + 1);
    expect(el.querySelector('.expiry')?.textContent).toBe(COPY['C-ORD-4']('15:42'));
  });

  it('CHAT-GENUI-10: after expiry Review in Approvals turns into Re-check price', () => {
    for (const status of ['pending', 'expired'] as const) {
      const o = order({ status });
      const { f, el } = mount(o, o.expiresAt + 1);
      expect(el.querySelector('a.btn')).toBeNull();
      const recheck = el.querySelector('[data-recheck]') as HTMLButtonElement;
      expect(recheck.textContent?.trim()).toBe('Re-check price');
      const spy = vi.fn();
      f.componentInstance.recheck.subscribe(spy);
      recheck.click();
      expect(spy).toHaveBeenCalledWith('drf_1');
      TestBed.resetTestingModule();
    }
  });

  it('CHAT-GENUI-10: a moved price offers Re-check price beside an equal Discard', () => {
    const { el } = mount(order({ status: 'needs_recheck' }));
    const [recheck, discard] = Array.from(el.querySelectorAll('.actions button'));
    expect(recheck.textContent?.trim()).toBe('Re-check price');
    expect(discard.textContent?.trim()).toBe(COPY['C-ORD-2-discard']);
    expect(recheck.className).toBe(discard.className);
    expect(el.querySelector('a.btn')).toBeNull();
  });

  it('CHAT-GENUI-10: a card checked again offers no action and points to the new card', () => {
    const o = order({ status: 'expired', replacedBy: 'drf_2' });
    const { el } = mount(o, o.expiresAt + 1);
    expect(el.querySelector('[data-replaced]')).toBeTruthy();
    expect(el.querySelector('.actions')).toBeNull();
  });

  it('CHAT-MKT-1, 5, 6, 9 and 10: the card states the trading moments the server sends', () => {
    const { el } = mount(
      order({
        firstExecution: {
          exchangeTime: '2026-04-06T09:30',
          localTime: '15:30 Europe/Berlin',
          extendedHours: false,
        },
        haltStatus: 'unknown',
        sessionWarning: 'opening_auction',
        waitingForTradingRun: true,
      }),
    );
    const t = el.textContent ?? '';
    expect(t).toContain(COPY['C-ORD-3']('2026-04-06', '09:30', '15:30 Europe/Berlin', false));
    expect(t).toContain('Regular hours only');
    expect(t).toContain(COPY['C-ORD-20-unknown']);
    // an unknown halt status is a note, only a halt is a warning
    expect(el.querySelector('[data-halt]')?.classList.contains('warn')).toBe(false);
    expect(t).toContain(COPY['C-ORD-21']);
    expect(t).toContain(COPY['C-ORD-15']);
    TestBed.resetTestingModule();
    const halted = mount(order({ haltStatus: 'halted' })).el;
    expect(halted.querySelector('[data-halt]')?.classList.contains('warn')).toBe(true);
    expect(halted.textContent).toContain(COPY['C-ORD-20-halted']);
  });

  it('CHAT-MKT-3: a draft that needs a recheck offers Re-check price in the chat', () => {
    const { el } = mount(order({ status: 'needs_recheck' }));
    const button = el.querySelector('[data-recheck]') as HTMLButtonElement;
    expect(button.textContent?.trim()).toBe(COPY['C-ORD-4-button']);
    expect(el.textContent).toContain('The price moved since this suggestion.');
  });

  it('CHAT-MKT-11: a sent order with no fill reads Working, never Filled', () => {
    const { el } = mount(order({ status: 'working' }));
    expect(el.querySelector('.status')?.textContent?.trim()).toBe('Working at the broker');
  });
});
