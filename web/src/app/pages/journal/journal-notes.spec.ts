import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import type { SubjectNoteView } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { nextRequest, tick } from '../../../testing/http';
import { JournalNotes, notePlainText, noteSubjects } from './journal-notes';

function note(over: Partial<SubjectNoteView> = {}): SubjectNoteView {
  return {
    id: 'jnote_0000000000000001',
    subject_kind: 'ticker',
    subject: 'AAPL.US',
    subject_name: 'AAPL.US',
    body: 'AAPL.US closed at **190**.',
    sources: [{ tool: 'get_prices', key: 'AAPL.US close', as_of: '2026-12-10T00:00:00Z' }],
    as_of: '2026-12-10T00:00:00Z',
    conversation_id: 'conv_1',
    message_id: 7,
    created_at: '2026-12-10T09:00:00Z',
    ...over,
  };
}

function page(items: SubjectNoteView[]) {
  return { items, total: items.length, limit: 500, offset: 0 };
}

const PLAYBOOK = note({
  id: 'jnote_0000000000000002',
  subject_kind: 'playbook',
  subject: 'pbk_1',
  subject_name: 'Breakouts',
  body: 'Wait for volume.',
  sources: [],
  as_of: null,
  conversation_id: null,
  message_id: null,
});

/** Notes saved from the assistant, in the journal (CHAT-MSG-10). */
describe('notePlainText', () => {
  it('keeps the words and drops the markdown marks', () => {
    const md = [
      '## Apple',
      '',
      'AAPL.US closed at **190**, see [the chart](https://x.example/c).',
      '- up `2%` on _volume_',
      '```python',
      'print(1)',
      '```',
    ].join('\n');
    expect(notePlainText(md)).toBe(
      ['Apple', '', 'AAPL.US closed at 190, see the chart.', '• up 2% on volume', 'print(1)'].join(
        '\n',
      ),
    );
  });
});

describe('JournalNotes', () => {
  let http: HttpTestingController;
  let el: HTMLElement;

  function setup(canWrite = true): ComponentFixture<JournalNotes> {
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        {
          provide: SessionService,
          useValue: {
            me: signal(null),
            status: signal('signed-in'),
            can: () => canWrite,
            whyNot: () => null,
            csrfToken: () => null,
          },
        },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(JournalNotes);
    el = fixture.nativeElement;
    fixture.detectChanges();
    return fixture;
  }

  async function settle(fixture: ComponentFixture<unknown>): Promise<void> {
    for (let i = 0; i < 4; i++) {
      await tick(5);
      fixture.detectChanges();
    }
  }

  function button(text: string): HTMLButtonElement | undefined {
    return Array.from(el.querySelectorAll('button')).find((b) => b.textContent?.trim() === text);
  }

  it('groups subjects with the most notes first', () => {
    const subjects = noteSubjects([note(), note({ id: 'b' }), PLAYBOOK]);
    expect(subjects).toEqual([
      { key: 'ticker:AAPL.US', label: 'AAPL.US', count: 2 },
      { key: 'playbook:pbk_1', label: 'Breakouts', count: 1 },
    ]);
  });

  it('shows each note with its data time, its sources and the way back to the chat', async () => {
    const fixture = setup();
    (await nextRequest(http, '/api/journal/notes')).flush(page([note(), PLAYBOOK]));
    await settle(fixture);
    const items = el.querySelectorAll('.jn-list > li');
    expect(items.length).toBe(2);
    // Plain words: the chat's markdown bundle stays with the chat (CHAT-PERF-11).
    expect(items[0].querySelector('.jn-body')?.textContent).toContain('closed at 190');
    expect(items[0].querySelector('.jn-body')?.textContent).not.toContain('**');
    expect(items[0].textContent).toContain('Data as of');
    expect(items[0].textContent).toContain('AAPL.US close');
    expect(items[0].querySelector('a')?.getAttribute('href')).toBe('/assistant/conv_1?m=7');
    expect(items[1].textContent).toContain('Breakouts');
    expect(items[1].querySelector('a')).toBeNull();
  });

  it('filters by ticker or playbook', async () => {
    const fixture = setup();
    (await nextRequest(http, '/api/journal/notes')).flush(page([note(), PLAYBOOK]));
    await settle(fixture);
    const select = el.querySelector<HTMLSelectElement>('#jn-subject')!;
    select.value = 'playbook:pbk_1';
    select.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    expect(el.querySelectorAll('.jn-list > li').length).toBe(1);
    expect(el.querySelector('.jn-list')?.textContent).toContain('Wait for volume.');
  });

  it('asks once more before a note is deleted', async () => {
    const fixture = setup();
    (await nextRequest(http, '/api/journal/notes')).flush(page([note()]));
    await settle(fixture);
    button('Delete')!.click();
    fixture.detectChanges();
    button('Keep')!.click();
    fixture.detectChanges();
    expect(button('Delete for good')).toBeUndefined();
    button('Delete')!.click();
    fixture.detectChanges();
    button('Delete for good')!.click();
    const del = await nextRequest(http, '/api/journal/notes/jnote_0000000000000001', 'DELETE');
    del.flush(null, { status: 204, statusText: 'No Content' });
    await settle(fixture);
    (await nextRequest(http, '/api/journal/notes')).flush(page([]));
    await settle(fixture);
    expect(el.textContent).toContain('No notes yet');
  });

  it('a viewer reads notes without Delete', async () => {
    const fixture = setup(false);
    (await nextRequest(http, '/api/journal/notes')).flush(page([note()]));
    await settle(fixture);
    expect(button('Delete')).toBeUndefined();
  });
});
