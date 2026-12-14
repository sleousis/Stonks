import { TestBed } from '@angular/core/testing';
import { signal } from '@angular/core';

import { ApiError } from '../http/api-error';
import { SessionService } from './session.service';
import { StepUpDialog } from './step-up-dialog';
import { type StepUpRequest, StepUpService } from './step-up.service';

describe('StepUpDialog', () => {
  const request = signal<StepUpRequest | null>(null);
  const service = {
    request: request.asReadonly(),
    submit: vi.fn(async () => undefined),
    submitPasskey: vi.fn(async () => undefined),
    cancel: vi.fn(() => request.set(null)),
  };

  const passkeyReady = signal(false);

  beforeEach(() => {
    request.set(null);
    passkeyReady.set(false);
    service.submitPasskey.mockReset();
    service.submit.mockReset();
    service.cancel.mockClear();
    TestBed.configureTestingModule({
      providers: [
        { provide: StepUpService, useValue: service },
        { provide: SessionService, useValue: { passkeyReady: passkeyReady.asReadonly() } },
      ],
    });
  });

  function render() {
    const fixture = TestBed.createComponent(StepUpDialog);
    fixture.detectChanges();
    return fixture;
  }

  function type(el: HTMLElement, selector: string, value: string) {
    const input = el.querySelector<HTMLInputElement>(selector)!;
    input.value = value;
    input.dispatchEvent(new Event('input'));
  }

  it('shows the reason and sends the app code', async () => {
    const fixture = render();
    request.set({ reason: 'Turn on auto for momentum' });
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    expect(el.textContent).toContain('Turn on auto for momentum');

    type(el, '#step-up-code', ' 123456 ');
    fixture.detectChanges();
    el.querySelector('form')!.dispatchEvent(new Event('submit'));
    await fixture.whenStable();
    expect(service.submit).toHaveBeenCalledWith({ code: '123456' });
  });

  it('offers the passkey first when the account has one (REQ-ACCT-MFA-9)', async () => {
    passkeyReady.set(true);
    const fixture = render();
    request.set({ reason: 'x' });
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    const button = el.querySelector<HTMLButtonElement>('.passkey')!;
    expect(button.textContent).toContain('Use passkey or fingerprint');
    expect(el.querySelector('#step-up-code')).not.toBeNull();
    button.click();
    await fixture.whenStable();
    expect(service.submitPasskey).toHaveBeenCalled();
  });

  it('says a cancelled passkey prompt in plain words', async () => {
    passkeyReady.set(true);
    service.submitPasskey.mockRejectedValue(
      Object.assign(new Error('x'), { name: 'NotAllowedError' }),
    );
    const fixture = render();
    request.set({ reason: 'x' });
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    el.querySelector<HTMLButtonElement>('.passkey')!.click();
    await fixture.whenStable();
    fixture.detectChanges();
    expect(el.querySelector('#step-up-error')!.textContent).toContain('closed or timed out');
  });

  it('shows no passkey button without a passkey', () => {
    const fixture = render();
    request.set({ reason: 'x' });
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('.passkey')).toBeNull();
  });

  it('sends a recovery code when switched', async () => {
    const fixture = render();
    request.set({ reason: 'x' });
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    el.querySelector<HTMLButtonElement>('.switch')!.click();
    fixture.detectChanges();
    type(el, '#step-up-recovery', 'abcd-efgh');
    fixture.detectChanges();
    el.querySelector('form')!.dispatchEvent(new Event('submit'));
    await fixture.whenStable();
    expect(service.submit).toHaveBeenCalledWith({ recovery_code: 'abcd-efgh' });
  });

  it('shows a wrong code inline', async () => {
    service.submit.mockRejectedValue(
      new ApiError(401, 'x', 'That did not match. Try again.', [], 'invalid_credentials'),
    );
    const fixture = render();
    request.set({ reason: 'x' });
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    type(el, '#step-up-code', '000000');
    fixture.detectChanges();
    el.querySelector('form')!.dispatchEvent(new Event('submit'));
    await fixture.whenStable();
    fixture.detectChanges();
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('did not match');
  });

  it('cancels', () => {
    const fixture = render();
    request.set({ reason: 'x' });
    fixture.detectChanges();
    const buttons = [...fixture.nativeElement.querySelectorAll('button')] as HTMLButtonElement[];
    buttons.find((b) => b.textContent?.trim() === 'Cancel')!.click();
    expect(service.cancel).toHaveBeenCalled();
  });

  it('opens with focus on the code field (UX-47)', async () => {
    const fixture = render();
    // jsdom has no showModal and will not focus inside a closed dialog: open it as a browser does.
    const dialog = (fixture.nativeElement as HTMLElement).querySelector('dialog')!;
    Object.assign(dialog, { showModal: () => dialog.setAttribute('open', '') });
    request.set({ reason: 'x' });
    await fixture.whenStable();
    fixture.detectChanges();
    expect(document.activeElement?.id).toBe('step-up-code');
  });

  it('cancels on Escape, through the shared sheet (UX-48)', () => {
    const fixture = render();
    request.set({ reason: 'x' });
    fixture.detectChanges();
    const dialog = (fixture.nativeElement as HTMLElement).querySelector('app-sheet dialog')!;
    dialog.dispatchEvent(new Event('cancel', { cancelable: true }));
    expect(service.cancel).toHaveBeenCalled();
  });

  it('REQ-ACCT-UX-8: the code field opens the number keyboard and takes the offered code', () => {
    const fixture = render();
    request.set({ reason: 'x' });
    fixture.detectChanges();
    const input = (fixture.nativeElement as HTMLElement).querySelector('#step-up-code')!;
    expect(input.getAttribute('inputmode')).toBe('numeric');
    expect(input.getAttribute('autocomplete')).toBe('one-time-code');
  });

  it('REQ-ACCT-UX-10: a wrong code is announced and the cursor is back in the code', async () => {
    service.submit.mockImplementation(async () => {
      // A round trip to the server, as in the browser.
      await new Promise((done) => setTimeout(done, 20));
      throw new ApiError(401, 'x', 'That did not match. Try again.', [], 'invalid_credentials');
    });
    const fixture = render();
    const el: HTMLElement = fixture.nativeElement;
    document.body.append(el);
    const dialog = el.querySelector('dialog')!;
    Object.assign(dialog, { showModal: () => dialog.setAttribute('open', '') });
    request.set({ reason: 'x' });
    await fixture.whenStable();
    type(el, '#step-up-code', '000000');
    el.querySelector<HTMLButtonElement>('button[type="submit"]')!.focus();
    for (let attempt = 0; attempt < 2; attempt++) {
      const before = el.querySelector('#step-up-error');
      el.querySelector('form')!.dispatchEvent(new Event('submit'));
      // A new alert element each time, so the same message is read out again.
      await vi.waitFor(() => {
        expect(el.querySelector('#step-up-error')).not.toBeNull();
        expect(el.querySelector('#step-up-error') === before).toBe(false);
      });
      const alert = el.querySelector('#step-up-error')!;
      expect(alert.getAttribute('role')).toBe('alert');
      const input = el.querySelector<HTMLInputElement>('#step-up-code')!;
      expect(input.getAttribute('aria-describedby')).toBe('step-up-error');
      expect(document.activeElement).toBe(input);
      expect(input.selectionEnd).toBe(6);
    }
    el.remove();
  });

  it('CHAT-A11Y-18: the code field takes one-time codes and a pasted code with spaces or a dash', async () => {
    const fixture = render();
    request.set({ reason: 'Approve the order for AAPL.US.' });
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    const input = el.querySelector<HTMLInputElement>('#step-up-code')!;
    expect(input.getAttribute('autocomplete')).toBe('one-time-code');
    const paste = new Event('paste', { cancelable: true }) as Event & { clipboardData: unknown };
    paste.clipboardData = { getData: () => ' 123-456 ' };
    input.dispatchEvent(paste);
    fixture.detectChanges();
    expect(paste.defaultPrevented).toBe(true);
    expect(input.value).toBe('123456');
  });
});
