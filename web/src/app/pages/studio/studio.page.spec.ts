import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import type { Page, Draft, RuleTemplateView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { nextRequest, tick } from '../../../testing/http';
import { RSI_TEMPLATE_SPEC, makeDraft } from '../../../testing/studio-fixtures';
import { StudioPage } from './studio.page';

const TEMPLATES: RuleTemplateView[] = [
  {
    id: 'rsi_mean_reversion',
    title: 'RSI mean reversion',
    description: 'Buy oversold names.',
    name: { en: 'RSI mean reversion', el: 'Επαναφορά RSI' },
    idea: { en: 'Buy oversold names.', el: 'Αγορά υπερπουλημένων.' },
    fails: { en: 'In a crash.', el: 'Σε κατάρρευση.' },
    other_side: { en: 'Sellers in a hurry.', el: 'Βιαστικοί πωλητές.' },
    spec: RSI_TEMPLATE_SPEC,
  },
];

function page(items: Draft[]): Page<Draft> {
  return { items, total: items.length, limit: 100, offset: 0 };
}

describe('StudioPage', () => {
  let fixture: ComponentFixture<StudioPage>;
  let controller: HttpTestingController;
  let el: HTMLElement;
  let confirm: ReturnType<typeof vi.fn>;
  let navigate: ReturnType<typeof vi.spyOn>;
  const allowed = signal(true);

  beforeEach(() => {
    allowed.set(true);
    confirm = vi.fn().mockResolvedValue(true);
    TestBed.configureTestingModule({
      imports: [StudioPage],
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        { provide: ConfirmService, useValue: { confirm } },
      ],
    });
    controller = TestBed.inject(HttpTestingController);
    const session = TestBed.inject(SessionService);
    vi.spyOn(session, 'can').mockImplementation(() => allowed());
    vi.spyOn(session, 'whyNot').mockImplementation(() =>
      allowed() ? null : 'Traders and admins only.',
    );
    navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    fixture = TestBed.createComponent(StudioPage);
    el = fixture.nativeElement;
    fixture.detectChanges();
  });

  afterEach(() => {
    controller.match('/api/assistant/status');
    controller.match('/api/studio/first-visit').forEach((r) => r.flush({ draft_id: null }));
    controller.verify();
  });

  async function settle(): Promise<void> {
    for (let i = 0; i < 4; i++) {
      await tick(5);
      fixture.detectChanges();
    }
  }

  async function load(drafts: Draft[], codeStrategies = true): Promise<void> {
    // A later visit: no template draft to open.
    controller.match('/api/studio/first-visit').forEach((r) => r.flush({ draft_id: null }));
    (await nextRequest(controller, '/api/studio/drafts')).flush(page(drafts));
    (await nextRequest(controller, '/api/studio/templates')).flush(TEMPLATES);
    (await nextRequest(controller, '/api/studio/capabilities')).flush({
      code_strategies: codeStrategies,
    });
    controller.match('/api/assistant/status').forEach((r) => r.flush({ configured: false }));
    await settle();
  }

  function buttonNamed(text: string, root: ParentNode = el): HTMLButtonElement {
    const b = [...root.querySelectorAll('button')].find((x) => x.textContent?.trim() === text);
    if (!b) throw new Error(`no button ${text}`);
    return b;
  }

  it('lists drafts with their status', async () => {
    await load([
      makeDraft(),
      makeDraft({
        id: 'draft_2',
        name: 'Breakout',
        status: 'registered',
        registered_strategy_id: 'studio_breakout',
        strategy_status: 'active',
      }),
    ]);
    const cards = el.querySelectorAll('.draft');
    expect(cards).toHaveLength(2);
    expect(cards[0].textContent).toContain('RSI dip buyer');
    expect(cards[0].textContent).toContain('3 indicators');
    expect(cards[1].textContent).toContain('Approved');
    // No "Draft" pill on every row, and the row itself opens the draft (F113).
    expect(cards[0].querySelector('app-status-pill')).toBeNull();
    expect([...cards[0].querySelectorAll('a')].map((a) => a.textContent?.trim())).toEqual([
      'RSI dip buyer',
    ]);
  });

  it('shows an empty state that explains drafts', async () => {
    await load([]);
    expect(el.textContent).toContain('No drafts yet');
  });

  it('offers the Studio templates as starting points when there are no drafts (REQ-STRAT-STATE-3)', async () => {
    const three: RuleTemplateView[] = [
      'rsi_mean_reversion',
      'sma_trend_following',
      'donchian_breakout',
    ].map((id) => ({
      ...TEMPLATES[0],
      id,
      title: `Template ${id}`,
      name: { en: `Template ${id}`, el: `Πρότυπο ${id}` },
    }));
    (await nextRequest(controller, '/api/studio/drafts')).flush(page([]));
    (await nextRequest(controller, '/api/studio/templates')).flush(three);
    (await nextRequest(controller, '/api/studio/capabilities')).flush({ code_strategies: false });
    await settle();
    const starters = [...el.querySelectorAll('.starters .starter-title')].map((x) =>
      x.textContent?.trim(),
    );
    expect(starters).toEqual([
      'Blank rules',
      'Template rsi_mean_reversion',
      'Template sma_trend_following',
      'Template donchian_breakout',
    ]);
  });

  it('duplicates a draft and opens the copy (REQ-STRAT-STUDIO-19)', async () => {
    await load([makeDraft()]);
    buttonNamed('Duplicate').click();
    const req = await nextRequest(controller, '/api/studio/drafts/draft_abc123/duplicate', 'POST');
    req.flush(makeDraft({ id: 'draft_copy', name: 'Copy of RSI dip buyer' }));
    await settle();
    expect(navigate).toHaveBeenCalledWith(['/studio', 'draft_copy']);
  });

  it('creates a draft from a template with the template spec and the chosen name', async () => {
    await load([]);
    buttonNamed('New draft', el.querySelector('app-page-header') as HTMLElement).click();
    fixture.detectChanges();

    const radio = [...el.querySelectorAll<HTMLInputElement>('input[type=radio]')].find(
      (r) => r.value === 't:rsi_mean_reversion',
    );
    radio?.click();
    fixture.detectChanges();
    const name = el.querySelector('#new-name') as HTMLInputElement;
    expect(name.value).toBe('RSI mean reversion');
    name.value = 'My RSI';
    name.dispatchEvent(new Event('input'));
    fixture.detectChanges();

    buttonNamed('Create draft').click();
    const req = await nextRequest(controller, '/api/studio/drafts', 'POST');
    expect(req.request.body).toEqual({
      name: 'My RSI',
      kind: 'rule',
      spec: { ...RSI_TEMPLATE_SPEC, name: 'My RSI' },
    });
    req.flush(makeDraft({ id: 'draft_new', name: 'My RSI' }), {
      status: 201,
      statusText: 'Created',
    });
    await settle();
    expect(navigate).toHaveBeenCalledWith(['/studio', 'draft_new']);
  });

  it('explains how to enable code strategies when the API refuses them', async () => {
    await load([]);
    buttonNamed('New draft', el.querySelector('app-page-header') as HTMLElement).click();
    fixture.detectChanges();
    [...el.querySelectorAll<HTMLInputElement>('input[type=radio]')]
      .find((r) => r.value === 'code')
      ?.click();
    const name = el.querySelector('#new-name') as HTMLInputElement;
    name.value = 'Custom';
    name.dispatchEvent(new Event('input'));
    fixture.detectChanges();

    buttonNamed('Create draft').click();
    const req = await nextRequest(controller, '/api/studio/drafts', 'POST');
    expect(req.request.body).toMatchObject({ kind: 'code', name: 'Custom' });
    req.flush(
      { title: 'Code strategies disabled', status: 403, detail: 'code strategies are disabled' },
      { status: 403, statusText: 'Forbidden' },
    );
    await settle();
    expect(el.textContent).toContain(
      'Code strategies are turned off on this server. Ask your admin.',
    );
    expect(el.textContent).not.toContain('allow_code_strategies');
    expect(el.textContent).not.toContain('stonks serve');
    expect(el.textContent).not.toContain('[api]');
    expect(buttonNamed('Create draft').disabled).toBe(true);
  });

  it('opens the template picker from ?step=new (NB-05)', async () => {
    fixture.componentRef.setInput('step', 'new');
    await load([], false);
    expect(el.querySelector('#create-title')?.textContent).toContain('New draft');
  });

  it('hides the code option when the server turns it off (NB-08)', async () => {
    await load([], false);
    buttonNamed('New draft', el.querySelector('app-page-header') as HTMLElement).click();
    fixture.detectChanges();
    const code = [...el.querySelectorAll<HTMLInputElement>('input[type=radio]')].find(
      (r) => r.value === 'code',
    );
    expect(code).toBeUndefined();
    expect(el.textContent).not.toContain('Python code');
  });

  it('keeps the code option on when the server allows it', async () => {
    await load([], true);
    buttonNamed('New draft', el.querySelector('app-page-header') as HTMLElement).click();
    fixture.detectChanges();
    [...el.querySelectorAll<HTMLInputElement>('input[type=radio]')]
      .find((r) => r.value === 'code')
      ?.click();
    fixture.detectChanges();
    expect(el.textContent).not.toContain('Code strategies are turned off');
  });

  it('deletes a draft only after confirming', async () => {
    await load([makeDraft()]);
    buttonNamed('Delete').click();
    await tick();
    expect(confirm).toHaveBeenCalledWith(
      expect.objectContaining({ title: 'Delete RSI dip buyer?', tone: 'danger' }),
    );
    (await nextRequest(controller, '/api/studio/drafts/draft_abc123', 'DELETE')).flush(makeDraft());
    (await nextRequest(controller, '/api/studio/drafts')).flush(page([]));
    await settle();
    expect(el.textContent).toContain('No drafts yet');
  });

  it('renames a draft inline', async () => {
    await load([makeDraft()]);
    buttonNamed('Rename').click();
    fixture.detectChanges();
    const input = el.querySelector('.rename input') as HTMLInputElement;
    input.value = 'Dip buyer v2';
    input.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    buttonNamed('Rename', el.querySelector('.rename') as HTMLElement).click();
    const req = await nextRequest(controller, '/api/studio/drafts/draft_abc123', 'PATCH');
    expect(req.request.body).toEqual({ name: 'Dip buyer v2' });
    req.flush(makeDraft({ name: 'Dip buyer v2' }));
    (await nextRequest(controller, '/api/studio/drafts')).flush(
      page([makeDraft({ name: 'Dip buyer v2' })]),
    );
    await settle();
    expect(el.textContent).toContain('Dip buyer v2');
    expect(document.activeElement?.getAttribute('data-rename-for')).toBe('draft_abc123');
  });

  describe('rename focus (UI-21)', () => {
    it('focuses the input after render, and Cancel returns focus to Rename', async () => {
      await load([makeDraft()]);
      buttonNamed('Rename').click();
      await fixture.whenStable();
      expect(document.activeElement?.id).toBe('rename-draft_abc123');

      buttonNamed('Cancel', el.querySelector('.rename') as HTMLElement).click();
      await fixture.whenStable();
      expect(el.querySelector('.rename')).toBeNull();
      expect(document.activeElement?.getAttribute('data-rename-for')).toBe('draft_abc123');
    });

    it('Escape cancels and returns focus too', async () => {
      await load([makeDraft()]);
      buttonNamed('Rename').click();
      await fixture.whenStable();
      (document.activeElement as HTMLElement).dispatchEvent(
        new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }),
      );
      await fixture.whenStable();
      expect(document.activeElement?.textContent?.trim()).toBe('Rename');
    });
  });

  describe('permissions (UI-06)', () => {
    it('offers a viewer no button to make one, and says where to look (REQ-STRAT-UI-8)', async () => {
      allowed.set(false);
      await load([]);
      expect([...el.querySelectorAll('button')].map((b) => b.textContent?.trim())).not.toContain(
        'New draft',
      );
      expect(el.textContent).toContain('No drafts here');
      expect(el.querySelector('app-empty-state a')?.getAttribute('href')).toBe('/strategies');
    });

    it('disables rename and delete with a reason without lab.run', async () => {
      allowed.set(false);
      await load([makeDraft()]);
      const header = el.querySelector('app-page-header') as HTMLElement;
      expect(header.textContent).not.toContain('New draft');
      expect(header.textContent).toContain('Traders and admins only.');
      expect(buttonNamed('Rename').disabled).toBe(true);
      expect(buttonNamed('Delete').disabled).toBe(true);
      buttonNamed('Delete').click();
      await tick();
      expect(confirm).not.toHaveBeenCalled();
    });

    it('shows no note for traders with lab.run', async () => {
      await load([makeDraft()]);
      expect(el.textContent).not.toContain('Traders and admins only.');
      expect(buttonNamed('Rename').disabled).toBe(false);
    });
  });

  it('opens the first visit on a template draft, never a blank page (REQ-FLOW-START-1)', async () => {
    const visit = await nextRequest(controller, '/api/studio/first-visit', 'POST');
    visit.flush({ draft_id: 'draft_first' });
    await load([]);
    expect(navigate).toHaveBeenCalledWith(['/studio', 'draft_first'], {
      queryParams: { first: '1' },
      replaceUrl: true,
    });
  });

  it('shows when each template fails beside its idea', async () => {
    await load([]);
    [...el.querySelectorAll<HTMLButtonElement>('.starter')][1].click();
    await settle();
    expect(el.querySelector('.start-fails')?.textContent).toContain('When it fails: In a crash.');
  });

  describe('a strategy as a file (REQ-FLOW-SHARE-1)', () => {
    const pick = (text: string) => {
      const input = { files: [new File([text], 's.json')] as unknown as FileList, value: 'x' };
      return { input, done: fixture.componentInstance.importFile(input) };
    };

    it('opens it as a new draft and lets the same file be picked again', async () => {
      await load([]);
      const { input, done } = pick('{"format":"stonks.strategy"}');
      const post = await nextRequest(controller, '/api/studio/imports', 'POST');
      expect(post.request.body).toEqual({ file: { format: 'stonks.strategy' } });
      post.flush({
        draft_id: 'draft_new',
        name: 'Dip',
        earlier_checks: 0,
        earlier_unknown: true,
        missing_lists: [],
      });
      await done;
      expect(navigate).toHaveBeenCalledWith(['/studio', 'draft_new']);
      expect(input.value).toBe('');
    });

    it.each(['not json', '[1]', 'null'])('refuses %s without asking the server', async (text) => {
      await load([]);
      await pick(text).done;
      fixture.detectChanges();
      expect(el.querySelector('.import-error')!.textContent).toContain('not a strategy file');
    });
  });
});
