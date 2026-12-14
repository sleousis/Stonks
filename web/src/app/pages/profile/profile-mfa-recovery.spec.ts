import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { nextRequest, tick } from '../../../testing/http';
import { ProfileMfaRecovery } from './profile-mfa-recovery';

describe('ProfileMfaRecovery (REQ-ACCT-REG-15)', () => {
  let controller: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    controller = TestBed.inject(HttpTestingController);
  });

  afterEach(() => controller.verify());

  async function render(dueAt: string | null) {
    const fixture = TestBed.createComponent(ProfileMfaRecovery);
    fixture.detectChanges();
    (await nextRequest(controller, '/api/auth/mfa/recovery')).flush({ due_at: dueAt });
    await tick();
    fixture.detectChanges();
    return fixture;
  }

  it('shows nothing when no reset waits', async () => {
    const fixture = await render(null);
    expect((fixture.nativeElement as HTMLElement).querySelector('[data-testid]')).toBeNull();
  });

  it('shows a waiting reset and cancels it', async () => {
    const fixture = await render('2026-09-29T12:00:00+00:00');
    const el = fixture.nativeElement as HTMLElement;
    expect(el.textContent).toContain('A reset of your two-step sign-in is waiting.');
    el.querySelector<HTMLButtonElement>('button')!.click();
    (await nextRequest(controller, '/api/auth/mfa/recovery', 'DELETE')).flush(null, {
      status: 204,
      statusText: 'No Content',
    });
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('[data-testid="mfa-recovery"]')).toBeNull();
  });
});
