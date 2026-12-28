import { TestBed } from '@angular/core/testing';
import { signal } from '@angular/core';

import { SessionService } from '../../../core/auth/session.service';
import { DRAFT_DEBOUNCE_MS, DraftStore } from './draft-store';

describe('DraftStore', () => {
  let store: DraftStore;
  let me: ReturnType<typeof signal<{ user_id: string } | null>>;
  beforeEach(() => {
    localStorage.clear();
    vi.useFakeTimers();
    me = signal<{ user_id: string } | null>({ user_id: 'u1' });
    TestBed.configureTestingModule({
      providers: [{ provide: SessionService, useValue: { me } }],
    });
    store = TestBed.inject(DraftStore);
  });
  afterEach(() => vi.useRealTimers());

  it('CHAT-CONV-4: each chat keeps its own draft text and chips under the user', () => {
    store.saveNow('cnv_a', { text: 'alpha', attachmentIds: ['att_1'] });
    store.saveNow('cnv_b', { text: 'beta', attachmentIds: [] });
    expect(store.load('cnv_a')).toEqual({ text: 'alpha', attachmentIds: ['att_1'] });
    expect(store.load('cnv_b').text).toBe('beta');
    expect(localStorage.getItem('stonks.assistant.draft.u1.cnv_a')).toContain('alpha');
  });

  it('CHAT-CONV-4: saves are debounced 300 ms and survive a reload', () => {
    store.save('new', { text: 'h', attachmentIds: [] });
    store.save('new', { text: 'hello', attachmentIds: [] });
    expect(localStorage.getItem('stonks.assistant.draft.u1.new')).toBeNull();
    vi.advanceTimersByTime(DRAFT_DEBOUNCE_MS);
    const fresh = TestBed.runInInjectionContext(() => new DraftStore());
    expect(fresh.load('new').text).toBe('hello');
  });

  it('CHAT-CONV-4: a new chat carries its draft to its id, and clearing removes it', () => {
    store.saveNow('new', { text: 'carry', attachmentIds: [] });
    store.move('new', 'cnv_9');
    expect(store.load('new').text).toBe('');
    expect(store.load('cnv_9').text).toBe('carry');
    store.clear('cnv_9');
    expect(localStorage.getItem('stonks.assistant.draft.u1.cnv_9')).toBeNull();
  });

  it('CHAT-CONV-4: an unsent message goes above what is typed there, even just now', () => {
    store.save('cnv_a', { text: 'typing', attachmentIds: ['att_1'] });
    store.giveBack('cnv_a', { text: 'unsent', attachmentIds: ['att_2', 'att_1'] });
    vi.advanceTimersByTime(DRAFT_DEBOUNCE_MS);
    expect(store.load('cnv_a')).toEqual({
      text: 'unsent\n\ntyping',
      attachmentIds: ['att_2', 'att_1'],
    });
  });

  it('CHAT-CONV-24: waiting messages are kept per person, and not before Stonks says who', () => {
    expect(store.heldKey()).toBe('stonks.assistant.held.u1');
    me.set(null);
    expect(store.heldKey()).toBeNull();
  });

  it('CHAT-CONV-4: broken storage never breaks typing', () => {
    localStorage.setItem('stonks.assistant.draft.u1.x', '{not json');
    expect(store.load('x')).toEqual({ text: '', attachmentIds: [] });
    const spy = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('full');
    });
    expect(() => store.saveNow('x', { text: 'a', attachmentIds: [] })).not.toThrow();
    spy.mockRestore();
  });
});
