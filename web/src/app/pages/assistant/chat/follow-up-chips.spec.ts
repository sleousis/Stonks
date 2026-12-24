import { TestBed } from '@angular/core/testing';

import { activeLanguage } from '../../../core/i18n/language';
import { loadGreek } from '../../../core/i18n/translate';
import { FollowUpChips, shownChips } from './follow-up-chips';

const ITEMS = [
  { kind: 'check' as const, text: 'Show the data behind this.' },
  { kind: 'topic' as const, text: 'What drove the change in this portfolio?' },
  { kind: 'topic' as const, text: 'Explain this in simpler words.' },
];

function render(items: unknown) {
  const fixture = TestBed.createComponent(FollowUpChips);
  fixture.componentRef.setInput('items', items);
  fixture.detectChanges();
  return { fixture, el: fixture.nativeElement as HTMLElement };
}

describe('FollowUpChips (CHAT-CONV-17)', () => {
  it('shows up to three chips, the checking prompt first', () => {
    const { el } = render([...ITEMS.slice(1), ITEMS[0], { kind: 'topic', text: 'Extra?' }]);
    const chips = [...el.querySelectorAll<HTMLButtonElement>('.chip')];
    expect(chips).toHaveLength(3);
    expect(chips[0].dataset['kind']).toBe('check');
    expect(chips[0].textContent?.trim()).toBe('Show the data behind this.');
  });

  it('a tap hands the text over to fill the composer, it never sends', () => {
    const { el, fixture } = render(ITEMS);
    let picked = '';
    fixture.componentInstance.pick.subscribe((t) => (picked = t));
    el.querySelectorAll<HTMLButtonElement>('.chip')[1].click();
    expect(picked).toBe('What drove the change in this portfolio?');
    const hint = el.querySelector(
      `#${el.querySelector('.chip')!.getAttribute('aria-describedby')}`,
    );
    expect(hint?.textContent).toContain('Nothing is sent.');
  });

  it('shows and hands over the text in Greek on a Greek desk', async () => {
    await loadGreek();
    activeLanguage.set('el');
    try {
      const { el, fixture } = render(ITEMS);
      let picked = '';
      fixture.componentInstance.pick.subscribe((t) => (picked = t));
      el.querySelector<HTMLButtonElement>('.chip')!.click();
      expect(picked).not.toBe('Show the data behind this.');
      expect(picked.length).toBeGreaterThan(0);
    } finally {
      activeLanguage.set('en');
    }
  });

  it('renders nothing with no chips', () => {
    const { el } = render([]);
    expect(el.querySelector('ul')).toBeNull();
    expect(shownChips([])).toEqual([]);
  });
});
