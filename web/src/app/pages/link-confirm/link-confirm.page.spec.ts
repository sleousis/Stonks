import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { ActivatedRoute, provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { problem } from '../../../testing/auth-fixtures';
import { nextRequest, tick } from '../../../testing/http';
import { type LinkKind, LinkConfirmPage } from './link-confirm.page';

describe('LinkConfirmPage (REQ-ACCT-REG-15, REQ-NOTIF-MAIL-8)', () => {
  let controller: HttpTestingController;

  function render(kind: LinkKind, fragment: string | null = 't=tok') {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        { provide: ActivatedRoute, useValue: { snapshot: { fragment, data: { kind } } } },
      ],
    });
    controller = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(LinkConfirmPage);
    fixture.detectChanges();
    return fixture;
  }

  afterEach(() => controller.verify());

  it('spends the lost second factor link only on the tap', async () => {
    const fixture = render('mfa-recovery');
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('h1')?.textContent?.trim()).toBe('Reset two-step sign-in');
    controller.expectNone('/api/auth/mfa/recovery/confirm');
    el.querySelector<HTMLButtonElement>('.btn-primary')!.click();
    const req = await nextRequest(controller, '/api/auth/mfa/recovery/confirm', 'POST');
    expect(req.request.body).toEqual({ token: 'tok' });
    req.flush({ due_at: '2026-09-29T12:00:00+00:00' });
    await tick();
    fixture.detectChanges();
    expect(el.textContent).toContain('Two-step sign-in resets at your first sign-in after');
  });

  it('confirms an alert address', async () => {
    const fixture = render('alert-email');
    const el = fixture.nativeElement as HTMLElement;
    el.querySelector<HTMLButtonElement>('.btn-primary')!.click();
    (await nextRequest(controller, '/api/auth/alert-email/confirm', 'POST')).flush(null, {
      status: 204,
      statusText: 'No Content',
    });
    await tick();
    fixture.detectChanges();
    expect(el.textContent).toContain('Stonks alert emails come to this address now.');
  });

  it('says when the link was used', async () => {
    const fixture = render('alert-email');
    const el = fixture.nativeElement as HTMLElement;
    el.querySelector<HTMLButtonElement>('.btn-primary')!.click();
    (await nextRequest(controller, '/api/auth/alert-email/confirm', 'POST')).flush(
      problem(400, 'link_used: x'),
      { status: 400, statusText: 'Bad Request' },
    );
    await tick();
    fixture.detectChanges();
    expect(el.textContent).toContain('This link was already used.');
  });

  it('without a token, the link is expired', () => {
    const fixture = render('mfa-recovery', null);
    expect((fixture.nativeElement as HTMLElement).textContent).toContain('Link expired');
  });

  it('keeps the focus on the button while the link is checked (WCAG 2.4.3)', async () => {
    const fixture = render('alert-email');
    const el = fixture.nativeElement as HTMLElement;
    document.body.appendChild(el);
    const button = el.querySelector<HTMLButtonElement>('.btn-primary')!;
    button.focus();
    button.click();
    const req = await nextRequest(controller, '/api/auth/alert-email/confirm', 'POST');
    fixture.detectChanges();
    expect(button.getAttribute('aria-busy')).toBe('true');
    expect(document.activeElement).toBe(button);
    req.flush(null, { status: 500, statusText: 'Server Error' });
    await tick();
    fixture.detectChanges();
    expect(document.activeElement).toBe(button);
    el.remove();
  });
});
