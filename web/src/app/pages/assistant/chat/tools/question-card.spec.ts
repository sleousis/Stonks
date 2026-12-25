import { TestBed } from '@angular/core/testing';

import type { Interrupt, QuestionPayload } from '../../../../api/assistant-events';
import { QuestionCard, type QuestionAnswer } from './question-card';

function card(payload: QuestionPayload) {
  const f = TestBed.createComponent(QuestionCard);
  const interrupt: Interrupt = {
    id: 'int_1',
    reason: 'question',
    toolCallId: 'c1',
    expiresAt: Date.now() + 60_000,
    payload,
  };
  f.componentRef.setInput('interrupt', interrupt);
  f.detectChanges();
  const answers: QuestionAnswer[] = [];
  f.componentInstance.answer.subscribe((a) => answers.push(a));
  return { f, el: f.nativeElement as HTMLElement, answers };
}

function button(el: HTMLElement, text: string): HTMLButtonElement {
  return Array.from(el.querySelectorAll('button')).find(
    (b) => b.textContent?.trim() === text,
  ) as HTMLButtonElement;
}

describe('QuestionCard', () => {
  it('CHAT-TOOL-6, CHAT-TOOL-7: choices are chips; Accept sends the chosen one', () => {
    const { f, el, answers } = card({
      prompt: 'Which portfolio?',
      kind: 'choices',
      choices: [
        { id: 'pf_a', label: 'Growth' },
        { id: 'pf_b', label: 'Income' },
      ],
    });
    expect(el.querySelector('.prompt')?.textContent).toBe('Which portfolio?');
    const chips = Array.from(el.querySelectorAll('.chip'));
    expect(chips.map((c) => c.textContent?.trim())).toEqual(['Growth', 'Income']);
    expect(button(el, 'Accept').disabled).toBe(true);
    (chips[1] as HTMLButtonElement).click();
    f.detectChanges();
    expect(chips[1].getAttribute('aria-pressed')).toBe('true');
    button(el, 'Accept').click();
    expect(answers).toEqual([{ decision: 'accept', answer: { choice: 'pf_b' } }]);
  });

  it('CHAT-TOOL-21: the listing question reads in the console language with the company name', () => {
    const { el } = card({
      prompt: 'the server prompt, in English',
      kind: 'choices',
      choices: [{ id: 'SHEL.LSE', label: 'SHEL.LSE', detail: 'Shell plc, LSE, GBX' }],
      listing: { company: 'Shell plc' },
    });
    expect(el.querySelector('.prompt')?.textContent).toBe(
      'Shell plc trades in more than one place. Which listing do you mean?',
    );
    expect(el.querySelector('.chip')?.textContent).toContain('GBX');
  });

  it('CHAT-TOOL-6: Decline and Cancel answer without a choice', () => {
    const { el, answers } = card({
      prompt: 'Which listing?',
      kind: 'choices',
      choices: [{ id: 'us', label: 'AAPL.US' }],
    });
    button(el, 'Decline').click();
    button(el, 'Cancel').click();
    expect(answers).toEqual([{ decision: 'decline' }, { decision: 'cancel' }]);
  });

  it('CHAT-TOOL-6, CHAT-TOOL-8: a small form, and a field asking for a secret is never drawn', () => {
    const { f, el, answers } = card({
      prompt: 'How many shares?',
      kind: 'form',
      fields: [
        { id: 'qty', label: 'Quantity', type: 'number', required: true },
        { id: 'pw', label: 'Password', type: 'text', required: false },
        { id: 'otp', label: '2FA code', type: 'text', required: false },
      ],
    });
    const labels = Array.from(el.querySelectorAll('label')).map((l) => l.textContent?.trim());
    expect(labels).toEqual(['Quantity']);
    expect(el.querySelector('input[type="password"]')).toBeNull();
    const qty = el.querySelector('input') as HTMLInputElement;
    qty.value = '10';
    qty.dispatchEvent(new Event('input'));
    f.detectChanges();
    button(el, 'Accept').click();
    expect(answers).toEqual([{ decision: 'accept', answer: { qty: '10' } }]);
  });
});
