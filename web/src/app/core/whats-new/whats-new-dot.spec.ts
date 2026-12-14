import { DestroyRef } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { WhatsNewService } from '../../api/whats-new.service';
import { tick } from '../../../testing/http';
import { WHATS_NEW_POLL_MS, WhatsNewDot } from './whats-new-dot';

describe('WhatsNewDot (REQ-UX-NEWS-4)', () => {
  const api = { unseen: vi.fn(), markSeen: vi.fn() };
  let dot: WhatsNewDot;

  beforeEach(() => {
    api.unseen.mockReset().mockResolvedValue(3);
    api.markSeen.mockReset().mockResolvedValue(0);
    TestBed.configureTestingModule({
      providers: [
        { provide: WhatsNewService, useValue: api },
        { provide: WHATS_NEW_POLL_MS, useValue: 0 },
      ],
    });
    dot = TestBed.inject(WhatsNewDot);
  });

  it('shows while there are unseen notes and reads again when the tab comes back', async () => {
    expect(dot.show()).toBe(false);
    dot.watch(TestBed.inject(DestroyRef));
    await tick();
    expect(dot.show()).toBe(true);
    api.unseen.mockResolvedValue(0); // read on the phone meanwhile
    document.dispatchEvent(new Event('visibilitychange'));
    await tick();
    expect(dot.show()).toBe(false);
  });

  it('clears at once when the page shows the notes', async () => {
    await dot.refresh();
    const saving = dot.markSeen(['a', 'b']);
    expect(dot.show()).toBe(false);
    await saving;
    expect(api.markSeen).toHaveBeenCalledWith(['a', 'b']);
    expect(dot.show()).toBe(false);
  });

  it('keeps the dot for a note that arrived while the page was open', async () => {
    api.markSeen.mockResolvedValue(1);
    await dot.markSeen(['a']);
    expect(dot.show()).toBe(true);
  });

  it('an earlier read that answers late never brings the dot back', async () => {
    let answer: (n: number) => void = () => undefined;
    api.unseen.mockReturnValue(new Promise<number>((r) => (answer = r)));
    const slow = dot.refresh();
    await dot.markSeen(['a']);
    answer(3);
    await slow;
    expect(dot.show()).toBe(false);
  });

  it('stays quiet when a read or a save fails', async () => {
    await dot.refresh();
    api.unseen.mockRejectedValue(new Error('offline'));
    await expect(dot.refresh()).resolves.toBeUndefined();
    expect(dot.show()).toBe(true);
    api.markSeen.mockRejectedValue(new Error('offline'));
    await expect(dot.markSeen(['a'])).resolves.toBeUndefined();
  });

  it('clears without saving when every note was already seen on another device', async () => {
    await dot.refresh();
    expect(dot.show()).toBe(true);
    await dot.markSeen([]); // the page's list said so, read after the dot
    expect(dot.show()).toBe(false);
    expect(api.markSeen).not.toHaveBeenCalled();
  });
});
