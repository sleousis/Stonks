import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { EngineControlView, EngineEventView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { nextRequest, tick } from '../../../testing/http';
import { EngineControlPanel } from './engine-control-panel';

function control(over: Partial<EngineControlView> = {}): EngineControlView {
  return {
    enabled: true,
    running: false,
    books: 1,
    latest_run: {
      id: 'eng_1',
      session_date: '2026-12-10',
      mode: 'live',
      status: 'stopped',
      started_at: '2026-12-10T14:15:00+00:00',
      finished_at: '2026-12-10T21:10:00+00:00',
      error: null,
    },
    recent_crashes: 0,
    crash_limit: 3,
    crash_window_minutes: 10,
    crash_limit_reached: false,
    ...over,
  };
}

function event(over: Partial<EngineEventView> = {}): EngineEventView {
  return {
    id: 1,
    at: '2026-12-10T14:15:00+00:00',
    kind: 'start',
    actor: 'user:ada',
    reason: 'morning open',
    run_id: 'eng_1',
    book_id: null,
    portfolio_id: null,
    details: {},
    ...over,
  };
}

/** REQ-ADV-PROC-7, REQ-ADV-IMON-12: an admin starts and stops the engine and reads its history. */
describe('EngineControlPanel', () => {
  let fixture: ComponentFixture<EngineControlPanel>;
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  async function flushLoad(view: EngineControlView, items: EngineEventView[], next?: number) {
    (await nextRequest(http, '/api/stream/engine')).flush(view);
    (await nextRequest(http, '/api/stream/engine/history')).flush({
      items,
      next_before_id: next ?? null,
    });
    await tick();
    fixture.detectChanges();
  }

  async function render(
    view: EngineControlView,
    items: EngineEventView[] = [event()],
    next?: number,
  ): Promise<HTMLElement> {
    fixture = TestBed.createComponent(EngineControlPanel);
    fixture.detectChanges();
    await flushLoad(view, items, next);
    return fixture.nativeElement as HTMLElement;
  }

  function button(root: Element, text: string) {
    return [...root.querySelectorAll('button')].find((b) => b.textContent?.trim() === text)!;
  }

  it('shows the switch, the process and the history with who and why', async () => {
    const el = await render(control(), [
      event({ id: 2, kind: 'flatten', actor: 'service:engine', book_id: 'bars', reason: 'close' }),
      event(),
    ]);
    expect(el.querySelector('.process')!.textContent).toContain('Not running');
    expect(el.textContent).toContain('0 / 3');
    const rows = el.querySelectorAll('.event');
    expect(rows).toHaveLength(2);
    expect(rows[0].textContent).toContain('Flattened');
    expect(rows[0].textContent).toContain('bars');
    expect(rows[1].textContent).toContain('Started');
    expect(rows[1].textContent).toContain('user:ada');
    expect(rows[1].textContent).toContain('morning open');
    expect(button(el, 'Stop engine').disabled).toBe(true);
  });

  it('starts the engine with a reason', async () => {
    const el = await render(control());
    button(el, 'Start engine').click();
    fixture.detectChanges();
    const form = el.querySelector<HTMLFormElement>('#engine-control-form')!;
    const submit = button(form, 'Start engine');
    expect(submit.disabled).toBe(true);
    const reason = el.querySelector<HTMLTextAreaElement>('#engine-control-reason')!;
    reason.value = 'late open';
    reason.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    expect(submit.disabled).toBe(false);
    form.dispatchEvent(new Event('submit'));
    const req = await nextRequest(http, '/api/stream/engine/start', 'POST');
    expect(req.request.body).toEqual({ reason: 'late open' });
    req.flush(control({ running: true }));
    await flushLoad(control({ running: true }), [
      event({ id: 3, kind: 'start_request', reason: 'late open' }),
    ]);
    expect(el.querySelector('#engine-control-form')).toBeNull();
    expect(el.querySelector('.process')!.textContent).toContain('Running');
    expect(el.textContent).toContain('Start asked');
  });

  it('stops a running engine with a reason', async () => {
    const el = await render(control({ running: true }));
    expect(button(el, 'Start engine').disabled).toBe(true);
    button(el, 'Stop engine').click();
    fixture.detectChanges();
    const reason = el.querySelector<HTMLTextAreaElement>('#engine-control-reason')!;
    reason.value = 'broker outage';
    reason.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    el.querySelector<HTMLFormElement>('#engine-control-form')!.dispatchEvent(new Event('submit'));
    const req = await nextRequest(http, '/api/stream/engine/stop', 'POST');
    expect(req.request.body).toEqual({ reason: 'broker outage' });
    req.flush(control());
    await flushLoad(control(), []);
    expect(el.textContent).toContain('No engine events yet.');
  });

  it('locks Start after the crash limit and says why', async () => {
    const el = await render(control({ recent_crashes: 3, crash_limit_reached: true }));
    expect(button(el, 'Start engine').disabled).toBe(true);
    expect(el.querySelector('.banner')!.textContent).toContain('crashed too often');
  });

  it('pages to older history rows', async () => {
    const el = await render(control(), [event({ id: 9 })], 9);
    button(el, 'Show older').click();
    const req = await nextRequest(http, '/api/stream/engine/history');
    expect(req.request.urlWithParams).toContain('before_id=9');
    req.flush({ items: [event({ id: 4, kind: 'crash', reason: 'gone' })], next_before_id: null });
    await tick();
    fixture.detectChanges();
    expect(el.querySelectorAll('.event')).toHaveLength(2);
    expect(button(el, 'Show older')).toBeUndefined();
  });

  it('shows an error with a retry when it does not load', async () => {
    fixture = TestBed.createComponent(EngineControlPanel);
    fixture.detectChanges();
    (await nextRequest(http, '/api/stream/engine')).flush(
      { detail: 'boom' },
      { status: 500, statusText: 'Server Error' },
    );
    (await nextRequest(http, '/api/stream/engine/history')).flush({ items: [] });
    await tick();
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Could not load the engine control');
  });
});
