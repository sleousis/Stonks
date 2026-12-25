import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import type { OutageView } from '../api/models';
import { RELOAD_PAGE } from '../core/pwa/app-update.service';
import { type ApiState, ConnectivityService } from '../core/pwa/connectivity.service';
import { OutagesService } from '../core/status/outages.service';
import { PRESS_TAIL_MS } from '../core/status/press.service';
import { ShellNotices, outageText, sinceText } from './shell-notices';

describe('ShellNotices', () => {
  const online = signal(true);
  const api = signal<ApiState>('ok');
  const lostAt = signal<number | null>(null);
  const outages = signal<OutageView[]>([]);
  const reload = vi.fn();

  beforeEach(() => {
    online.set(true);
    api.set('ok');
    lostAt.set(null);
    outages.set([]);
    TestBed.configureTestingModule({
      providers: [
        { provide: ConnectivityService, useValue: { online, api, lostAt } },
        { provide: OutagesService, useValue: { outages } },
        { provide: RELOAD_PAGE, useValue: reload },
      ],
    });
  });

  function render() {
    const fixture = TestBed.createComponent(ShellNotices);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    return { fixture, el, text: () => el.textContent!.replace(/\s+/g, ' ').trim() };
  }

  it('is silent when all is well', () => {
    expect(render().text()).toBe('');
  });

  it('says Stonks is gone and from when the figures are (REQ-QUAL-RES-12)', () => {
    const { fixture, text } = render();
    const at = Date.now() - 1000;
    lostAt.set(at);
    api.set('unreachable');
    fixture.detectChanges();
    expect(text()).toBe(
      `Stonks cannot be reached. No answer since ${sinceText(at)}, so every figure on this page is from before then. It comes back on its own.`,
    );
    api.set('busy');
    fixture.detectChanges();
    expect(text()).toContain('Stonks is too busy to answer.');
    online.set(false);
    fixture.detectChanges();
    expect(text()).toBe('');
  });

  it('names what is down and since when in one line each (REQ-UX-RESIL-8)', () => {
    const since = new Date(Date.now() - 60_000).toISOString();
    outages.set(
      ['scheduler', 'vendor', 'lake', 'broker', 'assistant'].map((key) => ({
        key,
        name: key,
        message: 'raw',
        since,
      })),
    );
    const lines = [...render().el.querySelectorAll('p')].map((p) => p.textContent!);
    expect(lines).toHaveLength(5);
    for (const line of lines) {
      expect(line).not.toContain('raw');
      expect(line).toContain(`Down since ${sinceText(Date.parse(since))}.`);
    }
    expect(outageText({ key: 'new', message: 'It is down.', since })).toContain('It is down.');
  });

  it('waits for a press to end, so it never moves the button from under it (REQ-UX-PAGE-8)', () => {
    vi.useFakeTimers();
    try {
      const { fixture, text } = render();
      const down = { key: 'broker', name: 'Broker', message: 'x', since: '2026-12-13T13:02:00Z' };
      document.body.dispatchEvent(new Event('pointerdown', { bubbles: true }));
      outages.set([down]);
      fixture.detectChanges();
      expect(text()).toBe('');
      document.body.dispatchEvent(new Event('pointerup', { bubbles: true }));
      fixture.detectChanges();
      // The click of a tap comes after the finger lifts.
      expect(text()).toBe('');
      vi.advanceTimersByTime(PRESS_TAIL_MS);
      fixture.detectChanges();
      expect(text()).toContain('The broker does not answer');

      // It goes away the same way, and a press before the change does not count.
      outages.set([]);
      fixture.detectChanges();
      expect(text()).toBe('');
    } finally {
      vi.useRealTimers();
    }
  });

  it('offers Reload when the page was kept for someone typing', () => {
    const { fixture, el } = render();
    fixture.componentRef.setInput('stale', true);
    fixture.detectChanges();
    el.querySelector('button')!.click();
    expect(reload).toHaveBeenCalled();
  });
});
