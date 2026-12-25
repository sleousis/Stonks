import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { GLOSSARY } from '../../core/help/glossary';
import { HELP_GUIDE_IDS, HELP_GUIDES } from '../../core/help/tasks';
import { HelpTaskPage } from './help-task.page';

/** REQ-UX-HELP-4: Help has task pages as well as the glossary. */
describe('HelpTaskPage', () => {
  function render(id: string) {
    TestBed.configureTestingModule({ providers: [provideRouter([])] });
    const fixture = TestBed.createComponent(HelpTaskPage);
    fixture.componentRef.setInput('id', id);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('has a page for each task the row names', () => {
    expect([...HELP_GUIDE_IDS].sort()).toEqual(['approve', 'live', 'signals', 'stop', 'test']);
  });

  it('shows the steps in order, the page that does it and a way back to Help', () => {
    const el = render('approve');
    const guide = HELP_GUIDES.approve;
    expect(el.querySelector('h1')?.textContent).toContain(guide.title);
    const steps = [...el.querySelectorAll('ol.task-steps > li')].map((li) =>
      li.textContent?.trim(),
    );
    expect(steps).toEqual([...guide.steps]);
    const action = el.querySelector<HTMLAnchorElement>('a.task-action')!;
    expect(action.getAttribute('href')).toBe('/orders?tab=approvals');
    expect(el.querySelector('a[href="/help/glossary"]')).not.toBeNull();
  });

  it('explains the words the steps use, each linked to the glossary', () => {
    const el = render('signals');
    const words = [...el.querySelectorAll<HTMLElement>('.task-words .word')];
    expect(words.map((w) => w.dataset['term'])).toEqual([...HELP_GUIDES.signals.terms]);
    const first = words[0];
    expect(first.textContent).toContain(GLOSSARY.signals_only.term);
    expect(first.textContent).toContain(GLOSSARY.signals_only.short);
    expect(first.querySelector('a')!.getAttribute('href')).toBe('/help/glossary#signals_only');
  });

  it('lists the other tasks, never the one on screen', () => {
    const el = render('stop');
    const others = [...el.querySelectorAll<HTMLAnchorElement>('.other-tasks a')].map((a) =>
      a.getAttribute('href'),
    );
    expect(others).toEqual([
      '/help/tasks/approve',
      '/help/tasks/test',
      '/help/tasks/signals',
      '/help/tasks/live',
      '/help/glossary',
    ]);
  });

  it('says plainly when a task page does not exist', () => {
    const el = render('nope');
    expect(el.querySelector('h1')?.textContent).toContain('Help');
    expect(el.textContent).toContain('There is no help page with that name.');
    expect(el.querySelector('ol.task-steps')).toBeNull();
    expect(el.querySelector('.other-tasks a[href="/help/tasks/stop"]')).not.toBeNull();
  });
});
