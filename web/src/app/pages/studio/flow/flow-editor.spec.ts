import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { provideApi } from '../../../api/provide-api';
import { CATALOGUE, dipFlow, saved } from '../../../../testing/block-fixtures';
import { nextRequest, tick } from '../../../../testing/http';
import { FlowEditor, UNDO_DEPTH } from './flow-editor';
import type { FlowEdit } from './flow-model';

const DRAFT = 'draft_abc123';
const FLOW_URL = `/api/studio/drafts/${DRAFT}/flow`;
const EDIT_URL = `${FLOW_URL}/edits`;

describe('FlowEditor', () => {
  let editor: FlowEditor;
  let controller: HttpTestingController;

  beforeEach(async () => {
    TestBed.configureTestingModule({
      providers: [...provideApi(), provideHttpClientTesting(), FlowEditor],
    });
    editor = TestBed.inject(FlowEditor);
    controller = TestBed.inject(HttpTestingController);
    const opening = editor.open(DRAFT);
    (await nextRequest(controller, FLOW_URL)).flush(dipFlow());
    (await nextRequest(controller, '/api/studio/blocks')).flush(CATALOGUE);
    await opening;
  });

  afterEach(() => controller.verify());

  /** Answers the next edit with `undo` and returns what was sent. */
  async function answer(undo: FlowEdit[], revision?: string) {
    const req = await nextRequest(controller, EDIT_URL, 'POST');
    const body = req.request.body as { revision: string; edits: FlowEdit[] };
    req.flush(saved(editor.flow()!, undo as never, revision ?? `${body.revision}+`));
    await tick();
    return body;
  }

  const SET: FlowEdit = { op: 'set_fields', id: 'rsi14', set: { period: 10 } };
  const BACK: FlowEdit = { op: 'set_fields', id: 'rsi14', set: { period: 14 } };

  it('sends a change on the revision it read, and keeps the edits that undo it', async () => {
    const done = editor.apply([SET], { label: 'length' });
    const sent = await answer([BACK]);
    expect(await done).toBe(true);
    expect(sent).toEqual({ revision: 'rev1', edits: [SET] });
    expect(editor.flow()!.revision).toBe('rev1+');
    expect(editor.canUndo()).toBe(true);
    expect(editor.undoLabel()).toBe('length');
    expect(editor.announcement()).toContain('Saved.');
  });

  it('settles only once the draft is read, so a press right after a reload is not lost', async () => {
    const opening = editor.open('draft_next');
    let settled = false;
    const waiting = editor.settled().then(() => (settled = true));
    (await nextRequest(controller, '/api/studio/drafts/draft_next/flow')).flush(
      dipFlow({ draft_id: 'draft_next' }),
    );
    expect(settled).toBe(false);
    await opening;
    await waiting;
    expect(editor.flow()?.draft_id).toBe('draft_next');
  });

  it('undoes with the server’s edits and does again with the edits it gives back (REQ-FLOW-MAP-6)', async () => {
    void editor.apply([SET], { label: 'length' });
    await answer([BACK]);

    const undone = editor.undo();
    const sentBack = await answer([SET]);
    expect(await undone).toBe(true);
    expect(sentBack.edits).toEqual([BACK]);
    expect(editor.canUndo()).toBe(false);
    expect(editor.canRedo()).toBe(true);

    const again = editor.redo();
    const sentAgain = await answer([BACK]);
    expect(await again).toBe(true);
    expect(sentAgain.edits).toEqual([SET]);
    expect(editor.canUndo()).toBe(true);
    expect(editor.canRedo()).toBe(false);
  });

  it('sends only the newest of a run of changes to one thing, as when an arrow key is held', async () => {
    const set = (period: number): FlowEdit => ({ op: 'set_fields', id: 'rsi14', set: { period } });
    const move = (period: number) =>
      editor.apply([set(period)], { label: 'length', join: 'rsi14.period' });
    const shown = () => editor.document()?.blocks?.find((b) => b.id === 'rsi14')?.set?.['period'];
    const first = move(11);
    await tick();
    // The first is on its way. The next two wait, and the page shows the newest at once.
    const later = [move(12), move(13)];
    expect(shown()).toBe(13);
    expect((await answer([BACK])).edits).toEqual([set(11)]);
    expect(shown()).toBe(13);
    expect((await answer([set(11)])).edits).toEqual([set(13)]);
    expect(await Promise.all([first, ...later])).toEqual([true, true, true]);
    expect(editor.undoDepth()).toBe(1);
  });

  it('keeps the order when an undo comes between two changes of one thing', async () => {
    const set = (period: number): FlowEdit => ({ op: 'set_fields', id: 'rsi14', set: { period } });
    void editor.apply([set(20)], { join: 'rsi14.period' });
    void editor.undo();
    void editor.apply([set(22)], { join: 'rsi14.period' });
    expect((await answer([BACK])).edits).toEqual([set(20)]);
    expect((await answer([set(20)])).edits).toEqual([BACK]);
    expect((await answer([BACK])).edits).toEqual([set(22)]);
  });

  it('joins a run of changes to one thing into one undo step', async () => {
    void editor.apply([SET], { label: 'length', join: 'rsi14.period' });
    await answer([BACK]);
    void editor.apply([{ ...SET, set: { period: 9 } }], { label: 'length', join: 'rsi14.period' });
    await answer([SET]);
    expect(editor.undoDepth()).toBe(1);
    void editor.undo();
    // One step goes all the way back to before the first change.
    expect((await answer([])).edits).toEqual([BACK]);
  });

  it('a change of many edits, as a group moved or a proposal taken, is one step (REQ-FLOW-MAP-6)', async () => {
    void editor.apply([SET, { op: 'set_text', name: 'New' }], { label: 'both' });
    await answer([BACK, { op: 'set_text', name: 'Old' }]);
    expect(editor.undoDepth()).toBe(1);
    void editor.undo();
    expect((await answer([])).edits).toEqual([BACK, { op: 'set_text', name: 'Old' }]);
  });

  it('keeps more than 100 steps', async () => {
    for (let i = 0; i < 120; i++) {
      void editor.apply([{ ...SET, set: { period: 20 + i } }], { label: `step ${i}` });
      await answer([BACK]);
    }
    expect(editor.undoDepth()).toBe(120);
    expect(UNDO_DEPTH).toBeGreaterThanOrEqual(100);
  });

  it('a new change clears what could be done again', async () => {
    void editor.apply([SET]);
    await answer([BACK]);
    void editor.undo();
    await answer([SET]);
    void editor.apply([{ op: 'set_text', name: 'X' }]);
    await answer([{ op: 'set_text', name: 'Y' }]);
    expect(editor.canRedo()).toBe(false);
  });

  it('sends changes one after another, each on the newest revision', async () => {
    void editor.apply([SET]);
    void editor.apply([BACK]);
    const first = await answer([BACK], 'r2');
    const second = await answer([SET], 'r3');
    expect(first.revision).toBe('rev1');
    expect(second.revision).toBe('r2');
  });

  it('a change refused keeps the flow and names the problems', async () => {
    const done = editor.apply([SET]);
    const req = await nextRequest(controller, EDIT_URL, 'POST');
    req.flush(
      {
        title: 'The strategy has problems',
        status: 422,
        detail: 'Length must be at least 2.',
        code: 'flow_refused',
        errors: [
          {
            code: 'too_small',
            blocks: ['rsi14'],
            field: 'period',
            weight: 'refused',
            message: { en: 'Length must be at least 2.', el: 'x' },
            fix: { text: { en: 'Use 2 or more.', el: 'y' }, edits: [] },
          },
        ],
      },
      { status: 422, statusText: 'Unprocessable' },
    );
    expect(await done).toBe(false);
    expect(editor.flow()!.revision).toBe('rev1');
    expect(editor.refusal()!.problems[0].field).toBe('period');
    expect(editor.canUndo()).toBe(false);
  });

  it('a change saved elsewhere first opens the newer version and says so', async () => {
    void editor.apply([SET]);
    await answer([BACK]);
    const done = editor.apply([BACK]);
    (await nextRequest(controller, EDIT_URL, 'POST')).flush(
      { title: 'The draft changed', status: 409, code: 'draft_changed', revision: 'other' },
      { status: 409, statusText: 'Conflict' },
    );
    (await nextRequest(controller, FLOW_URL)).flush(dipFlow({ revision: 'other' }));
    expect(await done).toBe(false);
    expect(editor.flow()!.revision).toBe('other');
    expect(editor.refusal()!.message).toContain('changed somewhere else');
    // Undo cannot cross into it: earlier ones come back from Versions.
    expect(editor.refusal()!.message).toContain('Versions');
    expect(editor.canUndo()).toBe(false);
  });

  it('keeps a change that met a server fault, and Retry sends it again (REQ-STRAT-STUDIO-14)', async () => {
    const done = editor.apply([SET], { label: 'length' });
    (await nextRequest(controller, EDIT_URL, 'POST')).flush(
      { title: 'Server error', status: 500, detail: 'the disk is full' },
      { status: 500, statusText: 'Server Error' },
    );
    expect(await done).toBe(false);
    expect(editor.retryable()?.edits).toEqual([SET]);
    // The change stays on the page meanwhile.
    expect(editor.document()!.blocks!.find((b) => b.id === 'rsi14')!.set).toEqual({ period: 10 });
    const again = editor.retry();
    expect((await answer([BACK])).edits).toEqual([SET]);
    expect(await again).toBe(true);
    expect(editor.retryable()).toBeNull();
    expect(editor.undoLabel()).toBe('length');
  });

  it('shows a change at once and builds the next on it before the answer comes', async () => {
    void editor.apply([SET]);
    const rsi = () => editor.document()!.blocks!.find((b) => b.id === 'rsi14')!;
    expect(rsi().set).toEqual({ period: 10 });
    void editor.apply([{ op: 'set_fields', id: 'rsi14', set: { period: null } }]);
    expect(rsi().set).toBeUndefined();
    await answer([BACK]);
    await answer([SET]);
    await editor.settled();
    // The server's answer wins once every change is answered.
    expect(rsi().set).toEqual({ period: 14 });
  });

  it('sends a change kept after a fault along with the next one', async () => {
    const done = editor.apply([SET]);
    (await nextRequest(controller, EDIT_URL, 'POST')).flush(
      { title: 'Server error', status: 500, detail: 'down' },
      { status: 500, statusText: 'Server Error' },
    );
    await done;
    const next: FlowEdit = { op: 'set_text', description: 'd' };
    void editor.apply([next]);
    expect((await answer([BACK])).edits).toEqual([SET, next]);
    expect(editor.retryable()).toBeNull();
  });

  it('a change already waiting when the one before meets a fault takes it along', async () => {
    const first = editor.apply([SET]);
    const next: FlowEdit = { op: 'set_text', description: 'd' };
    const second = editor.apply([next]);
    (await nextRequest(controller, EDIT_URL, 'POST')).flush(
      { title: 'Server error', status: 500, detail: 'down' },
      { status: 500, statusText: 'Server Error' },
    );
    expect(await first).toBe(false);
    // The failed change stays on the page while the next one is on its way.
    expect(editor.document()!.blocks!.find((b) => b.id === 'rsi14')!.set).toEqual({ period: 10 });
    expect((await answer([BACK])).edits).toEqual([SET, next]);
    expect(await second).toBe(true);
    expect(editor.retryable()).toBeNull();
  });

  it('a refused change sent with a kept one keeps the kept one for Retry', async () => {
    const failed = editor.apply([SET], { label: 'length' });
    (await nextRequest(controller, EDIT_URL, 'POST')).flush(
      { title: 'Server error', status: 500, detail: 'down' },
      { status: 500, statusText: 'Server Error' },
    );
    await failed;
    const bad: FlowEdit = { op: 'set_fields', id: 'rsi14', set: { period: -1 } };
    const refused = editor.apply([bad]);
    (await nextRequest(controller, EDIT_URL, 'POST')).flush(
      { title: 'The strategy has problems', status: 422, code: 'flow_refused', errors: [] },
      { status: 422, statusText: 'Unprocessable Entity' },
    );
    expect(await refused).toBe(false);
    // Nothing was saved, so the change that met the fault is still there to send.
    expect(editor.retryable()?.edits).toEqual([SET]);
    expect(editor.retryable()?.options.label).toBe('length');
    expect(editor.document()!.blocks!.find((b) => b.id === 'rsi14')!.set).toEqual({ period: 10 });
  });

  it('an undo keeps a change that met a fault for Retry', async () => {
    void editor.apply([{ op: 'set_text', name: 'X' }], { label: 'name' });
    await answer([{ op: 'set_text', name: 'Y' }]);
    const failed = editor.apply([SET]);
    (await nextRequest(controller, EDIT_URL, 'POST')).flush(
      { title: 'Server error', status: 500, detail: 'down' },
      { status: 500, statusText: 'Server Error' },
    );
    await failed;
    void editor.undo();
    expect((await answer([])).edits).toEqual([{ op: 'set_text', name: 'Y' }]);
    expect(editor.retryable()?.edits).toEqual([SET]);
  });
});
