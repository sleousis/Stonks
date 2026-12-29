import { TestBed } from '@angular/core/testing';

import type { ToolRow } from '../chat-state';
import { COPY } from '../copy';
import { LiveClock } from '../live-clock';
import { ViewPrefs } from '../view-prefs';
import { ToolRowView, fallbackLabel, reasonLine, resultLine, toolStatus } from './tool-row';
import { ToolGroup, groupSummary, toolSegments } from './tool-group';

function row(partial: Partial<ToolRow> = {}): ToolRow {
  return {
    id: 'tc_1',
    name: 'get_prices',
    args: '{"ticker":"AAPL.US"}',
    result: null,
    meta: null,
    startedAt: 0,
    endedAt: null,
    widgets: [],
    orderIds: [],
    ...partial,
  };
}

function mount(r: ToolRow) {
  const f = TestBed.createComponent(ToolRowView);
  f.componentRef.setInput('row', r);
  f.detectChanges();
  return f;
}

describe('tool row', () => {
  beforeEach(() => localStorage.clear());

  it('CHAT-TOOL-1: a row shows the label, the arguments in short and the duration, no Reads tag', () => {
    const f = mount(
      row({
        result: '{}',
        endedAt: 1200,
        meta: {
          toolCallId: 'tc_1',
          tool: 'get_prices',
          label: 'Get prices',
          badge: 'reads',
          status: 'done',
          durationMs: 1200,
          external: false,
          argsSummary: 'AAPL.US · 1y daily',
          resultSummary: '252 rows',
        } as never,
      }),
    );
    const el = f.nativeElement as HTMLElement;
    expect(el.querySelector('.label')?.textContent).toBe('Get prices');
    expect(el.querySelector('.args')?.textContent).toBe('AAPL.US · 1y daily');
    expect(el.querySelector('.badge')).toBeNull();
    expect(el.textContent).not.toContain(COPY['C-TOOL-1']);
    expect(el.querySelector('.dur')?.textContent).toBe('1.2 s');
    expect(el.querySelector('.result .rtext')?.textContent).toBe('252 rows');
    // The head already shows the duration; the result line does not repeat it.
    expect(el.querySelector('.result .rdur')).toBeNull();
    expect(el.querySelector('.head')?.getAttribute('data-status')).toBe('done');
    expect(fallbackLabel('get_prices')).toBe('Get prices');
    expect(toolStatus(row())).toBe('running');
  });

  it('F10: a running row has no Stop button; its line says the progress or Running', () => {
    const f = mount(row({ startedAt: 1000 }));
    const el = f.nativeElement as HTMLElement;
    expect(el.querySelector('.stop')).toBeNull();
    expect(Array.from(el.querySelectorAll('button')).map((b) => b.className)).toEqual(['head']);
    expect(el.querySelector('.result .rtext')?.textContent).toBe(COPY['C-TOOL-23']);
    expect(resultLine(row({ progress: { message: 'Trial 3 of 20', pct: 15 } }), 'running')).toBe(
      'Trial 3 of 20 · 15%',
    );
  });

  it('CHAT-PERF: a running row reads the ticker, a finished one does not', () => {
    const clock = TestBed.inject(LiveClock);
    clock.second.set(10_000);
    const live = mount(row({ startedAt: 4000 }));
    expect(live.nativeElement.querySelector('.dur').textContent).toBe('6.0 s');
    clock.second.set(16_000);
    live.detectChanges();
    expect(live.nativeElement.querySelector('.dur').textContent).toBe('12 s');
    const done = mount(row({ result: '{}', startedAt: 0, endedAt: 800 }));
    const before = done.nativeElement.innerHTML;
    clock.second.set(99_000);
    done.detectChanges();
    expect(done.nativeElement.innerHTML).toBe(before);
  });

  it('verbose opens every row', () => {
    const f = mount(row({ result: '{"close":1}' }));
    TestBed.inject(ViewPrefs).toggleVerbose();
    f.detectChanges();
    expect(f.nativeElement.querySelector('.head').getAttribute('aria-expanded')).toBe('true');
  });

  it('CHAT-TOOL-3: raw JSON shows only in Details, pretty-printed', () => {
    const f = mount(row({ result: '{"close":189.5}' }));
    const el = f.nativeElement as HTMLElement;
    expect(el.textContent).not.toContain('"close"');
    const head = el.querySelector('.head') as HTMLButtonElement;
    expect(head.getAttribute('aria-expanded')).toBe('false');
    head.click();
    f.detectChanges();
    expect(head.getAttribute('aria-expanded')).toBe('true');
    expect(el.querySelector('.details')?.textContent).toContain('"close": 189.5');
  });

  it('CHAT-TOOL-4: a trimmed result says so and loads the full result', async () => {
    const f = mount(
      row({
        result: '{"a":1}',
        meta: {
          toolCallId: 'tc_1',
          tool: 'x',
          label: 'X',
          badge: 'reads',
          status: 'done',
          trimmed: { shownChars: 8000, totalChars: 20000 },
        } as never,
      }),
    );
    f.componentRef.setInput('fetchFull', async () => '{"a":1,"b":2}');
    (f.nativeElement.querySelector('.head') as HTMLButtonElement).click();
    f.detectChanges();
    expect(f.nativeElement.querySelector('.trim')?.textContent).toContain('8,000');
    await f.componentInstance.loadAll();
    f.detectChanges();
    expect(f.nativeElement.querySelector('.details')?.textContent).toContain('"b": 2');
  });

  it('CHAT-TOOL-5: a call that changes data carries the Changes data tag', () => {
    const f = mount(
      row({
        meta: {
          toolCallId: 'tc_1',
          tool: 'x',
          label: 'Create watchlist',
          badge: 'changes',
          status: 'done',
        } as never,
      }),
    );
    expect(f.nativeElement.querySelector('.badge')?.textContent).toBe(COPY['C-TOOL-2']);
  });

  it('CHAT-TOOL-9: a research write that ran shows Done with Undo, then Undone', () => {
    const meta = {
      toolCallId: 'tc_1',
      tool: 'create_price_alert',
      label: 'Create a price alert',
      badge: 'changes',
      status: 'done',
      change: { summary: 'Created price alert for AAPL.US', undo: true },
    };
    const f = mount(row({ result: '{}', endedAt: 10, meta: meta as never }));
    const el = f.nativeElement as HTMLElement;
    expect(el.querySelector('.head')?.getAttribute('data-status')).toBe('done');
    const undo = vi.fn();
    f.componentInstance.undo.subscribe(undo);
    const button = Array.from(el.querySelectorAll('.change button')).find(
      (b) => b.textContent?.trim() === 'Undo',
    ) as HTMLButtonElement;
    button.click();
    expect(undo).toHaveBeenCalledWith('tc_1');
    const undone = mount(
      row({
        result: '{}',
        endedAt: 10,
        meta: { ...meta, change: { ...meta.change, undo: false, undone: true } } as never,
      }),
    );
    const el2 = undone.nativeElement as HTMLElement;
    expect(el2.querySelector('.change button')).toBeNull();
    expect(el2.querySelector('.change .undone')?.textContent).toBe(COPY['C-TOOL-26']);
  });

  it('CHAT-TOOL: failed, timed out and not-run rows say why in a line, not a tooltip', () => {
    expect(
      reasonLine(row({ meta: { status: 'timed_out', durationMs: 30000 } as never })),
    ).toContain('30');
    expect(reasonLine(row({ meta: { status: 'not_run', reason: 'moved_on' } as never }))).toBe(
      COPY['C-TOOL-22'],
    );
    // CHAT-FAIL-1: a call the turn had no time left for
    expect(reasonLine(row({ meta: { status: 'not_run', reason: 'out_of_time' } as never }))).toBe(
      'Not run: the time for this answer ran out',
    );
    // CHAT-SAFE-35: a ticker nobody gave
    expect(reasonLine(row({ meta: { status: 'not_run', reason: 'look_up_first' } as never }))).toBe(
      'Not run: the ticker has to be looked up first',
    );
    expect(reasonLine(row({ meta: { status: 'failed', reason: 'no data' } as never }))).toContain(
      'no data',
    );
  });

  function group(rows: ToolRow[], inputs: Record<string, unknown> = {}) {
    const f = TestBed.createComponent(ToolGroup);
    f.componentRef.setInput('rows', rows);
    f.componentRef.setInput('running', false);
    for (const [k, v] of Object.entries(inputs)) f.componentRef.setInput(k, v);
    f.detectChanges();
    return { f, el: f.nativeElement as HTMLElement };
  }

  const two = () => [
    row({ id: 'a', result: '{}', endedAt: 1000 }),
    row({
      id: 'b',
      name: 'create_watchlist',
      result: '{}',
      endedAt: 2000,
      meta: {
        status: 'done',
        change: { summary: 'Created watchlist Semis', undo: false },
      } as never,
    }),
  ];

  it('CHAT-PHONE-7: history rows load folded into a summary; changes stay visible', () => {
    const rows = two();
    const { f, el } = group(rows);
    expect(el.querySelectorAll('app-tool-row').length).toBe(0);
    expect(el.querySelector('.summary')?.textContent).toContain(groupSummary(rows));
    expect(el.querySelector('.change')?.textContent).toContain('Created watchlist Semis');
    (el.querySelector('.summary') as HTMLButtonElement).click();
    f.detectChanges();
    expect(el.querySelectorAll('app-tool-row').length).toBe(2);
    expect(el.querySelector('[role="list"]')).not.toBeNull();
  });

  it('F6: the watched turn does not fold when it ends; it folds when the next turn starts', () => {
    const { f, el } = group(two(), { watched: true });
    expect(el.querySelectorAll('app-tool-row').length).toBe(2);
    f.componentRef.setInput('watched', false);
    f.detectChanges();
    expect(el.querySelectorAll('app-tool-row').length).toBe(0);
  });

  it('F6: a group never folds while focus is inside it', () => {
    const { f, el } = group(two(), { watched: true });
    document.body.appendChild(el);
    (el.querySelector('app-tool-row button') as HTMLButtonElement).focus();
    f.detectChanges();
    f.componentRef.setInput('watched', false);
    f.detectChanges();
    expect(el.querySelectorAll('app-tool-row').length).toBe(2);
    el.remove();
  });

  it('spec 4.5: three calls of the same tool fold to "{label} {n} times"; a running one shows', () => {
    const done = (id: string) =>
      row({ id, result: '{}', endedAt: 500, meta: { label: 'Prices', status: 'done' } as never });
    const segs = toolSegments([done('a'), done('b'), done('c')]);
    expect(segs).toHaveLength(1);
    expect(segs[0].kind).toBe('same');
    expect(toolSegments([done('a'), done('b'), row({ id: 'c' })]).map((s) => s.kind)).toEqual([
      'one',
      'one',
      'one',
    ]);
    const { f, el } = group([done('a'), done('b'), done('c')], { watched: true });
    const sub = el.querySelector('.sub') as HTMLButtonElement;
    expect(sub.textContent).toContain(COPY['C-TOOL-25']('Prices', 3));
    expect(el.querySelectorAll('app-tool-row').length).toBe(0);
    sub.click();
    f.detectChanges();
    expect(el.querySelectorAll('app-tool-row').length).toBe(3);
  });
});
