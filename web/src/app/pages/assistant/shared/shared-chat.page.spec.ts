import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { AssistantConversationsService } from '../../../api/assistant-conversations.service';
import { ApiError } from '../../../core/http/api-error';
import { SharedChatPage } from './shared-chat.page';

const VIEW = {
  title: 'Drawdown on *****4567',
  sharedAt: '2026-12-22T09:00:00Z',
  showToolData: true,
  messages: [
    { role: 'user' as const, content: 'Why did it drop?', createdAt: '2026-12-22T08:00:00Z' },
    {
      role: 'assistant' as const,
      content: '',
      createdAt: '2026-12-22T08:00:01Z',
      toolCalls: [{ name: 'get_positions', arguments: { account: '*****4567' } }],
    },
    {
      role: 'tool' as const,
      content: '{"cash": 10}',
      createdAt: '2026-12-22T08:00:02Z',
      toolName: 'get_positions',
    },
    { role: 'assistant' as const, content: 'It **fell** 2%.', createdAt: '2026-12-22T08:00:03Z' },
  ],
};

describe('SharedChatPage', () => {
  function setup(shared: ReturnType<typeof vi.fn>) {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        { provide: AssistantConversationsService, useValue: { shared } },
      ],
    });
    const fixture = TestBed.createComponent(SharedChatPage);
    fixture.componentRef.setInput('token', 'tok12345');
    return fixture;
  }

  async function render(fixture: ReturnType<typeof setup>): Promise<HTMLElement> {
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('CHAT-LIST-9: shows the shared chat read only, with its tool details when included', async () => {
    const shared = vi.fn().mockResolvedValue(VIEW);
    const el = await render(setup(shared));
    expect(shared).toHaveBeenCalledWith('tok12345');
    expect(el.querySelector('h1')?.textContent).toContain('Drawdown on *****4567');
    expect(el.textContent).toContain('Read only');
    expect(el.querySelectorAll('[data-role="user"]').length).toBe(1);
    expect(el.querySelector('[data-role="assistant"] strong')?.textContent).toBe('fell');
    expect(el.textContent).toContain('Get positions');
    expect(el.querySelector('.tool-data')?.textContent).toContain('*****4567');
    expect(el.querySelector('textarea, input')).toBeNull();
    // The tools are named for what they are, not only as look-ups.
    expect(el.textContent).toContain('Used: Get positions');
    // Right-to-left words read right to left (CHAT-A11Y-11).
    expect(el.querySelectorAll('.transcript .text:not([dir="auto"])').length).toBe(0);
  });

  it('CHAT-LIST-9: a dead link opened after a working one leaves nothing of the first chat', async () => {
    const shared = vi
      .fn()
      .mockResolvedValueOnce(VIEW)
      .mockRejectedValueOnce(new ApiError(404, 'Gone', 'gone'));
    const fixture = setup(shared);
    let el = await render(fixture);
    expect(el.textContent).toContain('Why did it drop?');
    fixture.componentRef.setInput('token', 'dead1234');
    el = await render(fixture);
    expect(el.textContent).toContain('This link no longer works');
    expect(el.textContent).not.toContain('Why did it drop?');
  });

  it('CHAT-LIST-9: a slow first link never replaces the one opened after it', async () => {
    let first!: (v: typeof VIEW) => void;
    const shared = vi
      .fn()
      .mockReturnValueOnce(new Promise((done) => (first = done)))
      .mockResolvedValueOnce({ ...VIEW, title: 'Second chat' });
    const fixture = setup(shared);
    fixture.detectChanges();
    fixture.componentRef.setInput('token', 'tok67890');
    await render(fixture);
    first(VIEW);
    const el = await render(fixture);
    expect(el.querySelector('h1')?.textContent).toContain('Second chat');
  });

  it('CHAT-LIST-9: hidden tool details show the tool names only', async () => {
    const hidden = {
      ...VIEW,
      showToolData: false,
      messages: [
        VIEW.messages[0],
        { ...VIEW.messages[1], toolCalls: [{ name: 'get_positions', arguments: null }] },
        VIEW.messages[3],
      ],
    };
    const el = await render(setup(vi.fn().mockResolvedValue(hidden)));
    expect(el.textContent).toContain('Get positions');
    expect(el.querySelector('.tool-data')).toBeNull();
    expect(el.textContent).toContain('Tool details are hidden');
  });

  it('CHAT-LIST-9: a closed link says so, and another error offers Retry', async () => {
    const gone = vi.fn().mockRejectedValue(new ApiError(404, 'Gone', 'gone'));
    let el = await render(setup(gone));
    expect(el.textContent).toContain('This link no longer works');
    expect([...el.querySelectorAll('button')].some((b) => b.textContent?.includes('Retry'))).toBe(
      false,
    );

    TestBed.resetTestingModule();
    const flaky = vi
      .fn()
      .mockRejectedValueOnce(new ApiError(503, 'Down', 'down'))
      .mockResolvedValue(VIEW);
    const fixture = setup(flaky);
    el = await render(fixture);
    const retry = [...el.querySelectorAll('button')].find((b) => b.textContent?.includes('Retry'));
    expect(retry).toBeTruthy();
    retry!.click();
    el = await render(fixture);
    expect(el.querySelector('h1')?.textContent).toContain('Drawdown');
  });
});
