import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { SessionService } from '../../core/auth/session.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { PAPER_RESUME_REASON, ResumeSheet, type ResumeRequest } from './resume-sheet';

describe('ResumeSheet', () => {
  const me = signal<{ mfa_fresh: boolean } | null>({ mfa_fresh: true });
  const verify = vi.fn();

  beforeEach(() => {
    me.set({ mfa_fresh: true });
    verify.mockReset().mockResolvedValue(undefined);
    TestBed.configureTestingModule({
      providers: [
        {
          provide: SessionService,
          useValue: { me, viaSession: () => true, verify },
        },
        { provide: PortfolioContextService, useValue: { nameOf: () => 'Growth' } },
      ],
    });
  });

  function openSheet(live: boolean, extra: Partial<ResumeRequest> = {}) {
    const fixture = TestBed.createComponent(ResumeSheet);
    fixture.detectChanges();
    const answer = fixture.componentInstance.open({
      lines: [{ label: 'Covers', value: 'Main' }],
      live,
      ...extra,
    });
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    const submit = el.querySelector<HTMLButtonElement>('button[type="submit"]')!;
    return { el, submit, answer, fixture };
  }

  function type(el: HTMLElement, selector: string, value: string): void {
    const input = el.querySelector<HTMLInputElement | HTMLTextAreaElement>(selector)!;
    input.value = value;
    input.dispatchEvent(new Event('input'));
  }

  it('resumes paper in one tap: no phrase, no reason box, no checks (PO-07)', async () => {
    const { el, submit, answer } = openSheet(false);
    expect(submit.textContent).toContain('Resume trading');
    expect(el.querySelector('#resume-typed')).toBeNull();
    expect(el.querySelector('#resume-reason')).toBeNull();
    expect(el.querySelector('.checks')).toBeNull();
    expect(submit.disabled).toBe(false);
    submit.click();
    expect(await answer).toEqual({ reason: PAPER_RESUME_REASON, overrideChecks: false });
  });

  it('still shows a failed check on paper, behind the override', () => {
    const { el, fixture } = openSheet(false);
    fixture.componentInstance.setChecks({
      halt_id: 1,
      passed: false,
      checks: [{ name: 'gateway_up', passed: false, detail: 'down', portfolio_id: null }],
    });
    fixture.detectChanges();
    expect(el.querySelector('.checks')?.textContent).toContain('Gateway up');
    expect(el.querySelector('#resume-override')).not.toBeNull();
  });

  it('names the portfolio of a check, never its id (REQ-UX-COPY-4)', () => {
    const { el, fixture } = openSheet(true);
    fixture.componentInstance.setChecks({
      halt_id: 1,
      passed: false,
      checks: [{ name: 'gateway_up', passed: false, detail: 'down', portfolio_id: 'pf_1a2b3c' }],
    });
    fixture.detectChanges();
    expect(el.querySelector('.checks')?.textContent).toContain('Growth');
    expect(el.textContent).not.toContain('pf_');
  });

  it('keeps the reason, the typed words and the checks for real money', () => {
    const { el, submit } = openSheet(true);
    expect(el.querySelector('#resume-typed')).not.toBeNull();
    expect(el.querySelector('#resume-reason')).not.toBeNull();
    expect(el.querySelector('.checks')).not.toBeNull();
    expect(submit.disabled).toBe(true);
  });

  it('uses the primary button and the PAPER stamp on paper', () => {
    const { el, submit } = openSheet(false);
    expect(submit.classList).toContain('btn-primary');
    expect(submit.classList).not.toContain('btn-danger');
    expect(el.querySelector('app-mode-stamp')?.textContent).toContain('PAPER');
  });

  it('restarts real money on the live ticket: brass frame and brass button, never red (F8)', () => {
    const { el, submit } = openSheet(true);
    expect(el.querySelector('.ticket')!.classList).toContain('live');
    expect(el.querySelector('app-mode-stamp')?.textContent).toContain('LIVE');
    expect(submit.classList).toContain('btn-live');
    expect(submit.classList).not.toContain('btn-danger');
    expect(submit.classList).not.toContain('btn-primary');
  });

  it('never asks a code on paper, even when the last one is stale (PORT3)', async () => {
    me.set({ mfa_fresh: false });
    const { el, submit, answer } = openSheet(false);
    expect(el.querySelector('#resume-code')).toBeNull();
    expect(submit.disabled).toBe(false);
    submit.click();
    expect(await answer).toEqual({ reason: PAPER_RESUME_REASON, overrideChecks: false });
    expect(verify).not.toHaveBeenCalled();
  });

  it('puts a stale code step inside a live ticket and checks it before answering (F138)', async () => {
    me.set({ mfa_fresh: false });
    const { el, submit, answer, fixture } = openSheet(true);
    fixture.componentInstance.setChecks({ halt_id: 1, passed: true, checks: [] });
    fixture.detectChanges();
    const code = el.querySelector('.ticket #resume-code')!;
    // REQ-ACCT-UX-8: the number keyboard, and the code the phone offers.
    expect(code.getAttribute('inputmode')).toBe('numeric');
    expect(code.getAttribute('autocomplete')).toBe('one-time-code');
    type(el, '#resume-reason', 'Broker back');
    type(el, '#resume-typed', 'RESUME TRADING');
    fixture.detectChanges();
    expect(submit.disabled).toBe(true);
    type(el, '#resume-code', '12345');
    fixture.detectChanges();
    expect(verify).not.toHaveBeenCalled();
    // The sixth digit sends the ticket on its own.
    type(el, '#resume-code', '123456');
    expect(await answer).toEqual({ reason: 'Broker back', overrideChecks: false });
    expect(verify).toHaveBeenCalledWith({ code: '123456' });
  });

  it('waits for the typed words before a six-digit code sends a live ticket', async () => {
    me.set({ mfa_fresh: false });
    const { el, submit, fixture } = openSheet(true);
    fixture.componentInstance.setChecks({ halt_id: 1, passed: true, checks: [] });
    type(el, '#resume-code', '123456');
    fixture.detectChanges();
    expect(verify).not.toHaveBeenCalled();
    expect(submit.disabled).toBe(true);
  });

  it('keeps the ticket open and says why when the code is wrong', async () => {
    me.set({ mfa_fresh: false });
    verify.mockRejectedValue(new Error('That code is not valid.'));
    const { el, fixture } = openSheet(true);
    fixture.componentInstance.setChecks({ halt_id: 1, passed: true, checks: [] });
    fixture.detectChanges();
    type(el, '#resume-reason', 'Broker back');
    type(el, '#resume-typed', 'RESUME TRADING');
    fixture.detectChanges();
    type(el, '#resume-code', '000000');
    await Promise.resolve();
    await Promise.resolve();
    fixture.detectChanges();
    expect(el.querySelector('#resume-code-error')?.textContent).toContain('not valid');
    expect(el.querySelector('.ticket')).not.toBeNull();
  });

  it('clears a halt with a reason and no code or typed words', async () => {
    me.set({ mfa_fresh: false });
    const { el, submit, answer, fixture } = openSheet(false, { action: 'clear', count: 2 });
    expect(el.querySelector('h2')!.textContent).toContain('Clear 2 halts?');
    expect(submit.textContent).toContain('Clear halts');
    expect(el.querySelector('#resume-code')).toBeNull();
    expect(el.querySelector('#resume-typed')).toBeNull();
    submit.click();
    fixture.detectChanges();
    expect(el.querySelector('#resume-reason-hint')?.textContent).toContain('Say why');
    type(el, '#resume-reason', 'Checked it');
    fixture.detectChanges();
    submit.click();
    expect(await answer).toEqual({ reason: 'Checked it', overrideChecks: false });
  });

  it('asks a stale code to clear real money (PORT4)', async () => {
    me.set({ mfa_fresh: false });
    const { el, submit, fixture } = openSheet(true, { action: 'clear' });
    expect(el.querySelector('#resume-code')).not.toBeNull();
    expect(el.querySelector('#resume-code-hint')?.textContent).toContain('Clearing real money');
    type(el, '#resume-reason', 'Checked it');
    fixture.detectChanges();
    expect(submit.disabled).toBe(true);
  });
});
