import { TestBed } from '@angular/core/testing';

import type { ToolRow } from '../chat-state';
import { COPY } from '../copy';
import { ToolRowView, fallbackLabel, reasonLine, toolStatus } from './tool-row';
import { ToolGroup, groupSummary } from './tool-group';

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

function mount(r: ToolRow, running = true) {
  const f = TestBed.createComponent(ToolRowView);
  f.componentRef.setInput('row', r);
  f.componentRef.setInput('turnRunning', running);
  f.detectChanges();
  return f;
}

describe('tool row', () => {
  it('CHAT-TOOL-1: a card shows a friendly label, a status word and a badge', () => {
    const f = mount(
      row({
        result: '{}',
        endedAt: 1200,
        meta: {
          toolCallId: 'tc_1',
          tool: 'get_prices',
          label: 'Get prices for AAPL.US',
          badge: 'reads',
          status: 'done',
          durationMs: 1200,
          external: false,
        } as never,
      }),
    );
    const el = f.nativeElement as HTMLElement;
    expect(el.querySelector('.label')?.textContent).toBe('Get prices for AAPL.US');
    expect(el.querySelector('.word')?.textContent).toBe('Done');
    expect(el.querySelector('.badge')?.textContent).toBe(COPY['C-TOOL-1']);
    expect(el.querySelector('.dur')?.textContent).toBe('1.2 s');
    expect(fallbackLabel('get_prices')).toBe('Get prices');
    expect(toolStatus(row())).toBe('running');
  });

  it('CHAT-TOOL-2: a running card has Stop, which stops the turn', () => {
    const f = mount(row());
    const spy = vi.fn();
    f.componentInstance.stop.subscribe(spy);
    const stop = f.nativeElement.querySelector('.stop') as HTMLButtonElement;
    expect(stop.getAttribute('aria-label')).toBe('Stop the answer');
    stop.click();
    expect(spy).toHaveBeenCalled();
    expect(mount(row(), false).nativeElement.querySelector('.stop')).toBeNull();
  });

  it('CHAT-TOOL-3: raw JSON shows only in Details, pretty-printed', () => {
    const f = mount(row({ result: '{"close":189.5}' }), false);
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
      false,
    );
    f.componentRef.setInput('fetchFull', async () => '{"a":1,"b":2}');
    (f.nativeElement.querySelector('.head') as HTMLButtonElement).click();
    f.detectChanges();
    expect(f.nativeElement.querySelector('.trim')?.textContent).toContain('8,000');
    await f.componentInstance.loadAll();
    f.detectChanges();
    expect(f.nativeElement.querySelector('.details')?.textContent).toContain('"b": 2');
  });

  it('CHAT-TOOL-5: a call that changes data carries the Changes data badge', () => {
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

  it('CHAT-TOOL: failed, timed out and not-run rows say why in a line, not a tooltip', () => {
    expect(
      reasonLine(row({ meta: { status: 'timed_out', durationMs: 30000 } as never })),
    ).toContain('30');
    expect(reasonLine(row({ meta: { status: 'not_run', reason: 'moved_on' } as never }))).toBe(
      COPY['C-TOOL-22'],
    );
    expect(reasonLine(row({ meta: { status: 'failed', reason: 'no data' } as never }))).toContain(
      'no data',
    );
  });

  it('CHAT-PHONE-7: rows are one line until tapped and fold into a summary after the turn', () => {
    const rows = [
      row({ id: 'a', result: '{}', endedAt: 1000 }),
      row({
        id: 'b',
        result: '{}',
        endedAt: 2000,
        meta: {
          status: 'done',
          change: { summary: 'Created watchlist Semis', undo: false },
        } as never,
      }),
    ];
    const f = TestBed.createComponent(ToolGroup);
    f.componentRef.setInput('rows', rows);
    f.componentRef.setInput('running', false);
    f.detectChanges();
    const el = f.nativeElement as HTMLElement;
    expect(el.querySelectorAll('app-tool-row').length).toBe(0);
    expect(el.querySelector('.summary')?.textContent).toContain(groupSummary(rows));
    expect(el.querySelector('.change')?.textContent).toContain('Created watchlist Semis');
    (el.querySelector('.summary') as HTMLButtonElement).click();
    f.detectChanges();
    expect(el.querySelectorAll('app-tool-row').length).toBe(2);
  });
});
