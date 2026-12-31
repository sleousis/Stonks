import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { nextRequest, page, tick } from '../../../../testing/http';
import type { TaskRunView, TaskView, TasksView } from '../../../api/models';
import { provideApi } from '../../../api/provide-api';
import { SessionService } from '../../../core/auth/session.service';
import { marketOptions, reasonText, runText, whenText } from './task-text';
import { AssistantTasksPage } from './tasks.page';

const API = '/api/assistant/tasks';

const RUN: TaskRunView = {
  id: 'trr_1',
  scheduledFor: '2026-12-22T08:00:00Z',
  startedAt: '2026-12-22T08:00:03Z',
  finishedAt: '2026-12-22T08:00:30Z',
  status: 'told',
  reason: null,
  manual: false,
  conversationId: 'cnv_1',
};

const TASK: TaskView = {
  id: 'tsk_1',
  title: 'Any halts',
  question: 'Any halts on my names?',
  condition: 'there is one',
  schedule: { type: 'session', calendar: 'XNYS', anchor: 'close', offsetMinutes: -15 },
  portfolioId: null,
  enabled: true,
  nextRunAt: '2026-12-23T20:45:00Z',
  lastRun: RUN,
};

const view = (over: Partial<TasksView> = {}): TasksView => ({
  available: true,
  paused: false,
  limit: 10,
  calendars: ['ASEX', 'XETR', 'XNYS'],
  items: [TASK],
  ...over,
});

describe('AssistantTasksPage', () => {
  let fixture: ComponentFixture<AssistantTasksPage>;
  let http: HttpTestingController;
  let el: HTMLElement;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
    const session = TestBed.inject(SessionService);
    vi.spyOn(session, 'can').mockReturnValue(true);
    vi.spyOn(session, 'whyNot').mockReturnValue(null);
    vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
  });

  afterEach(() => http.verify());

  async function settle() {
    await tick();
    fixture.detectChanges();
  }

  async function render(tasks: TasksView, portfolios: unknown[] = []) {
    fixture = TestBed.createComponent(AssistantTasksPage);
    fixture.detectChanges();
    (await nextRequest(http, API)).flush(tasks);
    (await nextRequest(http, '/api/portfolios')).flush(page(portfolios));
    await settle();
    (await nextRequest(http, '/api/assistant/briefings/prefs')).flush({
      available: true,
      pre_open: false,
      post_close: false,
    });
    await settle();
    el = fixture.nativeElement as HTMLElement;
  }

  const button = (name: string) =>
    [...el.querySelectorAll('button')].find((b) => b.textContent!.trim() === name)!;

  function type(selector: string, value: string) {
    const input = el.querySelector<HTMLInputElement>(selector)!;
    input.value = value;
    input.dispatchEvent(new Event('input'));
    fixture.detectChanges();
  }

  function submit() {
    el.querySelector('form')!.dispatchEvent(new Event('submit'));
    fixture.detectChanges();
  }

  it('starts a task from an example and saves it in the person time zone', async () => {
    await render(view({ items: [] }));
    expect(el.textContent).toContain('No tasks yet');
    el.querySelector<HTMLButtonElement>('.example')!.click();
    fixture.detectChanges();
    submit();
    const req = await nextRequest(http, API, 'POST');
    expect(req.request.body).toMatchObject({
      question: 'What changed in my portfolio since yesterday, and why?',
      condition: null,
      schedule: { type: 'daily', at: '08:00', weekdays: [0, 1, 2, 3, 4] },
      enabled: true,
    });
    expect(req.request.body.schedule.timezone).toBeTruthy();
    req.flush(TASK);
    await tick();
    (await nextRequest(http, API)).flush(view());
    await settle();
    expect(el.textContent).toContain('Any halts on my names?');
  });

  it('says what is missing beside the field and sends nothing', async () => {
    await render(view({ items: [] }));
    for (const day of el.querySelectorAll<HTMLButtonElement>('.day[aria-pressed="true"]')) {
      day.click();
    }
    submit();
    expect(el.textContent).toContain('Type the question to ask.');
    expect(el.textContent).toContain('Pick at least one day.');
    http.expectNone((r) => r.method === 'POST');
  });

  it('shows when a task runs, its condition and how the last run ended', async () => {
    await render(view());
    expect(el.textContent).toContain('15 min before New York (NYSE) closes');
    expect(el.textContent).toContain('Tells you only when: there is one');
    expect(el.querySelector('.last a')!.getAttribute('href')).toBe('/assistant/cnv_1');
  });

  it('still lists the tasks when the portfolios cannot be read', async () => {
    fixture = TestBed.createComponent(AssistantTasksPage);
    fixture.detectChanges();
    (await nextRequest(http, API)).flush(view({ items: [{ ...TASK, portfolioId: 'pf_1' }] }));
    (await nextRequest(http, '/api/portfolios')).flush(
      { title: 'Error', status: 500, detail: 'It broke.' },
      { status: 500, statusText: 'Server Error' },
    );
    await settle();
    (await nextRequest(http, '/api/assistant/briefings/prefs')).flush({
      available: true,
      pre_open: false,
      post_close: false,
    });
    await settle();
    el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('.task')!.textContent).toContain('Any halts on my names?');
  });

  it('keeps a task off that was turned off while its form was open', async () => {
    await render(view());
    button('Change').click();
    fixture.detectChanges();
    el.querySelector<HTMLButtonElement>('.task [role="switch"]')!.click();
    const off = await nextRequest(http, `${API}/tsk_1`, 'PUT');
    expect(off.request.body.enabled).toBe(false);
    off.flush({ ...TASK, enabled: false });
    await tick();
    (await nextRequest(http, API)).flush(view({ items: [{ ...TASK, enabled: false }] }));
    await settle();
    submit();
    const save = await nextRequest(http, `${API}/tsk_1`, 'PUT');
    expect(save.request.body.enabled).toBe(false);
    save.flush({ ...TASK, enabled: false });
    await tick();
    (await nextRequest(http, API)).flush(view());
  });

  it('changes a task with all it had', async () => {
    await render(view());
    button('Change').click();
    fixture.detectChanges();
    type('#task-minutes', '20');
    submit();
    const req = await nextRequest(http, `${API}/tsk_1`, 'PUT');
    expect(req.request.body).toMatchObject({
      question: TASK.question,
      condition: TASK.condition,
      schedule: { type: 'session', calendar: 'XNYS', anchor: 'close', offsetMinutes: -20 },
    });
    req.flush(TASK);
    await tick();
    (await nextRequest(http, API)).flush(view());
    await settle();
    expect(el.textContent).toContain('New task');
  });

  it('lets a task on a closed portfolio move to an open one', async () => {
    const books = [
      { id: 'pf_a', name: 'Growth', status: 'active' },
      { id: 'pf_b', name: 'Income', status: 'paused' },
      { id: 'pf_old', name: 'Old', status: 'archived' },
    ];
    await render(view({ items: [{ ...TASK, portfolioId: 'pf_old' }] }), books);
    const offered = [...el.querySelectorAll('#task-portfolio option')].map((o) => o.textContent);
    expect(offered).toEqual(['All my portfolios', 'Growth', 'Income']);
    button('Change').click();
    fixture.detectChanges();
    submit();
    const req = await nextRequest(http, `${API}/tsk_1`, 'PUT');
    expect(req.request.body.portfolioId).toBeNull();
    req.flush(TASK);
    await tick();
    (await nextRequest(http, API)).flush(view());
    await settle();
  });

  it('pauses all with one switch', async () => {
    await render(view());
    el.querySelector<HTMLButtonElement>('.section-head [role="switch"]')!.click();
    const req = await nextRequest(http, `${API}/pause`, 'PUT');
    expect(req.request.body).toEqual({ paused: true });
    req.flush(view({ paused: true }));
    await settle();
    expect(el.textContent).toContain('All your tasks and briefings are paused.');
  });

  it('asks before it deletes', async () => {
    await render(view());
    button('Delete').click();
    fixture.detectChanges();
    http.expectNone((r) => r.method === 'DELETE');
    el.querySelector<HTMLButtonElement>('.confirm .btn-danger')!.click();
    (await nextRequest(http, `${API}/tsk_1`, 'DELETE')).flush(null);
    await tick();
    (await nextRequest(http, API)).flush(view({ items: [] }));
    await settle();
    expect(el.textContent).toContain('No tasks yet');
  });

  it('opens the chat of a run started now', async () => {
    await render(view());
    button('Run now').click();
    (await nextRequest(http, `${API}/tsk_1/run`, 'POST')).flush({ conversationId: 'cnv_9' });
    await settle();
    expect(TestBed.inject(Router).navigate).toHaveBeenCalledWith(['/assistant', 'cnv_9']);
  });

  it('takes no new task at the limit', async () => {
    await render(view({ limit: 1 }));
    expect(el.textContent).toContain('You have the most tasks one person can have.');
    expect(button('Save task').disabled).toBe(true);
  });
});

describe('task words', () => {
  it('says when in a few words', () => {
    const daily = { type: 'daily', at: '08:05:00', timezone: 'Asia/Tokyo' } as const;
    expect(whenText({ ...daily, weekdays: null })).toBe('Every day at 08:05 (Asia/Tokyo)');
    expect(whenText({ ...daily, weekdays: [0, 1, 2, 3, 4] })).toContain('Monday to Friday');
    expect(whenText({ type: 'session', calendar: 'ASEX', anchor: 'open', offsetMinutes: 0 })).toBe(
      'When Athens opens',
    );
  });

  it('tells a silent run from a failed one, and why it failed', () => {
    const quiet: TaskRunView = { ...RUN, status: 'quiet', reason: 'same' };
    expect(runText(quiet)).toContain('nothing new');
    expect(reasonText(quiet)).toBeNull();
    const missed: TaskRunView = { ...RUN, status: 'missed', reason: 'app_off' };
    expect(runText(missed)).toContain('did not run');
    expect(reasonText(missed)).toBe('Stonks was off at that time.');
  });

  it('lists the busiest exchange first and keeps one it cannot name', () => {
    expect(marketOptions(['XXXX', 'ASEX', 'XNYS']).map((m) => m.value)).toEqual([
      'XNYS',
      'ASEX',
      'XXXX',
    ]);
  });
});
