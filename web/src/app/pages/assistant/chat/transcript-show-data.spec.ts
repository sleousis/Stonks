import { TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { provideRouter } from '@angular/router';

import { provideFakeChart } from '../../../../testing/fake-chart';
import { ANNOUNCER, STATUS_PORT } from '../contracts';
import { ChatSession } from './chat-session';
import { type ToolRow, newMessage } from './chat-state';
import { MessageAnswer } from './message-answer';
import { fakeSession, fakeStatus } from './testing';
import { Transcript } from './transcript';

const T = Date.UTC(2026, 11, 14, 13, 2);

function row(id: string, name: string): ToolRow {
  return {
    id,
    name,
    args: '{}',
    result: '{"ok":true}',
    meta: null,
    startedAt: T,
    endedAt: T + 500,
    widgets: [],
    orderIds: [],
  };
}

/** An older answer with its tool cards folded away, as a history turn loads. */
function setup(rows: readonly ToolRow[]) {
  const session = fakeSession({
    messages: [
      newMessage({
        key: 'm:2',
        role: 'assistant',
        id: 2,
        createdAt: T,
        parts: [
          { kind: 'tools', ids: rows.map((r) => r.id) },
          { kind: 'text', messageId: 2, text: 'AAPL closed at 251.37.', streaming: false },
        ],
      }),
    ],
    tools: Object.fromEntries(rows.map((r) => [r.id, r])),
  });
  TestBed.configureTestingModule({
    providers: [
      provideRouter([]),
      provideFakeChart(),
      { provide: ChatSession, useValue: session },
      { provide: STATUS_PORT, useValue: fakeStatus() },
      { provide: ANNOUNCER, useValue: { announce: () => undefined } },
    ],
  });
  const f = TestBed.createComponent(Transcript);
  document.body.appendChild(f.nativeElement as HTMLElement);
  f.detectChanges();
  const answer = f.debugElement.query(By.directive(MessageAnswer))
    .componentInstance as MessageAnswer;
  const head = (id: string) =>
    (f.nativeElement as HTMLElement).querySelector<HTMLElement>(`button[data-tool-call="${id}"]`);
  return { f, answer, head };
}

describe('Show data on a figure (CHAT-GRND-1)', () => {
  const real = Element.prototype.scrollIntoView;
  beforeEach(() => (Element.prototype.scrollIntoView = () => undefined));
  afterEach(() => (Element.prototype.scrollIntoView = real));

  it.each([
    ['the only card', [row('c1', 'get_bars')], 'c1'],
    ['a card of a folded group', [row('c1', 'get_bars'), row('c2', 'get_portfolio')], 'c2'],
    [
      'a card of a folded run of the same tool',
      [row('c1', 'get_bars'), row('c2', 'get_bars'), row('c3', 'get_portfolio')],
      'c2',
    ],
  ])('opens %s and puts the focus on it', async (_, rows, id) => {
    const { f, answer, head } = setup(rows);
    answer.showStep.emit(id);
    await f.whenStable();
    expect(head(id)?.getAttribute('aria-expanded')).toBe('true');
    expect(document.activeElement).toBe(head(id));
    answer.showStep.emit(id); // a second press never closes it
    await f.whenStable();
    expect(head(id)?.getAttribute('aria-expanded')).toBe('true');
  });
});
