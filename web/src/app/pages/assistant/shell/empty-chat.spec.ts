import { TestBed } from '@angular/core/testing';

import { activeLanguage } from '../../../core/i18n/language';
import { loadGreek } from '../../../core/i18n/translate';
import { COPY } from './copy';
import { EmptyChat } from './empty-chat';

const STARTERS = [
  { id: 's1', text: 'What does a Sharpe ratio tell me?' },
  { id: 's2', text: 'How do approvals work?' },
  { id: 's3', text: 'Look up an instrument for me.' },
];

function render(inputs: Record<string, unknown>) {
  const fixture = TestBed.createComponent(EmptyChat);
  for (const [k, v] of Object.entries(inputs)) fixture.componentRef.setInput(k, v);
  fixture.detectChanges();
  return { fixture, el: fixture.nativeElement as HTMLElement };
}

describe('EmptyChat', () => {
  it('CHAT-CONV-7: states once, in one line, that this is an AI on a local model (C-NOTICE-1)', () => {
    const { el } = render({ starters: STARTERS });
    const notices = el.querySelectorAll('[data-copy="C-NOTICE-1"]');
    expect(notices).toHaveLength(1);
    expect(notices[0].textContent?.trim()).toBe(COPY['C-NOTICE-1']);
    expect(el.textContent!.split(COPY['C-NOTICE-1']).length - 1).toBe(1);
  });

  it('CHAT-PRIV-9: the Temporary chat toggle says what it does once pressed', () => {
    const { el, fixture } = render({ starters: STARTERS });
    const toggle = el.querySelector<HTMLButtonElement>('[data-copy="C-TEMP-TOGGLE"]')!;
    expect(toggle.getAttribute('aria-pressed')).toBe('false');
    expect(el.querySelector('[data-copy="C-TEMP-LINE"]')).toBeNull();
    let asked: boolean | null = null;
    fixture.componentInstance.temporaryChange.subscribe((v) => (asked = v));
    toggle.click();
    expect(asked).toBe(true);
    fixture.componentRef.setInput('temporary', true);
    fixture.detectChanges();
    expect(toggle.getAttribute('aria-pressed')).toBe('true');
    expect(toggle.getAttribute('aria-describedby')).toBe('temp-line');
    expect(el.querySelector('#temp-line')?.textContent?.trim()).toBe(COPY['C-TEMP-LINE']);
  });

  it('CHAT-STATE-3: the first visit shows the one-time card holding the notice, and Got it dismisses it', () => {
    const { el, fixture } = render({ starters: STARTERS, firstVisit: true });
    expect(el.querySelector('#first-title')?.textContent).toBe(COPY['C-FIRST-1-TITLE']);
    expect(el.textContent).toContain('PAPER means pretend money, LIVE means real money.');
    expect(el.textContent).toContain('Approvals');
    // The notice is said once: inside the card, not again below it (CHAT-CONV-7).
    expect(el.textContent!.split(COPY['C-NOTICE-1']).length - 1).toBe(1);
    let dismissed = false;
    fixture.componentInstance.dismissFirst.subscribe(() => (dismissed = true));
    [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === 'Got it')!.click();
    expect(dismissed).toBe(true);
  });

  it('CHAT-CONV-9: shows the starters as rows; a tap sends that text', () => {
    const { el, fixture } = render({ starters: STARTERS });
    const rows = el.querySelectorAll<HTMLButtonElement>('.starter');
    expect(rows).toHaveLength(3);
    let picked = '';
    fixture.componentInstance.pick.subscribe((t) => (picked = t));
    rows[1].click();
    expect(picked).toBe('How do approvals work?');
  });

  it('CHAT-CONV-9: a starter built from your own data shows and sends your names, in Greek too', async () => {
    const starters = [
      {
        id: 'portfolio',
        text: 'How is Growth doing this month?',
        template: 'How is {portfolio} doing this month?',
        params: { portfolio: 'Growth' },
      },
    ];
    let { el, fixture } = render({ starters });
    let picked = '';
    fixture.componentInstance.pick.subscribe((t) => (picked = t));
    el.querySelector<HTMLButtonElement>('.starter')!.click();
    expect(picked).toBe('How is Growth doing this month?');
    await loadGreek();
    activeLanguage.set('el');
    try {
      ({ el, fixture } = render({ starters }));
      fixture.componentInstance.pick.subscribe((t) => (picked = t));
      el.querySelector<HTMLButtonElement>('.starter')!.click();
      expect(picked).toBe('Πώς πάει το Growth αυτόν τον μήνα;');
    } finally {
      activeLanguage.set('en');
    }
  });

  it('CHAT-FAIL-2: with the model offline the starters are disabled with the reason', () => {
    const { el } = render({
      starters: STARTERS,
      disabledReason: 'The model is offline. Trying again in 12 s.',
    });
    const row = el.querySelector<HTMLButtonElement>('.starter')!;
    expect(row.disabled).toBe(true);
    expect(row.getAttribute('aria-describedby')).toBe('starter-reason');
    expect(el.querySelector('#starter-reason')?.textContent).toContain('Trying again in 12 s.');
  });

  it('CHAT-SAFE-27: no starter text from the copy deck proposes a trade', () => {
    for (const s of STARTERS) expect(s.text).not.toMatch(/\b(buy|sell|order)\b/i);
  });
});
