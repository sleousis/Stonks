import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { COPY } from './copy';
import { NotSetUp } from './not-set-up';

function render(isAdmin: boolean) {
  TestBed.configureTestingModule({ providers: [provideRouter([])] });
  const fixture = TestBed.createComponent(NotSetUp);
  fixture.componentRef.setInput('isAdmin', isAdmin);
  fixture.detectChanges();
  return fixture.nativeElement as HTMLElement;
}

describe('NotSetUp', () => {
  it('CHAT-STATE-1: an admin sees the setup steps and a link to Settings', () => {
    const el = render(true);
    expect(el.querySelector('h2')?.textContent).toBe(COPY['C-STATE-1']);
    expect(el.querySelectorAll('.steps li').length).toBe(3);
    expect(el.querySelector('a')?.getAttribute('href')).toBe('/settings');
  });

  it('CHAT-STATE-1: others see Ask your admin, and there is no composer', () => {
    const el = render(false);
    expect(el.querySelector('h2')?.textContent).toBe(COPY['C-STATE-2']);
    expect(el.querySelector('textarea')).toBeNull();
    expect(el.querySelector('.steps')).toBeNull();
  });
});
