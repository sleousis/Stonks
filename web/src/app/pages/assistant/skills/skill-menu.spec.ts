import { TestBed } from '@angular/core/testing';

import { AssistantSkillsService } from '../../../api/assistant-skills.service';
import { tick } from '../../../../testing/http';
import { COPY } from '../shell/copy';
import type { SkillSummary } from '../shell/models';
import { SheetStack } from '../shell/sheet-stack';
import { SkillMenu } from './skill-menu';
import { SkillStore, groupSkills } from './skill-store';

const LIST: SkillSummary[] = [
  { id: 'u1', name: 'my-review', description: 'Mine', builtin: false, argumentHint: null },
  {
    id: 'b2',
    name: 'research',
    description: 'Look things up',
    builtin: true,
    argumentHint: '[ticker]',
  },
  { id: 'b1', name: 'explain', description: 'Explain a figure', builtin: true, argumentHint: null },
];

beforeAll(() => {
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) {
    this.setAttribute('open', '');
  };
  HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) {
    this.removeAttribute('open');
  };
});

describe('groupSkills', () => {
  it('CHAT-SKILL-8: built-in first, then my skills, filtered as typed', () => {
    const g = groupSkills(LIST, 'RES');
    expect(g.builtin.map((s) => s.name)).toEqual(['research']);
    expect(g.mine).toEqual([]);
    expect(groupSkills(LIST, '').builtin.map((s) => s.name)).toEqual(['explain', 'research']);
  });
});

describe('SkillMenu', () => {
  async function mount(list: SkillSummary[], inputs: Record<string, unknown> = {}) {
    TestBed.configureTestingModule({
      providers: [
        SheetStack,
        SkillStore,
        { provide: AssistantSkillsService, useValue: { list: vi.fn(async () => list) } },
      ],
    });
    const fixture = TestBed.createComponent(SkillMenu);
    for (const [k, v] of Object.entries({ open: true, ...inputs }))
      fixture.componentRef.setInput(k, v);
    fixture.detectChanges();
    await tick();
    fixture.detectChanges();
    return { fixture, el: fixture.nativeElement as HTMLElement };
  }

  it('CHAT-SKILL-8: shows Built-in then My skills, with argument hints, and a pick emits the skill', async () => {
    const { el, fixture } = await mount(LIST);
    const groups = [...el.querySelectorAll('h3.group')].map((h) => h.textContent);
    expect(groups).toEqual([...COPY['C-SKILL-2']]);
    expect(el.querySelector('.hint')?.textContent).toBe('[ticker]');
    let picked: SkillSummary | undefined;
    fixture.componentInstance.picked.subscribe((s) => (picked = s));
    el.querySelector<HTMLButtonElement>('.row')!.click();
    expect(picked?.name).toBe('explain');
  });

  it('CHAT-SKILL-8: opens filtered by the text typed after "/"', async () => {
    const { el } = await mount(LIST, { initialQuery: 'expl' });
    expect(
      [...el.querySelectorAll('.row .name')].map((n) => n.firstChild?.textContent?.trim()),
    ).toEqual(['explain']);
  });

  it('CHAT-SKILL-8: with no skills of your own it says C-SKILL-1 with New skill', async () => {
    const { el } = await mount(LIST.filter((s) => s.builtin));
    expect(el.textContent).toContain(COPY['C-SKILL-1']);
    expect(
      [...el.querySelectorAll('button')].some(
        (b) => b.textContent?.trim() === COPY['C-SKILL-1-BUTTON'],
      ),
    ).toBe(true);
  });

  it('CHAT-LIST-5: with a skill pinned it offers Edit and Remove skill', async () => {
    const { el, fixture } = await mount(LIST, { current: { id: 'u1', name: 'my-review' } });
    let removed = false;
    fixture.componentInstance.removed.subscribe(() => (removed = true));
    [...el.querySelectorAll('button')]
      .find((b) => b.textContent?.trim() === 'Remove skill')!
      .click();
    expect(removed).toBe(true);
  });
});
