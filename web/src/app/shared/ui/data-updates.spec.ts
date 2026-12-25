import { Component, input } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import type { DataUpdate } from '../../api/models';
import { DataUpdates, type DataUpdatesSubject } from './data-updates';

@Component({
  imports: [DataUpdates],
  template: `<app-data-updates [subject]="subject()" [updates]="updates()" />`,
})
class Host {
  readonly subject = input<DataUpdatesSubject>('strategy');
  readonly updates = input<DataUpdate[]>([]);
}

const FRESH: DataUpdate = {
  kind: 'calendars',
  last_update_at: '2026-12-18T08:00:00Z',
  max_age_days: 14,
  stale: false,
};
const STALE: DataUpdate = {
  kind: 'fundamentals',
  last_update_at: '2020-01-02T08:00:00Z',
  max_age_days: 120,
  stale: true,
};

describe('DataUpdates', () => {
  function render(subject: DataUpdatesSubject, updates: DataUpdate[]): HTMLElement {
    const fixture = TestBed.createComponent(Host);
    fixture.componentRef.setInput('subject', subject);
    fixture.componentRef.setInput('updates', updates);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('renders nothing when it reads none of the tracked data', () => {
    expect(render('strategy', []).querySelector('dl')).toBeNull();
  });

  it('shows the date of each kind it reads, calm while fresh', () => {
    const el = render('strategy', [FRESH]);
    expect(el.querySelector('dt')?.textContent).toContain('Calendars');
    expect(el.querySelector('dd')?.textContent?.trim()).not.toBe('');
    expect(el.querySelector('.callout')).toBeNull();
  });

  it('warns that a strategy on stale company figures opens nothing new', () => {
    const el = render('strategy', [STALE, FRESH]);
    const warning = el.querySelector('.callout[data-tone="warn"]');
    expect(warning?.textContent).toContain('Company figures last updated');
    expect(warning?.textContent).toContain('more than 120 days ago');
    expect(warning?.textContent).toContain('this strategy opens no new positions');
    expect(warning?.textContent).not.toContain('Calendars');
    expect(el.querySelector('.is-stale dt')?.textContent).toContain('Company figures');
  });

  it('says what a stale kind means for a screen and a universe', () => {
    expect(render('screen', [STALE]).textContent).toContain('Matches that depend on them');
    TestBed.resetTestingModule();
    expect(render('universe', [STALE]).textContent).toContain('Its members may be out of date');
  });
});
