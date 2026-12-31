import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, DeferBlockBehavior, TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { CATALOGUE, dipFlow } from '../../../testing/block-fixtures';
import { nextRequest, tick } from '../../../testing/http';
import type { FlowProposal } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { UndoHandover } from './flow/undo-later';
import { SuggestionPage, blockChanges } from './suggestion.page';

const ID = 'prop_abc123def456';
const URL = `/api/studio/proposals/${ID}`;
const both = (en: string) => ({ en, el: `${en} (el)` });

function suggestion(over: Partial<FlowProposal> = {}): FlowProposal {
  const flow = dipFlow();
  const before = flow.document;
  const after = structuredClone(before);
  after.blocks = after.blocks!.slice(1);
  after.blocks[0].set = { ...after.blocks[0].set, period: 7 };
  after.blocks.push({ ...before.blocks![1], id: 'fresh' });
  return {
    id: ID,
    draft_id: 'draft_abc123',
    status: 'open',
    name: 'Buy the dip',
    said_back: 'A shorter RSI',
    before,
    after,
    view: {},
    changes: [
      { kind: 'changed', text: both('RSI looks at 7 days'), block: after.blocks[0].id },
      { kind: 'removed', text: both('The list is gone'), block: before.blocks![0].id },
    ],
    chosen: [{ block: 'fresh', setting: 'period', text: both('Length 14') }],
    missing: [],
    check: { ...flow.check, problems: [] },
    out_of_date: false,
    created_at: '2026-12-31T10:00:00Z',
    decided_at: null,
    result_draft: null,
    ...over,
  };
}

describe('SuggestionPage (REQ-FLOW-AI-1, -2)', () => {
  let fixture: ComponentFixture<SuggestionPage>;
  let controller: HttpTestingController;
  let el: HTMLElement;

  async function open(p: FlowProposal | null): Promise<void> {
    TestBed.configureTestingModule({
      imports: [SuggestionPage],
      deferBlockBehavior: DeferBlockBehavior.Playthrough,
      providers: [...provideApi(), provideHttpClientTesting(), provideRouter([])],
    });
    controller = TestBed.inject(HttpTestingController);
    vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    fixture = TestBed.createComponent(SuggestionPage);
    fixture.componentRef.setInput('id', ID);
    fixture.detectChanges();
    el = fixture.nativeElement;
    const read = await nextRequest(controller, URL);
    if (p) read.flush(p);
    else read.flush({ title: 'Not Found' }, { status: 404, statusText: 'Not Found' });
    (await nextRequest(controller, '/api/studio/blocks')).flush(CATALOGUE);
    await tick(4);
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();
  }

  const mark = (id: string) =>
    el.querySelector(`app-flow-map [data-block="${id}"]`)?.getAttribute('data-change');

  it('tells what each block goes through', () => {
    const p = suggestion();
    const found = blockChanges(p);
    expect(found.get('fresh')).toBe('added');
    expect(found.get(p.after.blocks![0].id)).toBe('changed');
    expect(found.get(p.before.blocks![0].id)).toBe('removed');
    expect(found.has(p.before.blocks![2].id)).toBe(false);
  });

  it('draws the change on the map, and a removed block on the side before', async () => {
    const p = suggestion();
    await open(p);
    expect(el.textContent).toContain('Nothing changes until you accept it.');
    expect(el.textContent).toContain('A shorter RSI');
    expect(mark('fresh')).toBe('added');
    const gone = p.before.blocks![0].id;
    expect(mark(gone)).toBeUndefined();
    [...el.querySelectorAll<HTMLButtonElement>('button.row')]
      .find((b) => b.textContent!.includes('The list is gone'))!
      .click();
    fixture.detectChanges();
    expect(mark(gone)).toBe('removed');
  });

  it('accepts as one change and hands its undo to the draft page', async () => {
    await open(suggestion());
    el.querySelector<HTMLButtonElement>('#suggestion-accept')!.click();
    const undo = [{ op: 'remove_block', id: 'fresh' }];
    (await nextRequest(controller, `${URL}/accept`, 'POST')).flush({
      draft_id: 'draft_abc123',
      created: false,
      flow: { ...dipFlow(), revision: 'r2', undo },
    });
    await tick(4);
    expect(TestBed.inject(Router).navigate).toHaveBeenCalledWith(['/studio', 'draft_abc123']);
    const later = TestBed.inject(UndoHandover);
    expect(later.take('draft_abc123', 'r2')?.edits).toEqual(undo);
    expect(later.take('draft_abc123', 'r2')).toBeNull();
  });

  it('names what is missing, with nothing to accept', async () => {
    await open(suggestion({ missing: [both('news')], changes: [], chosen: [], draft_id: null }));
    expect(el.querySelector('h1')!.textContent).toContain('No block can do this yet');
    expect(el.textContent).toContain('Nothing simpler was put in its place.');
    expect(el.querySelector('#suggestion-accept')).toBeNull();
    expect(el.querySelector('app-flow-map')).toBeNull();
  });

  it('cannot accept on a strategy that changed since', async () => {
    await open(suggestion({ out_of_date: true }));
    expect(el.querySelector<HTMLButtonElement>('#suggestion-accept')!.disabled).toBe(true);
    expect(el.textContent).toContain('The strategy changed after this was suggested');
  });

  it('says so when the suggestion is gone', async () => {
    await open(null);
    expect(el.textContent).toContain('This suggestion no longer exists');
  });
});
