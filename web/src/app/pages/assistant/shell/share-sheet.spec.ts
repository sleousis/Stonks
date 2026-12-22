import { TestBed } from '@angular/core/testing';

import { AssistantConversationsService } from '../../../api/assistant-conversations.service';
import { ShareSheet, shareLine } from './share-sheet';

describe('ShareSheet', () => {
  const MADE = {
    path: '/assistant/shared/tok12345',
    createdAt: '2026-12-22T09:00:00Z',
    showToolData: false,
    messages: 3,
  };

  function setup(api: Partial<AssistantConversationsService>) {
    TestBed.configureTestingModule({
      providers: [{ provide: AssistantConversationsService, useValue: api }],
    });
    const fixture = TestBed.createComponent(ShareSheet);
    fixture.componentRef.setInput('conversationId', 'c1');
    fixture.componentRef.setInput('open', true);
    return fixture;
  }

  it('CHAT-LIST-9: says when a link was made and whether tool details show', () => {
    expect(shareLine({ ...MADE, path: undefined })).toContain('3 messages, tool details hidden.');
    expect(shareLine({ ...MADE, showToolData: true, messages: 1 })).toContain(
      '1 message, with tool details.',
    );
  });

  it('CHAT-LIST-9: makes a link with tool details off by default and shows it once', async () => {
    const share = vi.fn().mockResolvedValue(MADE);
    const fixture = setup({ shareState: vi.fn().mockResolvedValue(null), share });
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.textContent).toContain('Make link');
    expect(el.textContent).not.toContain('Stop sharing');

    await fixture.componentInstance.make();
    fixture.detectChanges();
    expect(share).toHaveBeenCalledWith('c1', false);
    expect(el.querySelector('app-one-time-secret code')?.textContent).toBe(
      `${location.origin}/assistant/shared/tok12345`,
    );
    expect(el.textContent).toContain('Stop sharing');

    // Reopening shows the state, never the link again.
    await fixture.componentInstance.load();
    fixture.detectChanges();
    expect(el.querySelector('app-one-time-secret')).toBeNull();
  });

  it('CHAT-LIST-9: includes tool details when switched on, and Stop sharing closes the link', async () => {
    const share = vi.fn().mockResolvedValue({ ...MADE, showToolData: true });
    const unshare = vi.fn().mockResolvedValue(undefined);
    const fixture = setup({
      shareState: vi.fn().mockResolvedValue({ ...MADE, path: undefined }),
      share,
      unshare,
    });
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.textContent).toContain('Make a new link');
    el.querySelector<HTMLButtonElement>('[role="switch"]')!.click();
    await fixture.componentInstance.make();
    expect(share).toHaveBeenCalledWith('c1', true);

    await fixture.componentInstance.stop();
    fixture.detectChanges();
    expect(unshare).toHaveBeenCalledWith('c1');
    expect(fixture.componentInstance.share()).toBeNull();
    expect(el.querySelector('app-one-time-secret')).toBeNull();
  });

  it('CHAT-LIST-9: a slow answer about one chat never shows on the next', async () => {
    let first!: (v: unknown) => void;
    const shareState = vi
      .fn()
      .mockReturnValueOnce(new Promise((done) => (first = done)))
      .mockResolvedValueOnce(null);
    const fixture = setup({ shareState });
    fixture.detectChanges();
    fixture.componentRef.setInput('conversationId', 'c2');
    fixture.detectChanges();
    await fixture.whenStable();
    first({ ...MADE, path: undefined });
    await fixture.whenStable();
    fixture.detectChanges();
    expect(shareState).toHaveBeenLastCalledWith('c2');
    expect(fixture.componentInstance.share()).toBeNull();
    expect((fixture.nativeElement as HTMLElement).textContent).not.toContain('Stop sharing');
  });

  it('CHAT-LIST-9: a failed read offers Retry', async () => {
    const shareState = vi
      .fn()
      .mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValueOnce(null);
    const fixture = setup({ shareState });
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    const retry = [...el.querySelectorAll('button')].find((b) => b.textContent?.includes('Retry'));
    expect(retry).toBeTruthy();
    retry!.click();
    await fixture.whenStable();
    expect(shareState).toHaveBeenCalledTimes(2);
  });
});
