import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { ChatSession } from './chat-session';
import { type ChatState, initialState } from './chat-state';
import { COPY } from './copy';
import type { Plan, PlanItem } from './live-events';
import { PlanCard, planShows, planWindow } from './plan-card';
import { ViewPrefs } from './view-prefs';

function items(n: number, active: number): PlanItem[] {
  return Array.from({ length: n }, (_, i) => ({
    id: `p${i}`,
    text: `Step ${i + 1}`,
    status: i < active ? 'done' : i === active ? 'active' : 'pending',
  }));
}

describe('plan card', () => {
  beforeEach(() => localStorage.clear());

  it('shows the active row, two before and two after, and counts the rest', () => {
    const w = planWindow(items(9, 4));
    expect(w.rows.map((r) => r.id)).toEqual(['p2', 'p3', 'p4', 'p5', 'p6']);
    expect(w.hidden).toBe(4);
    expect(planWindow(items(9, 0)).rows[0].id).toBe('p0');
    expect(planWindow(items(9, 8)).rows.at(-1)!.id).toBe('p8');
    expect(planWindow(items(4, 1)).hidden).toBe(0);
  });

  it('is pinned while its turn runs, and after it only while items are left', () => {
    const plan: Plan = { runId: 'trn_1', items: items(3, 3) };
    expect(planShows(plan, 'trn_1')).toBe(true);
    expect(planShows(plan, null)).toBe(false);
    expect(planShows({ runId: 'trn_1', items: items(3, 1) }, null)).toBe(true);
    expect(planShows(null, 'trn_1')).toBe(false);
  });

  function mount(plan: Plan | null, running = true) {
    const st = signal<ChatState>({
      ...initialState('cnv_1'),
      plan,
      run: running
        ? { runId: 'trn_1', kind: 'message', startedAt: 0, userMessageId: 1, answerKey: 'r:1' }
        : null,
    });
    TestBed.configureTestingModule({
      providers: [
        {
          provide: ChatSession,
          useValue: { state: st, plan: () => st().plan },
        },
      ],
    });
    const f = TestBed.createComponent(PlanCard);
    f.detectChanges();
    return { f, el: f.nativeElement as HTMLElement };
  }

  it('C-PLAN-1: the header counts done of total, rows are a list with each status in words', () => {
    const { el } = mount({ runId: 'trn_1', items: items(3, 1) });
    expect(el.querySelector('.head')!.textContent).toContain(COPY['C-PLAN-1'](1, 3));
    expect(el.querySelector('ul')!.getAttribute('role')).toBe('list');
    const first = el.querySelectorAll('li')[0];
    expect(first.textContent).toContain(COPY['C-PLAN-done']);
    expect(el.querySelectorAll('li')[1].getAttribute('data-status')).toBe('active');
  });

  it('collapses to its header with planOpen off, and shows no card with no plan', () => {
    const { f, el } = mount({ runId: 'trn_1', items: items(3, 1) });
    TestBed.inject(ViewPrefs).togglePlan();
    f.detectChanges();
    expect(el.querySelector('ul')).toBeNull();
    expect(el.querySelector('.head')!.getAttribute('aria-expanded')).toBe('false');
  });

  it('C-PLAN-2: "+n more" opens the whole plan', () => {
    const { f, el } = mount({ runId: 'trn_1', items: items(8, 3) });
    const more = el.querySelector('.more') as HTMLButtonElement;
    expect(more.textContent!.trim()).toBe(COPY['C-PLAN-2'](3));
    more.click();
    f.detectChanges();
    expect(el.querySelectorAll('li').length).toBe(8);
  });
});
