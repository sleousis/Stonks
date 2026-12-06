import { provideHttpClientTesting } from '@angular/common/http/testing';
import { type Type } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { tick } from '../../../testing/http';
import { SignupSentPage } from './sent.page';
import { SignupWaitingPage } from './waiting.page';

/**
 * After Create account the button that had focus is gone, so the next page
 * lands focus on its heading: a screen reader hears the outcome first
 * (WCAG 2.4.3, 4.1.3).
 */
describe('Sign-up result pages move focus to the heading', () => {
  async function arrive(page: Type<unknown>): Promise<HTMLElement> {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    const fixture = TestBed.createComponent(page);
    document.body.appendChild(fixture.nativeElement);
    fixture.detectChanges();
    await tick();
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('Check your email', async () => {
    const el = await arrive(SignupSentPage);
    expect(document.activeElement).toBe(el.querySelector('h1'));
    el.remove();
  });

  it('Waiting for approval', async () => {
    const el = await arrive(SignupWaitingPage);
    expect(document.activeElement).toBe(el.querySelector('h1'));
    el.remove();
  });
});
