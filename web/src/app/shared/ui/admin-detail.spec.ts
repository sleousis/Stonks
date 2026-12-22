import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { SessionService } from '../../core/auth/session.service';
import { AdminDetail } from './admin-detail';

describe('AdminDetail', () => {
  function render(text: string | null, admin = true): HTMLElement {
    TestBed.configureTestingModule({
      providers: [{ provide: SessionService, useValue: { isAdmin: signal(admin) } }],
    });
    const fixture = TestBed.createComponent(AdminDetail);
    fixture.componentRef.setInput('text', text);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('folds the raw error under a toggle', () => {
    const el = render('HTTP 500 from /srv/lake');
    expect(el.querySelector('details')!.hasAttribute('open')).toBe(false);
    expect(el.querySelector('summary')!.textContent).toContain('Details for admins');
    expect(el.querySelector('.raw')!.textContent).toBe('HTTP 500 from /srv/lake');
  });

  it('shows nothing when the API sent no raw error', () => {
    expect(render(null).querySelector('details')).toBeNull();
  });

  it('offers Copy, and copies the raw error (REQ-UX-COPY-10)', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal('navigator', { clipboard: { writeText } });
    const el = render('HTTP 500 from /srv/lake');
    const copy = el.querySelector<HTMLButtonElement>('details button')!;
    expect(copy.textContent).toContain('Copy');
    copy.click();
    await Promise.resolve();
    expect(writeText).toHaveBeenCalledWith('HTTP 500 from /srv/lake');
    vi.unstubAllGlobals();
  });

  it('shows nothing to anyone but an admin, whatever the API sent', () => {
    const el = render('HTTP 500 from /srv/lake', false);
    expect(el.querySelector('details')).toBeNull();
    expect(el.textContent).not.toContain('srv');
  });
});
