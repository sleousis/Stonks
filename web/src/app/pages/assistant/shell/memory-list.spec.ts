import { TestBed } from '@angular/core/testing';

import { AssistantPrefsService, type Memory } from '../../../api/assistant-prefs.service';
import { ToastService } from '../../../core/notify/toast.service';
import { tick } from '../../../../testing/http';
import { COPY } from './copy';
import { MemoryList } from './memory-list';

const ONE: Memory = { id: 'mem_1', text: 'I hold EUR.', updatedAt: '2026-12-15T00:00:00Z' };

describe('MemoryList', () => {
  let api: {
    memories: ReturnType<typeof vi.fn>;
    remember: ReturnType<typeof vi.fn>;
    editMemory: ReturnType<typeof vi.fn>;
    forget: ReturnType<typeof vi.fn>;
  };
  let toasts: { success: ReturnType<typeof vi.fn>; error: ReturnType<typeof vi.fn> };

  async function mount(items: Memory[]) {
    api = {
      memories: vi.fn(async () => items),
      remember: vi.fn(async (text: string) => ({ ...ONE, id: 'mem_2', text })),
      editMemory: vi.fn(async (id: string, text: string) => ({ ...ONE, id, text })),
      forget: vi.fn(async () => undefined),
    };
    toasts = { success: vi.fn(), error: vi.fn() };
    TestBed.configureTestingModule({
      providers: [
        { provide: AssistantPrefsService, useValue: api },
        { provide: ToastService, useValue: toasts },
      ],
    });
    const fixture = TestBed.createComponent(MemoryList);
    fixture.componentRef.setInput('open', true);
    fixture.detectChanges();
    await tick();
    fixture.detectChanges();
    return fixture;
  }

  function button(el: HTMLElement, label: string): HTMLButtonElement {
    return [...el.querySelectorAll<HTMLButtonElement>('button')].find(
      (b) => b.textContent?.trim() === label,
    )!;
  }

  it('CHAT-MEM-12: lists your memories, or says none are saved', async () => {
    let fixture = await mount([ONE]);
    expect((fixture.nativeElement as HTMLElement).textContent).toContain('I hold EUR.');
    TestBed.resetTestingModule();
    fixture = await mount([]);
    expect((fixture.nativeElement as HTMLElement).textContent).toContain(COPY['C-MEM-8']);
  });

  it('CHAT-MEM-12: adding one saves it and says Saved to memory', async () => {
    const fixture = await mount([]);
    const el = fixture.nativeElement as HTMLElement;
    const box = el.querySelector<HTMLInputElement>('#mem-new')!;
    box.value = 'Answer in EUR.';
    box.dispatchEvent(new Event('input'));
    await fixture.componentInstance.add();
    fixture.detectChanges();
    expect(api.remember).toHaveBeenCalledWith('Answer in EUR.');
    expect(toasts.success).toHaveBeenCalledWith(COPY['C-MEM-5']);
    expect(el.textContent).toContain('Answer in EUR.');
  });

  it('CHAT-MEM-12: a memory is edited in place and deleted', async () => {
    const fixture = await mount([ONE]);
    const el = fixture.nativeElement as HTMLElement;
    button(el, 'Edit').click();
    fixture.detectChanges();
    const box = el.querySelector<HTMLInputElement>('#mem-mem_1')!;
    box.value = 'I hold GBP.';
    box.dispatchEvent(new Event('input'));
    await fixture.componentInstance.saveEdit(ONE);
    fixture.detectChanges();
    expect(api.editMemory).toHaveBeenCalledWith('mem_1', 'I hold GBP.');
    expect(el.textContent).toContain('I hold GBP.');
    button(el, 'Delete').click();
    await tick();
    fixture.detectChanges();
    expect(api.forget).toHaveBeenCalledWith('mem_1');
    expect(el.textContent).toContain(COPY['C-MEM-8']);
  });
});
