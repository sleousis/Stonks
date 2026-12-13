import { TestBed } from '@angular/core/testing';

import { AdminDetail } from './admin-detail';

describe('AdminDetail', () => {
  function render(text: string | null): HTMLElement {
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
});
