import { TestBed } from '@angular/core/testing';

import { GuideLink, guideUrl } from './guide-link';

describe('GuideLink', () => {
  it('links the guide in a new tab', () => {
    TestBed.configureTestingModule({ imports: [GuideLink] });
    const fixture = TestBed.createComponent(GuideLink);
    fixture.componentRef.setInput('guide', 'options');
    fixture.detectChanges();
    const a: HTMLAnchorElement = fixture.nativeElement.querySelector('a');
    expect(a.getAttribute('href')).toBe(guideUrl('options'));
    expect(a.getAttribute('href')).toMatch(/docs\/guides\/options\.md$/);
    expect(a.target).toBe('_blank');
    expect(a.rel).toBe('noopener');
    expect(a.textContent!.trim()).toBe('Guide');
  });
});
