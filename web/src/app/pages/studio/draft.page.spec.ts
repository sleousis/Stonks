import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ApplicationRef, signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import type { DraftValidation } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { provideFakeChart } from '../../../testing/fake-chart';
import { nextRequest, tick } from '../../../testing/http';
import { lockboxView } from '../../../testing/lab-fixtures';
import { RSI_TEMPLATE_SPEC, SCHEMA, makeDraft } from '../../../testing/studio-fixtures';
import { AUTOSAVE_MS, DraftPage } from './draft.page';

const VALID: DraftValidation = { valid: true, issues: [] };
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
    (await nextRequest(controller, '/api/studio/schema')).flush(SCHEMA);
    await settle();
  });

  afterEach(() => {
    allowed.set(true);
    // The test and ship tabs load reference data in the background.
    controller
      .match((r) => r.url.endsWith('/jobs'))
      .forEach((r) => r.flush({ backtest: null, lab_run: null }));
    controller.match('/api/lab/cost-models').forEach((r) => r.flush([]));
    controller.match('/api/lab/survival-presets').forEach((r) => r.flush([]));
    controller.match('/api/lab/lockbox').forEach((r) => r.flush(lockboxView()));
    controller
      .match((r) => r.url.startsWith('/api/market/instruments'))
      .forEach((r) => r.flush({ items: [], total: 0, limit: 500, offset: 0 }));
    // The compare section loads its list: draft-compare.spec.ts covers it.
    controller.match((r) => r.method === 'GET' && r.url.includes('/backtests?'));
    controller.match((r) => r.method === 'GET' && r.url.endsWith('/checks'));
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

  /** Answer the debounced background validation. */
  async function answerValidation(result: DraftValidation): Promise<unknown> {
    const req = await nextRequest(controller, '/api/studio/spec/validate', 'POST', 2000);
    req.flush(result);
    await settle();
    return req.request.body;
  }

  it('shows a missing draft as gone, with a way back and no retry', async () => {
    await answerValidation(VALID);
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

  it('validates the spec against the API and shows it as valid', async () => {
    const body = (await answerValidation(VALID)) as { spec: unknown };
    expect(body.spec).toEqual({ ...RSI_TEMPLATE_SPEC, description: '' });
    expect(el.querySelector('h1')?.textContent).toContain('RSI dip buyer');
    expect(el.textContent).toContain('Valid');
  });

  it('maps API validation issues to the exact fields and lists them', async () => {
    await answerValidation({
      valid: false,
      issues: [
        { path: 'entry.conditions[0].right.value', message: 'Input should be a finite number' },
        { path: 'sizing.max_positions', message: 'Input should be less than or equal to 100' },
      ],
    });

    expect(el.textContent).toContain('2 problems');
    const summary = el.querySelector('.issues') as HTMLElement;
    expect(summary.textContent).toContain('entry › condition 1 › right › value');
    expect(summary.textContent).toContain('less than or equal to 100');

    const maxPos = el.querySelector('#rb-max-pos') as HTMLInputElement;
    expect(maxPos.getAttribute('aria-invalid')).toBe('true');
    const cond = el.querySelector('[data-node="entry.conditions[0]"]') as HTMLElement;
    expect(cond.textContent).toContain('finite number');

    // "Go to field" focuses the control the issue points at.
    const link = [...summary.querySelectorAll('button')].find((b) =>
      b.textContent?.includes('max_positions'),
    );
    link?.click();
    expect(document.activeElement).toBe(maxPos);
  });

  it('saves an edit on its own, without a click or a toast (REQ-STRAT-STUDIO-14)', async () => {
    await answerValidation(VALID);
    const period = el.querySelector('#rb-ind-period-0') as HTMLInputElement;
    period.value = '10';
    period.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    const req = await nextRequest(
      controller,
      '/api/studio/drafts/draft_abc123',
      'PATCH',
      AUTOSAVE_MS + 2000,
    );
    const sent = req.request.body as { spec: { indicators: { period?: number }[] } };
    expect(sent.spec.indicators[0].period).toBe(10);
    req.flush(makeDraft({ spec: sent.spec }));
    await settle();
    expect(el.querySelector('.save-bar')).toBeNull();
    expect(el.querySelector('.save-btn')?.textContent).toContain('Saved');
    controller.match('/api/studio/spec/validate').forEach((r) => r.flush(VALID));
  });

  describe('saving while typing (UX-05)', () => {
    const page = () =>
      fixture.componentInstance as unknown as {
        save(): Promise<boolean>;
        dirty(): boolean;
      };

    async function editName(value: string): Promise<void> {
      const name = el.querySelector('#rb-name') as HTMLInputElement;
      name.value = value;
      name.dispatchEvent(new Event('input'));
      fixture.detectChanges();
    }

    it('edit during save keeps dirty true', async () => {
      await answerValidation(VALID);
      await editName('First');
      const saving = page().save();
      const req = await nextRequest(controller, '/api/studio/drafts/draft_abc123', 'PATCH');
      expect((req.request.body as { spec: { name: string } }).spec.name).toBe('First');
      // The trader keeps typing while the request is in flight.
      await editName('Second');
      req.flush(makeDraft({ spec: (req.request.body as { spec: Record<string, unknown> }).spec }));
      expect(await saving).toBe(true);
      await settle();
      expect(page().dirty()).toBe(true);
      // The rest saves on its own.
      const rest = await nextRequest(
        controller,
        '/api/studio/drafts/draft_abc123',
        'PATCH',
        AUTOSAVE_MS + 2000,
      );
      const spec = (rest.request.body as { spec: Record<string, unknown> }).spec;
      expect(spec['name']).toBe('Second');
      rest.flush(makeDraft({ spec }));
      await settle();
      expect(page().dirty()).toBe(false);
      controller.match('/api/studio/spec/validate').forEach((r) => r.flush(VALID));
    });

    it('keeps the edit and says so when a save fails, and saves it on Retry', async () => {
      await answerValidation(VALID);
      await editName('Offline edit');
      const saving = page().save();
      (await nextRequest(controller, '/api/studio/drafts/draft_abc123', 'PATCH')).flush(
        { title: 'Server error', status: 500, detail: 'the disk is full' },
        { status: 500, statusText: 'Server Error' },
      );
      expect(await saving).toBe(false);
      await settle();
      const bar = el.querySelector('.save-bar')!;
      expect(bar.querySelector('[role=alert]')!.textContent).toContain('still on this page');
      expect((el.querySelector('#rb-name') as HTMLInputElement).value).toBe('Offline edit');
      // It does not keep sending the version that failed.
      await tick(AUTOSAVE_MS + 200);
      expect(controller.match((r) => r.method === 'PATCH')).toEqual([]);

      bar.querySelector<HTMLButtonElement>('.btn-primary')!.click();
      const again = await nextRequest(controller, '/api/studio/drafts/draft_abc123', 'PATCH');
      const spec = (again.request.body as { spec: Record<string, unknown> }).spec;
      expect(spec['name']).toBe('Offline edit');
      again.flush(makeDraft({ spec }));
      await settle();
      expect(el.querySelector('.save-bar')).toBeNull();
      controller.match('/api/studio/spec/validate').forEach((r) => r.flush(VALID));
    });

    it('keeps the hypothesis typed on the Test tab with the rules (REQ-STRAT-STUDIO-23)', async () => {
      await answerValidation(VALID);
      fixture.componentRef.setInput('tab', 'test');
      fixture.detectChanges();
      await settle();
      const box = el.querySelector('#t-hypothesis') as HTMLTextAreaElement;
      box.value = 'Forced sellers overshoot, then the price comes back.';
      box.dispatchEvent(new Event('input'));
      fixture.detectChanges();
      const saving = page().save();
      const req = await nextRequest(controller, '/api/studio/drafts/draft_abc123', 'PATCH');
      const spec = (req.request.body as { spec: Record<string, unknown> }).spec;
      expect(spec['hypothesis']).toBe('Forced sellers overshoot, then the price comes back.');
      req.flush(makeDraft({ spec }));
      expect(await saving).toBe(true);
      controller.match('/api/studio/spec/validate').forEach((r) => r.flush(VALID));
    });

    describe('the draft changed somewhere else (REQ-FLOW-VER-2)', () => {
      const MOVED = {
        title: 'Conflict',
        status: 409,
        detail: 'The draft was changed somewhere else since you opened it.',
        code: 'draft_moved',
      };

      async function refuse(): Promise<void> {
        await answerValidation(VALID);
        await editName('Mine');
        const saving = page().save();
        const req = await nextRequest(controller, '/api/studio/drafts/draft_abc123', 'PATCH');
        expect((req.request.body as { base_revision: number }).base_revision).toBe(1);
        req.flush(MOVED, { status: 409, statusText: 'Conflict' });
        expect(await saving).toBe(false);
        await settle();
      }
      const choice = (text: string) =>
        [...el.querySelectorAll<HTMLButtonElement>('.save-bar.moved button')].find(
          (b) => b.textContent?.trim() === text,
        )!;

      afterEach(() => {
        controller.match('/api/studio/spec/validate').forEach((r) => r.flush(VALID));
      });

      it('keeps the edits, saves nothing more and offers both choices', async () => {
        await refuse();
        expect(el.querySelector('.save-bar [role=alert]')!.textContent).toContain(
          'changed somewhere else',
        );
        expect((el.querySelector('#rb-name') as HTMLInputElement).value).toBe('Mine');
        await editName('Mine again');
        await tick(AUTOSAVE_MS + 200);
        expect(controller.match((r) => r.method === 'PATCH')).toEqual([]);
        expect(choice('Keep mine as a copy')).toBeTruthy();
      });

      it('opens the newer one without them', async () => {
        await refuse();
        choice('Open the newer one').click();
        const spec = { ...makeDraft().spec, name: 'Theirs' };
        (await nextRequest(controller, '/api/studio/drafts/draft_abc123')).flush(
          makeDraft({ spec, revision: 5 }),
        );
        await settle();
        expect((el.querySelector('#rb-name') as HTMLInputElement).value).toBe('Theirs');
        expect(el.querySelector('.save-bar')).toBeNull();
        await editName('On top');
        const saving = page().save();
        const next = await nextRequest(controller, '/api/studio/drafts/draft_abc123', 'PATCH');
        expect((next.request.body as { base_revision: number }).base_revision).toBe(5);
        next.flush(
          makeDraft({
            spec: (next.request.body as { spec: Record<string, unknown> }).spec,
            revision: 6,
          }),
        );
        expect(await saving).toBe(true);
      });

      it('keeps them as a copy that shares the count', async () => {
        const go = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
        await refuse();
        choice('Keep mine as a copy').click();
        const req = await nextRequest(controller, '/api/studio/drafts', 'POST');
        expect(req.request.body).toMatchObject({
          name: 'RSI dip buyer (my copy)',
          kind: 'rule',
          copy_of: 'draft_abc123',
          spec: { name: 'Mine' },
        });
        req.flush(makeDraft({ id: 'draft_copy', name: 'RSI dip buyer (my copy)' }));
        await settle();
        expect(go).toHaveBeenCalledWith(['/studio', 'draft_copy']);
        expect(page().dirty()).toBe(false);
      });
    });

    it('a rename waits for the save before it and starts from its revision', async () => {
      await answerValidation(VALID);
      await editName('Rules');
      const saving = page().save();
      const save = await nextRequest(controller, '/api/studio/drafts/draft_abc123', 'PATCH');
      const p = fixture.componentInstance as unknown as {
        nameDraft: { set(v: string): void };
        rename(): Promise<void>;
      };
      p.nameDraft.set('New name');
      const renaming = p.rename();
      await tick(5);
      expect(controller.match((r) => r.method === 'PATCH')).toEqual([]);
      const spec = (save.request.body as { spec: Record<string, unknown> }).spec;
      save.flush(makeDraft({ spec, revision: 2 }));
      await saving;
      const rename = await nextRequest(controller, '/api/studio/drafts/draft_abc123', 'PATCH');
      expect(rename.request.body).toEqual({ name: 'New name', base_revision: 2 });
      rename.flush(makeDraft({ spec, name: 'New name', revision: 3 }));
      await renaming;
      controller.match('/api/studio/spec/validate').forEach((r) => r.flush(VALID));
    });

    it('two save() calls send one PATCH', async () => {
      await answerValidation(VALID);
      await editName('Once');
      const a = page().save();
      const b = page().save();
      const req = await nextRequest(controller, '/api/studio/drafts/draft_abc123', 'PATCH');
      await tick(5);
      expect(controller.match((r) => r.method === 'PATCH')).toEqual([]);
      req.flush(makeDraft({ spec: (req.request.body as { spec: Record<string, unknown> }).spec }));
      expect(await a).toBe(true);
      expect(await b).toBe(true);
      await settle();
      expect(page().dirty()).toBe(false);
      controller.match('/api/studio/spec/validate').forEach((r) => r.flush(VALID));
    });
  });

  it('shows no performance figure and no count while editing (REQ-FLOW-HONEST-1, -5)', async () => {
    await answerValidation(VALID);
    const period = el.querySelector('#rb-ind-period-0') as HTMLInputElement;
    period.value = '9';
    period.dispatchEvent(new Event('change'));
    await settle();
    for (const at of ['app-page-header', '#panel-build']) {
      const text = el.querySelector(at)!.textContent!;
      for (const word of ['Sharpe', 'Yearly return', 'Win rate', 'checked', 'can be tuned'])
        expect(text, `${at} ${word}`).not.toContain(word);
    }
    // The only writes an edit makes are the save and the check of the rules.
    const posts = controller.match((r) => r.method === 'POST');
    expect(posts.every((r) => r.request.url.endsWith('/spec/validate'))).toBe(true);
  });

  it('opens the Test tab from ?tab=test ("Test again", NB-09)', async () => {
    await answerValidation(VALID);
    fixture.componentRef.setInput('tab', 'test');
    fixture.detectChanges();
    await settle();
    expect(el.querySelector('#tab-test')?.getAttribute('aria-selected')).toBe('true');
  });

  it('a registered draft shows the note (UX-63)', async () => {
    await answerValidation(VALID);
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
    await settle();
    const note = el.querySelector('#panel-build #registered-note');
    expect(note?.textContent).toContain('no longer change');
    expect(note?.querySelector('a')?.getAttribute('href')).toBe('/strategies/rule_rsi_v1');
    await answerValidation(VALID);
  });

  it('asks to sign in again, in plain words, when the rule check is refused (UX-63)', async () => {
    const req = await nextRequest(controller, '/api/studio/spec/validate', 'POST', 2000);
    req.flush({ detail: 'no' }, { status: 401, statusText: 'Unauthorized' });
    await settle();
    const text = el.textContent ?? '';
    expect(text).not.toContain('API token');
    expect(text).toContain('Sign in again to check the rules');
  });

  it('saves before leaving, and asks only when that fails', async () => {
    await answerValidation(VALID);
    expect(await fixture.componentInstance.canLeave()).toBe(true);
    const name = el.querySelector('#rb-name') as HTMLInputElement;
    const type = (value: string) => {
      name.value = value;
      name.dispatchEvent(new Event('input'));
      fixture.detectChanges();
    };
    type('Kept');
    const leaving = fixture.componentInstance.canLeave();
    const req = await nextRequest(controller, '/api/studio/drafts/draft_abc123', 'PATCH');
    req.flush(makeDraft({ spec: (req.request.body as { spec: Record<string, unknown> }).spec }));
    expect(await leaving).toBe(true);
    expect(confirm).not.toHaveBeenCalled();

    type('Lost');
    confirm.mockResolvedValueOnce(false);
    const staying = fixture.componentInstance.canLeave();
    (await nextRequest(controller, '/api/studio/drafts/draft_abc123', 'PATCH')).flush(
      { title: 'Server error', status: 500, detail: 'down' },
      { status: 500, statusText: 'Server Error' },
    );
    expect(await staying).toBe(false);
    expect(confirm).toHaveBeenCalled();
    await settle();
    controller.match('/api/studio/spec/validate').forEach((r) => r.flush(VALID));
  });

  describe('rename focus (UI-21)', () => {
    const renameButton = () => el.querySelector<HTMLButtonElement>('#draft-rename-button')!;

    it('focuses the name field after render and Cancel returns focus to Rename', async () => {
      await answerValidation(VALID);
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

    it('returns focus to Rename after saving the new name', async () => {
      await answerValidation(VALID);
      renameButton().click();
      render();
      const input = el.querySelector<HTMLInputElement>('#draft-rename')!;
      input.value = 'Dip buyer v2';
      input.dispatchEvent(new Event('input'));
      fixture.detectChanges();
      (el.querySelector('form.rename') as HTMLFormElement).dispatchEvent(new Event('submit'));
      const req = await nextRequest(controller, '/api/studio/drafts/draft_abc123', 'PATCH');
      req.flush(makeDraft({ name: 'Dip buyer v2' }));
      await settle();
      render();
      expect(el.querySelector('h1')?.textContent).toContain('Dip buyer v2');
      expect(document.activeElement).toBe(renameButton());
    });
  });

  it.each([true, false])(
    'shows the raw error of a failed check to admins only (%s)',
    async (admin) => {
      await answerValidation(VALID);
      vi.spyOn(TestBed.inject(SessionService), 'isAdmin').mockReturnValue(admin);
      [...el.querySelectorAll<HTMLButtonElement>('button')]
        .find((b) => b.textContent?.includes('Check on sample data'))!
        .click();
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

  it('says plainly that code strategies are off, with no server settings', async () => {
    await answerValidation(VALID);
    fixture.componentRef.setInput('id', 'draft_code');
    fixture.detectChanges();
    (await nextRequest(controller, '/api/studio/drafts/draft_code')).flush(
      makeDraft({ id: 'draft_code', kind: 'code', source_code: null, spec: {} }),
    );
    await settle();
    const text = el.textContent ?? '';
    expect(text).toContain('Code strategies are turned off on this server. Ask your admin.');
    expect(text).not.toContain('allow_code_strategies');
    expect(text).not.toContain('stonks serve');
    expect(text).not.toContain('[api]');
  });

  it('disables save, rename and checks without lab.run, and skips background validation', async () => {
    await answerValidation(VALID);
    allowed.set(false);
    fixture.detectChanges();
    expect(el.querySelector<HTMLButtonElement>('#draft-rename-button')!.disabled).toBe(true);
    const check = [...el.querySelectorAll<HTMLButtonElement>('button')].find((b) =>
      b.textContent?.includes('Check on sample data'),
    )!;
    expect(check.disabled).toBe(true);
    expect(el.querySelector('app-page-header')?.textContent).toContain('Traders and admins only.');

    const name = el.querySelector('#rb-name') as HTMLInputElement;
    name.value = 'Changed';
    name.dispatchEvent(new Event('input'));
    await settle();
    await tick(500);
    expect(controller.match('/api/studio/spec/validate')).toEqual([]);
    expect((el.querySelector('.save-btn') as HTMLButtonElement).disabled).toBe(true);
    await tick(AUTOSAVE_MS + 200);
    expect(controller.match((r) => r.method === 'PATCH')).toEqual([]);
  });
});
