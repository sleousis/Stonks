import { TestBed } from '@angular/core/testing';

import { AssistantPrefsService } from '../../../api/assistant-prefs.service';
import { AssistantService } from '../../../api/assistant.service';
import { ToastService } from '../../../core/notify/toast.service';
import { tick } from '../../../../testing/http';
import { COPY, copy } from './copy';
import type { Prefs, ToolCatalog } from './models';
import { SettingsSheet } from './settings-sheet';
import { SheetStack } from './sheet-stack';
import { ToolsSheet } from './tools-sheet';

const CATALOG: ToolCatalog = {
  catalogVersion: '1',
  researchWrites: ['Create a price alert'],
  categories: [
    {
      id: 'market',
      label: 'Market data',
      description: 'Prices and charts',
      enabled: true,
      tools: [],
    },
    {
      id: 'research',
      label: 'Research',
      description: 'Backtests and factors',
      enabled: true,
      tools: [],
    },
  ],
};

const PREFS: Prefs = {
  customInstructions: 'Answer briefly.',
  customInstructionsVersion: 2,
  firstVisitDone: true,
  singleKeyShortcuts: true,
  notifyOnReady: false,
  retentionDays: null,
};

beforeAll(() => {
  // jsdom has no <dialog> methods.
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) {
    this.setAttribute('open', '');
  };
  HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) {
    this.removeAttribute('open');
  };
});

describe('ToolsSheet', () => {
  function mount(inputs: Record<string, unknown>) {
    TestBed.configureTestingModule({
      providers: [
        SheetStack,
        { provide: AssistantService, useValue: { tools: vi.fn(async () => CATALOG) } },
      ],
    });
    const fixture = TestBed.createComponent(ToolsSheet);
    for (const [k, v] of Object.entries({ open: true, ...inputs }))
      fixture.componentRef.setInput(k, v);
    fixture.detectChanges();
    return fixture;
  }

  it('CHAT-CONV-14: lists categories with descriptions and switches; one off sends the rest', async () => {
    const fixture = mount({});
    await tick();
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.textContent).toContain('Backtests and factors');
    let change: unknown;
    fixture.componentInstance.changed.subscribe((c) => (change = c));
    el.querySelector<HTMLButtonElement>('[aria-label="Market data"]')!.click();
    expect(change).toEqual({ toolCategories: ['research'] });
  });

  it('CHAT-CONV-14: Ask before any change shows the C-ENV-5 hint with the research writes', async () => {
    const fixture = mount({ askBeforeChange: false });
    await tick();
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('#ask-hint')?.textContent).toBe(copy.envAsk(['Create a price alert']));
    let change: unknown;
    fixture.componentInstance.changed.subscribe((c) => (change = c));
    el.querySelector<HTMLButtonElement>(`[aria-label="${COPY['C-ENV-5']}"]`)!.click();
    expect(change).toEqual({ askBeforeChange: true });
  });
});

describe('SettingsSheet', () => {
  let update: ReturnType<typeof vi.fn>;

  function mount() {
    update = vi.fn(async (change: Partial<Prefs>) => ({ ...PREFS, ...change }));
    TestBed.configureTestingModule({
      providers: [
        SheetStack,
        {
          provide: AssistantPrefsService,
          useValue: {
            get: vi.fn(async () => PREFS),
            update,
            exportAll: vi.fn(),
            memories: vi.fn(async () => []),
          },
        },
        { provide: ToastService, useValue: { success: vi.fn(), error: vi.fn() } },
      ],
    });
    const fixture = TestBed.createComponent(SettingsSheet);
    fixture.componentRef.setInput('open', true);
    fixture.detectChanges();
    return fixture;
  }

  it('CHAT-KEY-3: the single-key shortcuts switch turns them off', async () => {
    const fixture = mount();
    await tick();
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    const sw = el.querySelector<HTMLButtonElement>('[aria-label="Single-key shortcuts"]')!;
    expect(sw.getAttribute('aria-checked')).toBe('true');
    let saved: Prefs | undefined;
    fixture.componentInstance.saved.subscribe((p) => (saved = p));
    sw.click();
    await tick();
    expect(update).toHaveBeenCalledWith({ singleKeyShortcuts: false });
    expect(saved?.singleKeyShortcuts).toBe(false);
  });

  it('CHAT-MEM-11: custom instructions save with the version they were based on', async () => {
    const fixture = mount();
    await tick();
    fixture.detectChanges();
    const area = (fixture.nativeElement as HTMLElement).querySelector<HTMLTextAreaElement>(
      '#custom-instructions',
    )!;
    area.value = 'Answer in German.';
    area.dispatchEvent(new Event('input'));
    await fixture.componentInstance.saveInstructions();
    expect(update).toHaveBeenCalledWith({ customInstructions: 'Answer in German.' }, 2);
  });

  it('CHAT-PHONE-10: notify when ready is off by default', async () => {
    const fixture = mount();
    await tick();
    fixture.detectChanges();
    const sw = (fixture.nativeElement as HTMLElement).querySelector(
      '[aria-label="Notify me when an answer is ready"]',
    )!;
    expect(sw.getAttribute('aria-checked')).toBe('false');
  });
});
