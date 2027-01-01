import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ApplicationRef, signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import type { DraftValidation } from '../../api/models';
import { CATALOGUE, dipFlow, saved } from '../../../testing/block-fixtures';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { ToastService } from '../../core/notify/toast.service';
import { provideFakeChart } from '../../../testing/fake-chart';
import { nextRequest, tick } from '../../../testing/http';
import { lockboxView } from '../../../testing/lab-fixtures';
import { makeDraft } from '../../../testing/studio-fixtures';
import { AUTOSAVE_MS, DraftPage } from './draft.page';

const EDITS = '/api/studio/drafts/draft_abc123/flow/edits';
const allowed = signal(true);

describe('DraftPage', () => {
  let fixture: ComponentFixture<DraftPage>;
  let controller: HttpTestingController;
  let el: HTMLElement;
  let confirm: ReturnType<typeof vi.fn>;

  beforeEach(async () => {
    confirm = vi.fn().mockResolvedValue(true);
    TestBed.configureTestingModule({
      imports: [DraftPage],
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        provideFakeChart(),
        { provide: ConfirmService, useValue: { confirm } },
      ],
    });
    controller = TestBed.inject(HttpTestingController);
    const session = TestBed.inject(SessionService);
    vi.spyOn(session, 'can').mockImplementation(() => allowed());
    vi.spyOn(session, 'whyNot').mockImplementation(() =>
      allowed() ? null : 'Traders and admins only.',
    );
    fixture = TestBed.createComponent(DraftPage);
    fixture.componentRef.setInput('id', 'draft_abc123');
    fixture.detectChanges();
    el = fixture.nativeElement;
    (await nextRequest(controller, '/api/studio/drafts/draft_abc123')).flush(makeDraft());
    await openFlow('draft_abc123');
  });

  afterEach(() => {
    allowed.set(true);
    // The test and ship tabs load reference data in the background.
    controller
      .match((r) => r.url.endsWith('/jobs'))
      .forEach((r) => r.flush({ backtest: null, lab_run: null }));
    controller
      .match((r) => r.url.startsWith('/api/assistant/created-objects'))
      .forEach((r) => r.flush([]));
    controller
      .match((r) => r.url.startsWith('/api/studio/proposals'))
      .forEach((r) => r.flush({ items: [], total: 0, limit: 50, offset: 0 }));
    controller.match('/api/assistant/status');
    controller.match('/api/lab/cost-models').forEach((r) => r.flush([]));
    controller.match('/api/lab/survival-presets').forEach((r) => r.flush([]));
    controller.match('/api/lab/lockbox').forEach((r) => r.flush(lockboxView()));
    controller
      .match((r) => r.url.startsWith('/api/market/instruments'))
      .forEach((r) => r.flush({ items: [], total: 0, limit: 500, offset: 0 }));
    // The compare section loads its list: draft-compare.spec.ts covers it.
    controller.match((r) => r.method === 'GET' && r.url.includes('/backtests?'));
    controller.match((r) => r.method === 'GET' && r.url.endsWith('/checks'));
    // The values follow a moment after the flow: flow-live.spec.ts covers them.
    controller.match((r) => r.url.endsWith('/flow/values'));
    // The final check reads its own state: final-check.spec.ts covers it.
    controller.match((r) => r.url.startsWith('/api/studio/drafts/') && r.url.endsWith('/lockbox'));
    controller.verify();
  });

  /** Run change detection and after-render hooks (whenStable would wait for background reads). */
  function render(): void {
    TestBed.inject(ApplicationRef).tick();
  }

  async function settle(): Promise<void> {
    for (let i = 0; i < 4; i++) {
      await tick(5);
      fixture.detectChanges();
    }
  }

  /** A rule draft opens as blocks: its flow, and the catalogue once. */
  async function openFlow(id: string, catalogue = true): Promise<void> {
    (await nextRequest(controller, `/api/studio/drafts/${id}/flow`)).flush(
      dipFlow({ draft_id: id }),
    );
    if (catalogue) (await nextRequest(controller, '/api/studio/blocks')).flush(CATALOGUE);
    await settle();
  }

  /** Opens a code draft in place of the rule draft. */
  async function openCode(source: string | null = 'class S: pass'): Promise<void> {
    fixture.componentRef.setInput('id', 'draft_code');
    fixture.detectChanges();
    (await nextRequest(controller, '/api/studio/drafts/draft_code')).flush(
      makeDraft({ id: 'draft_code', kind: 'code', source_code: source, spec: {} }),
    );
    await settle();
  }

  function button(text: string): HTMLButtonElement {
    return [...el.querySelectorAll<HTMLButtonElement>('button')].find((b) =>
      b.textContent?.includes(text),
    )!;
  }

  it('says a chat created the draft, with a link back to it (CHAT-TOOL-10)', async () => {
    const req = await nextRequest(controller, '/api/assistant/created-objects');
    expect(req.request.urlWithParams).toContain('kind=strategy_draft');
    req.flush([
      {
        kind: 'strategy_draft',
        objectId: 'draft_abc123',
        conversationId: 'cnv_7',
        conversationTitle: 'RSI idea',
        toolCallId: 'd1',
        createdAt: '2026-12-19T10:00:00Z',
      },
    ]);
    await settle();
    const origin = el.querySelector('app-page-header app-assistant-origin')!;
    expect(origin.textContent).toContain('Created by assistant');
    expect(origin.querySelector('a')!.getAttribute('href')).toBe('/assistant/cnv_7');
  });

  it('shows a missing draft as gone, with a way back and no retry', async () => {
    fixture.componentRef.setInput('id', 'missing-draft');
    fixture.detectChanges();
    (await nextRequest(controller, '/api/studio/drafts/missing-draft')).flush(
      { detail: "no draft with id 'missing-draft'" },
      { status: 404, statusText: 'Not Found' },
    );
    await settle();
    expect(el.textContent).toContain('This draft no longer exists');
    expect(el.textContent).not.toContain('Try again');
    const back = [...el.querySelectorAll('a')].find(
      (a) => a.textContent?.trim() === 'Back to drafts',
    );
    expect(back?.classList).toContain('btn');
  });

  it('opens a rule draft on its map, with nothing to save (REQ-FLOW-MAP-1)', async () => {
    expect(el.querySelector('h1')?.textContent).toContain('RSI dip buyer');
    // The map's code loads on its own.
    for (let i = 0; i < 100 && !el.querySelector('app-flow-map .block'); i++) await settle();
    expect(el.querySelector('app-flow-build app-flow-map .block')).not.toBeNull();
    expect(el.querySelector('app-rule-builder')).toBeNull();
    expect(el.querySelector('.save-state')?.textContent).toContain('Saved');
    expect(el.querySelector('#tab-build .tab-badge')).toBeNull();
  });

  it('a change saves at once and Undo in the top bar takes it back (REQ-FLOW-MAP-6, REQ-FLOW-PHONE-1)', async () => {
    const undo = el.querySelector<HTMLButtonElement>('.undo-bar .undo')!;
    expect(undo.disabled).toBe(true);
    const interval = el.querySelector<HTMLSelectElement>('#flow-interval')!;
    interval.value = '1w';
    interval.dispatchEvent(new Event('change'));
    const req = await nextRequest(controller, EDITS, 'POST');
    expect(req.request.body).toEqual({
      revision: 'rev1',
      edits: [{ op: 'set_interval', interval: '1w' }],
    });
    req.flush(saved(dipFlow(), [{ op: 'set_interval', interval: '1d' }]));
    await settle();
    expect(undo.disabled).toBe(false);
    expect(undo.getAttribute('aria-label')).toBe('Undo: how long each candle is');
    // Nothing goes through the old rules PATCH.
    expect(controller.match((r) => r.method === 'PATCH')).toEqual([]);

    undo.click();
    const back = await nextRequest(controller, EDITS, 'POST');
    expect((back.request.body as { edits: unknown }).edits).toEqual([
      { op: 'set_interval', interval: '1d' },
    ]);
    back.flush(saved(dipFlow(), [{ op: 'set_interval', interval: '1w' }]));
    await settle();
    expect(el.querySelector<HTMLButtonElement>('.undo-bar .redo')!.disabled).toBe(false);
  });

  it('counts the steps to fix on the Build tab and on the Test tab', async () => {
    const flow = dipFlow();
    flow.check = {
      ...flow.check,
      ready: false,
      rules: null,
      problems: [
        {
          code: 'x',
          blocks: ['buy'],
          field: 'all',
          weight: 'unfinished',
          message: { en: 'This rule has no condition yet.', el: 'x' },
          fix: { text: { en: 'Add a condition.', el: 'y' }, edits: [] },
        },
      ],
    };
    (
      fixture.componentInstance as unknown as { flow: { flow: { set(f: unknown): void } } }
    ).flow.flow.set(flow);
    await settle();
    expect(el.querySelector('#tab-build .tab-badge')?.textContent?.trim()).toBe('1');
    expect(button('Check on sample data').disabled).toBe(true);
    expect(el.querySelector('#panel-test')?.textContent).toContain('One step needs setting up.');
  });

  it('names the blocks that are not used on the Test tab, before a test (REQ-FLOW-WIRE-5)', async () => {
    const flow = dipFlow();
    flow.check = { ...flow.check, unused: ['sma50'] };
    (
      fixture.componentInstance as unknown as { flow: { flow: { set(f: unknown): void } } }
    ).flow.flow.set(flow);
    await settle();
    expect(el.querySelector('#panel-test')?.textContent).toContain(
      'Not used, so this test leaves it out: Average price.',
    );
  });

  it('sends the hypothesis typed on the Test tab as one change (REQ-STRAT-STUDIO-23)', async () => {
    fixture.componentRef.setInput('tab', 'test');
    fixture.detectChanges();
    await settle();
    const box = el.querySelector('#t-hypothesis') as HTMLTextAreaElement;
    box.value = 'Forced sellers overshoot, then the price comes back.';
    box.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    const leaving = fixture.componentInstance.canLeave();
    const req = await nextRequest(controller, EDITS, 'POST');
    expect((req.request.body as { edits: unknown }).edits).toEqual([
      { op: 'set_text', hypothesis: 'Forced sellers overshoot, then the price comes back.' },
    ]);
    req.flush(saved(dipFlow(), [{ op: 'set_text', hypothesis: '' }]));
    expect(await leaving).toBe(true);
    expect(confirm).not.toHaveBeenCalled();
  });

  /** Opens the rule draft `id` and leaves its steps on their way. */
  async function openWithoutSteps(id: string) {
    fixture.componentRef.setInput('id', id);
    fixture.detectChanges();
    (await nextRequest(controller, `/api/studio/drafts/${id}`)).flush(makeDraft({ id }));
    await settle();
    return nextRequest(controller, `/api/studio/drafts/${id}/flow`);
  }
  const ensureSaved = () =>
    (fixture.componentInstance as unknown as { ensureSaved: () => Promise<boolean> }).ensureSaved();

  it('a press before the steps are read waits for them instead of doing nothing', async () => {
    const steps = await openWithoutSteps('draft_slow');
    let answer: boolean | null = null;
    const pressed = ensureSaved().then((ok) => (answer = ok));
    await settle();
    expect(answer).toBeNull();
    steps.flush(dipFlow({ draft_id: 'draft_slow' }));
    expect(await pressed).toBe(true);
  });

  it('a press says so when the steps cannot be read, and leaving asks nothing', async () => {
    const steps = await openWithoutSteps('draft_gone');
    expect(await fixture.componentInstance.canLeave()).toBe(true);
    const error = vi.spyOn(TestBed.inject(ToastService), 'error');
    const pressed = ensureSaved();
    steps.flush(
      { title: 'Server error', status: 500, detail: 'down' },
      { status: 500, statusText: 'Server Error' },
    );
    expect(await pressed).toBe(false);
    expect(error).toHaveBeenCalledWith(
      expect.any(String),
      'Could not open the steps of this strategy',
    );
  });

  it('asks before leaving only when a change could not be saved', async () => {
    expect(await fixture.componentInstance.canLeave()).toBe(true);
    fixture.componentRef.setInput('tab', 'test');
    fixture.detectChanges();
    await settle();
    const box = el.querySelector('#t-hypothesis') as HTMLTextAreaElement;
    box.value = 'Lost words';
    box.dispatchEvent(new Event('input'));
    confirm.mockResolvedValueOnce(false);
    const staying = fixture.componentInstance.canLeave();
    (await nextRequest(controller, EDITS, 'POST')).flush(
      { title: 'Server error', status: 500, detail: 'down' },
      { status: 500, statusText: 'Server Error' },
    );
    expect(await staying).toBe(false);
    expect(confirm).toHaveBeenCalled();
  });

  describe('code drafts save while typing (UX-05)', () => {
    const page = () =>
      fixture.componentInstance as unknown as { save(): Promise<boolean>; dirty(): boolean };

    function type(value: string): void {
      const source = el.querySelector('#code-source') as HTMLTextAreaElement;
      source.value = value;
      source.dispatchEvent(new Event('input'));
      fixture.detectChanges();
    }

    it('saves an edit on its own, and keeps one typed during the save (REQ-STRAT-STUDIO-14)', async () => {
      await openCode();
      type('First');
      const req = await nextRequest(
        controller,
        '/api/studio/drafts/draft_code',
        'PATCH',
        AUTOSAVE_MS + 2000,
      );
      expect((req.request.body as { source_code: string }).source_code).toBe('First');
      type('Second');
      req.flush(makeDraft({ id: 'draft_code', kind: 'code', source_code: 'First', spec: {} }));
      await settle();
      expect(page().dirty()).toBe(true);
      const rest = await nextRequest(
        controller,
        '/api/studio/drafts/draft_code',
        'PATCH',
        AUTOSAVE_MS + 2000,
      );
      expect((rest.request.body as { source_code: string }).source_code).toBe('Second');
      rest.flush(makeDraft({ id: 'draft_code', kind: 'code', source_code: 'Second', spec: {} }));
      await settle();
      expect(page().dirty()).toBe(false);
    });

    it('keeps the edit and says so when a save fails, and saves it on Retry', async () => {
      await openCode();
      type('Offline edit');
      const saving = page().save();
      (await nextRequest(controller, '/api/studio/drafts/draft_code', 'PATCH')).flush(
        { title: 'Server error', status: 500, detail: 'the disk is full' },
        { status: 500, statusText: 'Server Error' },
      );
      expect(await saving).toBe(false);
      await settle();
      const bar = el.querySelector('.save-bar')!;
      expect(bar.querySelector('[role=alert]')!.textContent).toContain('still on this page');
      await tick(AUTOSAVE_MS + 200);
      expect(controller.match((r) => r.method === 'PATCH')).toEqual([]);
      bar.querySelector<HTMLButtonElement>('.btn-primary')!.click();
      const again = await nextRequest(controller, '/api/studio/drafts/draft_code', 'PATCH');
      expect((again.request.body as { source_code: string }).source_code).toBe('Offline edit');
      again.flush(
        makeDraft({ id: 'draft_code', kind: 'code', source_code: 'Offline edit', spec: {} }),
      );
      await settle();
      expect(el.querySelector('.save-bar')).toBeNull();
    });

    describe('the draft changed somewhere else (REQ-FLOW-VER-2)', () => {
      // A rule draft changes through its blocks, whose edits name their own
      // revision (flow-editor.spec.ts). A code draft saves with base_revision.
      const MOVED = {
        title: 'Conflict',
        status: 409,
        detail: 'The draft was changed somewhere else since you opened it.',
        code: 'draft_moved',
      };
      const URL = '/api/studio/drafts/draft_code';

      async function refuse(): Promise<void> {
        await openCode();
        type('Mine');
        const saving = page().save();
        const req = await nextRequest(controller, URL, 'PATCH');
        expect((req.request.body as { base_revision: number }).base_revision).toBe(1);
        req.flush(MOVED, { status: 409, statusText: 'Conflict' });
        expect(await saving).toBe(false);
        await settle();
      }
      const choice = (text: string) =>
        [...el.querySelectorAll<HTMLButtonElement>('.save-bar.moved button')].find(
          (b) => b.textContent?.trim() === text,
        )!;

      it('keeps the edits, saves nothing more and offers both choices', async () => {
        await refuse();
        expect(el.querySelector('.save-bar [role=alert]')!.textContent).toContain(
          'changed somewhere else',
        );
        expect((el.querySelector('#code-source') as HTMLTextAreaElement).value).toBe('Mine');
        type('Mine again');
        await tick(AUTOSAVE_MS + 200);
        expect(controller.match((r) => r.method === 'PATCH')).toEqual([]);
        expect(choice('Keep mine as a copy')).toBeTruthy();
      });

      it('opens the newer one without them', async () => {
        await refuse();
        choice('Open the newer one').click();
        (await nextRequest(controller, URL)).flush(
          makeDraft({
            id: 'draft_code',
            kind: 'code',
            source_code: 'Theirs',
            spec: {},
            revision: 5,
          }),
        );
        await settle();
        expect((el.querySelector('#code-source') as HTMLTextAreaElement).value).toBe('Theirs');
        expect(el.querySelector('.save-bar')).toBeNull();
        type('On top');
        const saving = page().save();
        const next = await nextRequest(controller, URL, 'PATCH');
        expect((next.request.body as { base_revision: number }).base_revision).toBe(5);
        next.flush(
          makeDraft({
            id: 'draft_code',
            kind: 'code',
            source_code: 'On top',
            spec: {},
            revision: 6,
          }),
        );
        expect(await saving).toBe(true);
      });

      it('keeps them as a copy', async () => {
        const go = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
        await refuse();
        choice('Keep mine as a copy').click();
        const req = await nextRequest(controller, '/api/studio/drafts', 'POST');
        expect(req.request.body).toMatchObject({ kind: 'code', source_code: 'Mine' });
        expect((req.request.body as { name: string }).name).toContain('(my copy)');
        expect(req.request.body).not.toHaveProperty('copy_of');
        req.flush(makeDraft({ id: 'draft_copy', kind: 'code', source_code: 'Mine', spec: {} }));
        await settle();
        expect(go).toHaveBeenCalledWith(['/studio', 'draft_copy']);
        expect(page().dirty()).toBe(false);
      });
    });

    it('a rename waits for the save before it and starts from its revision', async () => {
      await openCode();
      type('Rules');
      const saving = page().save();
      const save = await nextRequest(controller, '/api/studio/drafts/draft_code', 'PATCH');
      const p = fixture.componentInstance as unknown as {
        nameDraft: { set(v: string): void };
        rename(): Promise<void>;
      };
      p.nameDraft.set('New name');
      const renaming = p.rename();
      await tick(5);
      expect(controller.match((r) => r.method === 'PATCH')).toEqual([]);
      save.flush(
        makeDraft({ id: 'draft_code', kind: 'code', source_code: 'Rules', spec: {}, revision: 2 }),
      );
      await saving;
      const rename = await nextRequest(controller, '/api/studio/drafts/draft_code', 'PATCH');
      expect(rename.request.body).toEqual({ name: 'New name', base_revision: 2 });
      rename.flush(
        makeDraft({
          id: 'draft_code',
          kind: 'code',
          source_code: 'Rules',
          spec: {},
          name: 'New name',
          revision: 3,
        }),
      );
      await renaming;
    });

    it('two save() calls send one PATCH', async () => {
      await openCode();
      type('Once');
      const a = page().save();
      const b = page().save();
      const req = await nextRequest(controller, '/api/studio/drafts/draft_code', 'PATCH');
      await tick(5);
      expect(controller.match((r) => r.method === 'PATCH')).toEqual([]);
      req.flush(makeDraft({ id: 'draft_code', kind: 'code', source_code: 'Once', spec: {} }));
      expect(await a).toBe(true);
      expect(await b).toBe(true);
    });
  });

  it('shows no performance figure and no count while editing (REQ-FLOW-HONEST-1, -5)', async () => {
    // The strategy is open as blocks, ready to change.
    expect(el.querySelector('app-flow-map .block, app-flow-steps .step-main')).not.toBeNull();
    for (const at of ['app-page-header', '#panel-build']) {
      const text = el.querySelector(at)!.textContent!;
      for (const word of ['Sharpe', 'Yearly return', 'Win rate', 'checked', 'can be tuned'])
        expect(text, `${at} ${word}`).not.toContain(word);
    }
    // Opening and reading the blocks writes nothing.
    expect(controller.match((r) => r.method === 'POST')).toEqual([]);
  });

  it('opens the Test tab from ?tab=test ("Test again", NB-09)', async () => {
    fixture.componentRef.setInput('tab', 'test');
    fixture.detectChanges();
    await settle();
    expect(el.querySelector('#tab-test')?.getAttribute('aria-selected')).toBe('true');
  });

  it('a registered draft shows the note (UX-63)', async () => {
    expect(el.querySelector('#registered-note')).toBeNull();
    fixture.componentRef.setInput('id', 'draft_reg');
    fixture.detectChanges();
    (await nextRequest(controller, '/api/studio/drafts/draft_reg')).flush(
      makeDraft({
        id: 'draft_reg',
        status: 'registered',
        registered_strategy_id: 'rule_rsi_v1',
        strategy_status: 'shadow',
      }),
    );
    await openFlow('draft_reg', false);
    const note = el.querySelector('#panel-build #registered-note');
    expect(note?.textContent).toContain('no longer change');
    expect(note?.querySelector('a')?.getAttribute('href')).toBe('/strategies/rule_rsi_v1');
  });

  describe('rename focus (UI-21)', () => {
    const renameButton = () => el.querySelector<HTMLButtonElement>('#draft-rename-button')!;

    it('focuses the name field after render and Cancel returns focus to Rename', async () => {
      renameButton().click();
      render();
      expect(document.activeElement?.id).toBe('draft-rename');
      const cancel = [...el.querySelectorAll<HTMLButtonElement>('.rename button')].find(
        (b) => b.textContent?.trim() === 'Cancel',
      )!;
      cancel.click();
      render();
      expect(el.querySelector('form.rename')).toBeNull();
      expect(document.activeElement).toBe(renameButton());
    });

    it('returns focus to Rename after saving the new name, and reads the steps again', async () => {
      renameButton().click();
      render();
      const input = el.querySelector<HTMLInputElement>('#draft-rename')!;
      input.value = 'Dip buyer v2';
      input.dispatchEvent(new Event('input'));
      fixture.detectChanges();
      (el.querySelector('form.rename') as HTMLFormElement).dispatchEvent(new Event('submit'));
      const req = await nextRequest(controller, '/api/studio/drafts/draft_abc123', 'PATCH');
      req.flush(makeDraft({ name: 'Dip buyer v2' }));
      // The name is part of the blocks: their revision changed.
      (await nextRequest(controller, '/api/studio/drafts/draft_abc123/flow')).flush(
        dipFlow({ revision: 'rev2' }),
      );
      await settle();
      render();
      expect(el.querySelector('h1')?.textContent).toContain('Dip buyer v2');
      expect(document.activeElement).toBe(renameButton());
    });

    it('waits for a block change on its way before it renames, so neither is lost', async () => {
      const page = fixture.componentInstance as unknown as {
        flow: { apply(edits: unknown[]): Promise<boolean> };
        nameDraft: { set(v: string): void };
        rename(): Promise<void>;
      };
      const change = page.flow.apply([{ op: 'set_interval', interval: '1w' }]);
      const edit = await nextRequest(controller, EDITS, 'POST');
      page.nameDraft.set('Dip buyer v2');
      const renaming = page.rename();
      await tick(5);
      // The rename would move the revision under the change on its way.
      expect(controller.match((r) => r.method === 'PATCH')).toEqual([]);
      edit.flush(saved(dipFlow(), [{ op: 'set_interval', interval: '1d' }], 'rev2'));
      expect(await change).toBe(true);
      const req = await nextRequest(controller, '/api/studio/drafts/draft_abc123', 'PATCH');
      req.flush(makeDraft({ name: 'Dip buyer v2' }));
      (await nextRequest(controller, '/api/studio/drafts/draft_abc123/flow')).flush(
        dipFlow({ revision: 'rev3' }),
      );
      await renaming;
      await settle();
    });
  });

  it.each([true, false])(
    'shows the raw error of a failed check to admins only (%s)',
    async (admin) => {
      vi.spyOn(TestBed.inject(SessionService), 'isAdmin').mockReturnValue(admin);
      button('Check on sample data').click();
      const message = 'Failed while scoring the sample data: KeyError on line 3 of the code.';
      (await nextRequest(controller, '/api/studio/drafts/draft_abc123/validate', 'POST')).flush({
        valid: false,
        issues: [],
        smoke: {
          ok: false,
          data: 'sample',
          tickers: ['SAMPLE'],
          evaluations: 0,
          signals: 0,
          errors: [message],
        },
        error_detail: 'KeyError: /srv/private',
      } satisfies DraftValidation);
      await settle();
      expect(el.textContent).toContain(message);
      expect(el.textContent?.includes('/srv/private')).toBe(admin);
    },
  );

  it('shows the history the steps need and the short history warnings (REQ-STRAT-CAT-16)', async () => {
    button('Check on sample data').click();
    const warning =
      'AAA.US has 20 1d bars, and these rules need 50 before they can act. Load more history or use shorter indicators.';
    (await nextRequest(controller, '/api/studio/drafts/draft_abc123/validate', 'POST')).flush({
      valid: true,
      issues: [],
      smoke: {
        ok: true,
        data: 'lake',
        tickers: ['AAA.US'],
        evaluations: 20,
        signals: 0,
        errors: [],
        required_history_bars: 50,
        warnings: [warning],
      },
    } satisfies DraftValidation);
    await settle();
    const text = (el.textContent ?? '').replace(/\s+/g, ' ');
    expect(text).toContain('These steps need 50 periods of history before they act.');
    expect(el.querySelector('.smoke .warning')?.textContent).toContain(warning);
  });

  it('says plainly that code strategies are off, with no server settings', async () => {
    await openCode(null);
    const text = el.textContent ?? '';
    expect(text).toContain('Code strategies are turned off on this server. Ask your admin.');
    expect(text).not.toContain('allow_code_strategies');
    expect(text).not.toContain('stonks serve');
    expect(text).not.toContain('[api]');
  });

  it('disables changes, rename and checks without lab.run', async () => {
    allowed.set(false);
    fixture.detectChanges();
    await settle();
    expect(el.querySelector<HTMLButtonElement>('#draft-rename-button')!.disabled).toBe(true);
    expect(button('Check on sample data').disabled).toBe(true);
    expect(el.querySelector('app-page-header')?.textContent).toContain('Traders and admins only.');
    expect(el.querySelector<HTMLButtonElement>('.undo-bar .undo')!.disabled).toBe(true);
    expect(el.querySelector('.lane-add')).toBeNull();
    expect(el.querySelector('app-flow-map .add-btn')).toBeNull();
    expect(el.querySelector<HTMLSelectElement>('#flow-interval')!.disabled).toBe(true);
  });
});
