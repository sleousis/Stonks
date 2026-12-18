import { TestBed } from '@angular/core/testing';

import { AssistantSkillsService, SkillConflict } from '../../../api/assistant-skills.service';
import { AssistantService } from '../../../api/assistant.service';
import { ConfirmService } from '../../../core/confirm/confirm.service';
import { ToastService } from '../../../core/notify/toast.service';
import { tick } from '../../../../testing/http';
import { COPY, copy } from '../shell/copy';
import type { Skill } from '../shell/models';
import { SheetStack } from '../shell/sheet-stack';
import { DRAFT_PREFIX, SkillEditor, validateSkill } from './skill-editor';
import { SkillStore } from './skill-store';

function skill(extra: Partial<Skill> = {}): Skill {
  return {
    id: 'sk1',
    name: 'review',
    description: 'Review a portfolio',
    builtin: false,
    argumentHint: null,
    body: 'Look at drawdown first.',
    tools: null,
    version: 3,
    updatedAt: null,
    lostTools: [],
    ...extra,
  };
}

beforeAll(() => {
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) {
    this.setAttribute('open', '');
  };
  HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) {
    this.removeAttribute('open');
  };
});

describe('validateSkill', () => {
  it('CHAT-SKILL-1: names are 1 to 64 lowercase letters, digits or hyphens (C-SKILL-4)', () => {
    expect(validateSkill({ name: 'Review!', description: 'x', body: '', tools: null }).name).toBe(
      COPY['C-SKILL-4'],
    );
    expect(
      validateSkill({ name: 'drawdown-review-2', description: 'x', body: '', tools: null }).name,
    ).toBeNull();
  });

  it('CHAT-SKILL-1: a description is required (C-SKILL-5) and instructions stop at 20,000 characters', () => {
    const e = validateSkill({ name: 'a', description: ' ', body: 'x'.repeat(20_001), tools: null });
    expect(e.description).toBe(COPY['C-SKILL-5']);
    expect(e.body).toContain('20,001 of 20,000 characters');
  });
});

describe('SkillEditor', () => {
  let api: Record<string, ReturnType<typeof vi.fn>>;
  let confirm: ReturnType<typeof vi.fn>;
  let toasts: { success: ReturnType<typeof vi.fn>; error: ReturnType<typeof vi.fn> };

  async function mount(skillId: string | null) {
    TestBed.configureTestingModule({
      providers: [
        SheetStack,
        SkillStore,
        { provide: AssistantSkillsService, useValue: api },
        {
          provide: AssistantService,
          useValue: {
            tools: vi.fn(async () => ({ categories: [], researchWrites: [], catalogVersion: '1' })),
          },
        },
        { provide: ConfirmService, useValue: { confirm } },
        { provide: ToastService, useValue: toasts },
      ],
    });
    const fixture = TestBed.createComponent(SkillEditor);
    fixture.componentRef.setInput('skillId', skillId);
    fixture.componentRef.setInput('open', true);
    fixture.detectChanges();
    await tick();
    fixture.detectChanges();
    return { fixture, el: fixture.nativeElement as HTMLElement, cmp: fixture.componentInstance };
  }

  function type(el: HTMLElement, id: string, value: string): void {
    const f = el.querySelector<HTMLInputElement | HTMLTextAreaElement>(`#${id}`)!;
    f.value = value;
    f.dispatchEvent(new Event('input'));
  }

  beforeEach(() => {
    localStorage.clear();
    api = {
      list: vi.fn(async () => []),
      get: vi.fn(async () => skill()),
      create: vi.fn(async (w) => skill({ ...w, id: 'new1', version: 1 })),
      update: vi.fn(async (_id, w) => skill({ ...w, version: 4 })),
      delete: vi.fn(async () => undefined),
      import: vi.fn(),
      export: vi.fn(async () => '---\nname: review\n---'),
      dryRun: vi.fn(async () => ({
        offered: [{ tool: 'get_portfolio', label: 'Read your portfolio' }],
        notOffered: [
          {
            tool: 'draft_order',
            label: 'Suggest an order',
            reason: 'order_tools_off',
            category: null,
          },
        ],
        anyTool: false,
        researchOnly: false,
      })),
    };
    confirm = vi.fn(async () => true);
    toasts = { success: vi.fn(), error: vi.fn() };
  });

  it('CHAT-SKILL-1: checks the name on blur and shows the error', async () => {
    const { el, fixture } = await mount(null);
    type(el, 'skill-name', 'Bad Name');
    el.querySelector('#skill-name')!.dispatchEvent(new Event('blur'));
    fixture.detectChanges();
    expect(el.querySelector('#skill-name-err')?.textContent).toBe(COPY['C-SKILL-4']);
    expect(el.querySelector('#skill-name')?.getAttribute('aria-invalid')).toBe('true');
  });

  it('CHAT-SKILL-1: shows "{n} of 20,000 characters" as you type', async () => {
    const { el, fixture } = await mount(null);
    type(el, 'skill-body', 'abc');
    fixture.detectChanges();
    expect(el.querySelector('#skill-size')?.textContent).toBe(copy.skillSize(3));
  });

  it('CHAT-SKILL-1: Save creates a new skill and says which version (C-SKILL-12)', async () => {
    const { el, cmp } = await mount(null);
    type(el, 'skill-name', 'drawdown');
    type(el, 'skill-desc', 'Explain a drawdown');
    type(el, 'skill-body', 'Start with the worst day.');
    await cmp.save();
    expect(api['create']).toHaveBeenCalledWith({
      name: 'drawdown',
      description: 'Explain a drawdown',
      body: 'Start with the worst day.',
      tools: null,
    });
    expect(toasts.success).toHaveBeenCalledWith(copy.skillSaved('drawdown', 1));
  });

  it('CHAT-SKILL-1: Save of an existing skill sends the version it was based on', async () => {
    const { el, cmp } = await mount('sk1');
    type(el, 'skill-body', 'New text');
    await cmp.save();
    expect(api['update']).toHaveBeenCalledWith(
      'sk1',
      expect.objectContaining({ body: 'New text' }),
      3,
    );
  });

  it('CHAT-SKILL-1: a save another tab beat shows C-SKILL-8 with Load version and Save as a copy', async () => {
    api['update'].mockRejectedValueOnce(
      new SkillConflict(skill({ version: 5, body: 'Their text' })),
    );
    const { el, cmp, fixture } = await mount('sk1');
    type(el, 'skill-body', 'My text');
    await cmp.save();
    fixture.detectChanges();
    expect(el.textContent).toContain(copy.skillConflict(5));
    await cmp.saveAsCopy();
    expect(api['create']).toHaveBeenCalledWith(
      expect.objectContaining({ name: 'review-copy', body: 'My text' }),
    );
  });

  it('CHAT-SKILL-1: built-in skills are read only with Copy to my skills (C-SKILL-11)', async () => {
    api['get'].mockResolvedValueOnce(skill({ builtin: true }));
    const { el } = await mount('sk1');
    expect(el.textContent).toContain(COPY['C-SKILL-11']);
    expect(el.querySelector<HTMLInputElement>('#skill-name')!.readOnly).toBe(true);
    expect(el.querySelector('button[type="submit"]')).toBeNull();
  });

  it('CHAT-SKILL-13: closing with unsaved changes asks first; Keep editing keeps them', async () => {
    const { el, cmp } = await mount('sk1');
    type(el, 'skill-body', 'Half done');
    confirm.mockResolvedValueOnce(false);
    expect(await cmp.close()).toBe(false);
    expect(confirm.mock.calls[0][0].title).toBe(copy.skillDiscard('review'));
    expect(cmp.form().body).toBe('Half done');
  });

  it('CHAT-SKILL-13: a local draft per skill comes back when the editor reopens', async () => {
    localStorage.setItem(
      DRAFT_PREFIX + 'sk1',
      JSON.stringify({
        name: 'review',
        description: 'Review a portfolio',
        body: 'Draft text',
        tools: null,
      }),
    );
    const { el, cmp } = await mount('sk1');
    expect(cmp.form().body).toBe('Draft text');
    expect(cmp.restored()).toBe(true);
    expect(el.textContent).toContain('Your unsaved changes are back.');
  });

  it('CHAT-SKILL-10: a tool the role lost is named with C-SKILL-10', async () => {
    api['get'].mockResolvedValueOnce(
      skill({ tools: ['suggest_order'], lostTools: ['suggest_order'] }),
    );
    const { el } = await mount('sk1');
    expect(el.textContent).toContain(COPY['C-SKILL-10']);
  });

  it('CHAT-SKILL-1: Delete asks C-SKILL-6 first', async () => {
    const { cmp } = await mount('sk1');
    await cmp.remove();
    expect(confirm.mock.calls[0][0].message).toBe(copy.skillDelete('review'));
    expect(api['delete']).toHaveBeenCalledWith('sk1');
  });

  it('CHAT-SKILL-14: Check tools shows what the unsaved skill would offer, and why the rest stay out', async () => {
    const { el, fixture, cmp } = await mount(null);
    cmp.form.set({
      name: 'cash',
      description: 'd',
      body: 'b',
      tools: ['get_portfolio', 'draft_order'],
    });
    fixture.detectChanges();
    const button = [...el.querySelectorAll('button')].find((b) =>
      b.textContent!.includes('Check tools'),
    )!;
    button.click();
    await tick();
    fixture.detectChanges();
    expect(api['dryRun']).toHaveBeenCalledWith(['get_portfolio', 'draft_order'], null);
    expect(api['create']).not.toHaveBeenCalled();
    const text = el.querySelector('#skill-dry')!.textContent!;
    expect(text).toContain('In this chat it would use 1 tool:');
    expect(text).toContain('Read your portfolio');
    expect(text).toContain('Suggest an order: ' + copy.skillToolOut('order_tools_off', null));
  });

  it('CHAT-SKILL-14: changing the tools clears an old check', async () => {
    const { el, fixture, cmp } = await mount(null);
    await cmp.dryRun();
    fixture.detectChanges();
    expect(cmp.dry()).not.toBeNull();
    (el.querySelector('input[name="skill-tools"]') as HTMLInputElement).dispatchEvent(
      new Event('change'),
    );
    expect(cmp.dry()).toBeNull();
  });
});
