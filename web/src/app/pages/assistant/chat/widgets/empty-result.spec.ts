import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { widget } from '../testing';
import { EmptyResult } from './empty-result';

describe('EmptyResult', () => {
  it('CHAT-STATE-6: an empty result shows the reason and the next step, never a blank or a zero', () => {
    TestBed.configureTestingModule({ providers: [provideRouter([])] });
    const f = TestBed.createComponent(EmptyResult);
    f.componentRef.setInput(
      'widget',
      widget({
        kind: 'empty',
        data: { thing: 'bars', subject: 'XYZ.US', nextStep: 'Fetch prices in Data', link: '/data' },
      }),
    );
    f.detectChanges();
    const el = f.nativeElement as HTMLElement;
    expect(el.textContent).toContain('bars');
    expect(el.textContent).toContain('XYZ.US');
    expect(el.querySelector('a')?.textContent).toContain('Fetch prices in Data');
    expect(el.textContent?.trim()).not.toBe('0');
  });

  it('CHAT-STATE-6: with no subject the line reads "No positions." with no dangling "for"', () => {
    TestBed.configureTestingModule({ providers: [provideRouter([])] });
    const f = TestBed.createComponent(EmptyResult);
    f.componentRef.setInput(
      'widget',
      widget({
        kind: 'empty',
        data: {
          thing: 'positions',
          subject: '',
          nextStep: 'Positions appear after the first fill.',
          link: '/portfolio',
        },
      }),
    );
    f.detectChanges();
    const el = f.nativeElement as HTMLElement;
    expect(el.textContent).toContain('No positions.');
    expect(el.textContent).not.toContain(' for .');
  });
});
