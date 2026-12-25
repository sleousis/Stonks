import { TestBed } from '@angular/core/testing';
import { ActivatedRoute, provideRouter } from '@angular/router';

import { GLOSSARY, GLOSSARY_KEYS, METRIC_KEYS } from '../../core/help/glossary';
import { GlossaryPage } from './glossary.page';

describe('GlossaryPage', () => {
  function render(fragment: string | null = null) {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        { provide: ActivatedRoute, useValue: { snapshot: { fragment } } },
      ],
    });
    const fixture = TestBed.createComponent(GlossaryPage);
    fixture.detectChanges();
    return { fixture, el: fixture.nativeElement as HTMLElement };
  }

  it('opens with the product in five sentences (F21)', () => {
    const { el } = render();
    expect(el.querySelector('h1')?.textContent).toContain('Help');
    expect(el.querySelectorAll('.steps li').length).toBe(5);
  });

  it('starts with How do I tasks that link into the console (F23)', () => {
    const { el } = render();
    const first = el.querySelector('section.page-section h2');
    expect(first?.textContent?.trim()).toBe('How do I');
    const tasks = [...el.querySelectorAll<HTMLElement>('.task')];
    expect(tasks.map((t) => t.dataset['task'])).toEqual([
      'stop',
      'approve',
      'halt',
      'runbooks',
      'test',
      'follow',
      'signals',
      'live',
      'alerts',
    ]);
    const links = (id: string) =>
      [...el.querySelectorAll<HTMLAnchorElement>(`[data-task="${id}"] a`)].map((a) =>
        a.getAttribute('href'),
      );
    expect(links('approve')).toEqual(['/help/tasks/approve', '/orders?tab=approvals']);
    expect(links('live')).toEqual(['/help/tasks/live', '/going-live']);
    // REQ-UX-HELP-4: every task page is reachable from How do I.
    for (const id of ['stop', 'approve', 'test', 'signals', 'live']) {
      expect(links(id)[0]).toBe(`/help/tasks/${id}`);
    }
    expect(links('halt')).toEqual(['/ops/halts']);
  });

  it('lists every glossary term with an anchor named after its key', () => {
    const { el } = render();
    expect(el.querySelectorAll('.term').length).toBe(GLOSSARY_KEYS.length);
    const sharpe = el.querySelector('#sharpe')!;
    expect(sharpe.textContent).toContain(GLOSSARY.sharpe.term);
    expect(sharpe.textContent).toContain(GLOSSARY.sharpe.short);
  });

  it('opens with how Stonks works, then the trading words and the figures (F5)', () => {
    const { el } = render();
    // The title without its count.
    const headings = [...el.querySelectorAll('section.group h2')].map((h) =>
      h.firstChild?.textContent?.trim(),
    );
    expect(headings).toEqual([
      'Core words',
      'Trading words',
      'Your money and alerts',
      'The assistant',
      'Figures',
      'Research words',
    ]);
    expect(el.querySelector('#on_trial')!.textContent).toContain('On trial');
    expect(el.querySelector('#test_book')!.textContent).toContain('Test book');
    const trading = el.querySelectorAll('section.group')[1];
    expect(trading.querySelector('#kill_switch')!.textContent).toContain('Stop trading');
    expect(trading.querySelector('#dry_run')).not.toBeNull();
  });

  it('filters by a word in the term or its explanation', () => {
    const { el, fixture } = render();
    const input = el.querySelector<HTMLInputElement>('#glossary-filter')!;
    input.value = 'drawdown';
    input.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    const terms = [...el.querySelectorAll('.term dt')].map((d) => d.textContent);
    expect(terms.length).toBeGreaterThan(0);
    expect(terms.length).toBeLessThan(METRIC_KEYS.length);
    expect(terms).toContain(GLOSSARY.max_drawdown.term);
    // The five sentences stay while filtering, as before the redesign.
    expect(el.querySelectorAll('.steps li').length).toBe(5);
  });

  it('says so when nothing matches', () => {
    const { el, fixture } = render();
    const input = el.querySelector<HTMLInputElement>('#glossary-filter')!;
    input.value = 'zzzz';
    input.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    expect(el.textContent).toContain('No term matches');
  });

  it('marks the linked term', () => {
    const { el } = render('max_drawdown');
    expect(el.querySelector('#max_drawdown')!.classList).toContain('target');
  });
});
