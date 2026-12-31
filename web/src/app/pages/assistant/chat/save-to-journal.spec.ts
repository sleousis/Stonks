import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { AssistantChatService } from '../../../api/assistant-chat.service';
import { JournalService } from '../../../api/journal.service';
import { ANNOUNCER } from '../contracts';
import { SaveToJournal, suggestTicker } from './save-to-journal';

function mount(markdown: string, playbooks: { id: string; name: string }[] = []) {
  const said: string[] = [];
  const chat = {
    saveToJournal: vi.fn(async (_id: number, body: { ticker?: string; playbookId?: string }) => ({
      noteId: 'jnote_1',
      subjectKind: body.ticker ? 'ticker' : 'playbook',
      subject: body.ticker ?? body.playbookId,
      subjectName: body.ticker ? body.ticker.toUpperCase() : 'Breakouts',
    })),
  };
  TestBed.configureTestingModule({
    providers: [
      provideRouter([]),
      { provide: ANNOUNCER, useValue: { announce: (t: string) => said.push(t) } },
      { provide: AssistantChatService, useValue: chat },
      { provide: JournalService, useValue: { playbooks: async () => playbooks } },
    ],
  });
  const f = TestBed.createComponent(SaveToJournal);
  f.componentRef.setInput('messageId', 7);
  f.componentRef.setInput('markdown', markdown);
  f.detectChanges();
  return { f, el: f.nativeElement as HTMLElement, chat, said };
}

function button(el: HTMLElement, text: string): HTMLButtonElement {
  return Array.from(el.querySelectorAll('button')).find(
    (b) => b.textContent?.trim() === text,
  ) as HTMLButtonElement;
}

describe('SaveToJournal (CHAT-MSG-10)', () => {
  it('starts with the first ticker the answer names', () => {
    expect(suggestTicker('Both **MSFT.US** and AAPL.US rose.')).toBe('MSFT.US');
    expect(suggestTicker('No ticker here, only U.S. words.')).toBe('');
  });

  it('saves the answer on a ticker and says where it went', async () => {
    const { f, el, chat, said } = mount('AAPL.US closed at 190.');
    await f.componentInstance.save();
    f.detectChanges();
    expect(chat.saveToJournal).toHaveBeenCalledWith(7, { ticker: 'AAPL.US' });
    expect(el.textContent).toContain('Saved to your journal under AAPL.US.');
    expect(said).toContain('Saved to your journal under AAPL.US.');
    const open = el.querySelector('a');
    expect(open?.getAttribute('href')).toBe('/journal?tab=notes');
  });

  it('saves on a playbook picked from your playbooks', async () => {
    const { f, el, chat } = mount('Wait for volume.', [{ id: 'pbk_1', name: 'Breakouts' }]);
    const radios = el.querySelectorAll<HTMLInputElement>('input[type=radio]');
    radios[1].click();
    f.detectChanges();
    await f.whenStable();
    f.detectChanges();
    expect(el.querySelector('select')?.value).toBe('pbk_1');
    await f.componentInstance.save();
    expect(chat.saveToJournal).toHaveBeenCalledWith(7, { playbookId: 'pbk_1' });
  });

  it('without playbooks it says so and points to the journal', async () => {
    const { f, el } = mount('Wait for volume.');
    el.querySelectorAll<HTMLInputElement>('input[type=radio]')[1].click();
    f.detectChanges();
    await f.whenStable();
    f.detectChanges();
    expect(el.textContent).toContain('You have no playbooks yet.');
    expect(button(el, 'Save').disabled).toBe(true);
  });

  it('looks off while it saves, and keeps the focus', async () => {
    const { f, el, chat } = mount('AAPL.US closed at 190.');
    document.body.appendChild(el);
    let answer!: () => void;
    chat.saveToJournal.mockReturnValueOnce(
      new Promise((_, no) => (answer = () => no(new Error()))),
    );
    const save = button(el, 'Save');
    save.focus();
    const saving = f.componentInstance.save();
    f.detectChanges();
    expect(save.getAttribute('aria-disabled')).toBe('true');
    expect(getComputedStyle(save).opacity).toBe('0.6');
    expect(document.activeElement).toBe(save);
    answer();
    await saving;
    el.remove();
  });

  it('an empty ticker cannot be saved, and a refused save says why', async () => {
    const { f, el, chat } = mount('No ticker here.');
    expect(button(el, 'Save').disabled).toBe(true);
    chat.saveToJournal.mockRejectedValueOnce(new Error('That is not a ticker.'));
    const input = el.querySelector<HTMLInputElement>('input.input')!;
    input.value = 'bad ticker';
    input.dispatchEvent(new Event('input'));
    f.detectChanges();
    await f.componentInstance.save();
    f.detectChanges();
    expect(el.querySelector('[role=alert]')).toBeTruthy();
  });
});
