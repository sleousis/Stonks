import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ApplicationRef, Component, inject } from '@angular/core';
import {
  type ComponentFixture,
  DeferBlockBehavior,
  DeferBlockState,
  TestBed,
} from '@angular/core/testing';

import type { BlockCatalogue } from '../../../api/models';
import { provideApi } from '../../../api/provide-api';
import { CATALOGUE, dipFlow, saved } from '../../../../testing/block-fixtures';
import { nextRequest, tick } from '../../../../testing/http';
import { FlowBuild, VIEW_KEY } from './flow-build';
import { FlowEditor } from './flow-editor';
import { type FlowEdit, applyLocally, blocksOf } from './flow-model';

const DRAFT = 'draft_abc123';

@Component({
  selector: 'app-host',
  imports: [FlowBuild],
  providers: [FlowEditor],
  template: `<app-flow-build />`,
})
class Host {
  readonly editor = inject(FlowEditor);
}

/** The server's catalogue with one block no line of the console knows. */
function withMoon(): BlockCatalogue {
  const catalogue = structuredClone(CATALOGUE);
  const rsi = catalogue.blocks.find((b) => b.kind === 'measure.rsi')!;
  const [length] = structuredClone(rsi.settings);
  catalogue.blocks.push({
    ...structuredClone(rsi),
    kind: 'measure.moon',
    name: { en: 'Moon phase', el: 'Φάση σελήνης' },
    sentence: { en: 'How full the moon is that day.', el: 'Πόσο γεμάτο είναι το φεγγάρι.' },
    settings: [
      {
        ...length,
        name: 'tilt',
        label: { en: 'Tilt', el: 'Κλίση' },
        default: 3,
        minimum: 1,
        maximum: 9,
        unit: null,
        can_try: true,
      },
    ],
  });
  return catalogue;
}

describe('FlowBuild and the server’s blocks', () => {
  let fixture: ComponentFixture<Host>;
  let controller: HttpTestingController;
  let el: HTMLElement;

  async function setup(view: string, catalogue: BlockCatalogue, manual = false): Promise<void> {
    (globalThis as { matchMedia?: unknown }).matchMedia = () => ({
      matches: true,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    });
    localStorage.setItem(VIEW_KEY, view);
    TestBed.configureTestingModule({
      imports: [Host],
      providers: [...provideApi(), provideHttpClientTesting()],
      deferBlockBehavior: manual ? DeferBlockBehavior.Manual : DeferBlockBehavior.Playthrough,
    });
    controller = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(Host);
    el = fixture.nativeElement;
    const opening = fixture.componentInstance.editor.open(DRAFT);
    (await nextRequest(controller, `/api/studio/drafts/${DRAFT}/flow`)).flush(dipFlow());
    (await nextRequest(controller, '/api/studio/blocks')).flush(catalogue);
    await opening;
    await settle();
  }

  afterEach(() => {
    delete (globalThis as { matchMedia?: unknown }).matchMedia;
    localStorage.removeItem(VIEW_KEY);
    controller.match((r) => r.url.endsWith('/flow/values'));
    controller.verify();
  });

  async function settle(): Promise<void> {
    for (let i = 0; i < 4; i++) {
      await tick(2);
      fixture.detectChanges();
      TestBed.inject(ApplicationRef).tick();
    }
  }

  async function sent(): Promise<FlowEdit[]> {
    const url = `/api/studio/drafts/${DRAFT}/flow/edits`;
    const req = await nextRequest(controller, url, 'POST');
    const { edits } = req.request.body as { edits: FlowEdit[] };
    const flow = fixture.componentInstance.editor.flow()!;
    req.flush(saved({ ...flow, document: applyLocally(flow.document, edits) }, []));
    await settle();
    return edits;
  }

  function press(words: string, within: string): void {
    const all = [...el.querySelectorAll<HTMLButtonElement>(`${within} button`)];
    const found = all.find((b) => b.textContent!.includes(words));
    if (!found) throw new Error(`no ${words}: ${all.map((b) => b.textContent).join(' | ')}`);
    found.click();
  }

  it('shows a brand new block in the Add list, the steps, the words, the map and the settings (REQ-FLOW-BLOCK-1)', async () => {
    await setup('steps', withMoon());
    press('Add a measure', 'app-flow-steps');
    await settle();
    press('Moon phase', 'app-add-block');
    expect((await sent())[0]).toMatchObject({ op: 'add_block', block: { kind: 'measure.moon' } });

    expect(el.querySelector('app-flow-steps [data-block="moon"]')!.textContent).toContain(
      'Moon phase',
    );
    // Its settings, with their bounds and the range the lab may try.
    const form = el.querySelector<HTMLElement>('app-block-form')!;
    expect(form.textContent).toContain('How full the moon is that day.');
    expect(form.querySelector<HTMLInputElement>('#set-tilt')!.value).toBe('3');
    expect(form.textContent).toContain('From 1 to 9.');
    expect(form.querySelector('app-try-range')!.textContent).toContain('Tilt');

    press('In words', 'app-segmented');
    await settle();
    expect(el.querySelector('app-flow-words [data-block="moon"]')!.textContent).toContain(
      'Moon phase',
    );
    press('Map', 'app-segmented');
    for (let i = 0; i < 100 && !el.querySelector('app-flow-map [data-block]'); i++) await settle();
    expect(el.querySelector('app-flow-map [data-block="moon"]')!.textContent).toContain(
      'Moon phase',
    );
  });

  it('opens the steps in place of a map that cannot load, and loses nothing (REQ-FLOW-START-5)', async () => {
    await setup('map', CATALOGUE, true);
    const editor = fixture.componentInstance.editor;
    const [map] = await fixture.getDeferBlocks();
    await map.render(DeferBlockState.Error);
    await settle();
    expect(el.querySelector('app-flow-map')).toBeNull();
    expect(el.querySelector('.map-failed [role="status"]')!.textContent).toContain(
      'The map could not load, so here are the same blocks as steps.',
    );
    const ids = [...el.querySelectorAll('app-flow-steps [data-block]')].map((b) =>
      b.getAttribute('data-block'),
    );
    expect([...ids].sort()).toEqual(
      blocksOf(dipFlow().document)
        .map((b) => b.id)
        .sort(),
    );
    expect(editor.document()).toEqual(dipFlow().document);
    // The steps still change the strategy.
    press('Buy when', 'app-flow-steps');
    await settle();
    expect(el.querySelector('app-block-form')!.textContent).toContain('Buy when');
  });

  it('says beside a typed list, in every view, that it was chosen with hindsight and when (REQ-FLOW-BLOCK-16)', async () => {
    const said = 'Chosen knowing what happened later. List made on 2026-12-01.';
    await setup('steps', CATALOGUE);
    const editor = fixture.componentInstance.editor;
    const names = blocksOf(dipFlow().document).find((b) => b.kind.startsWith('names.'))!.id;
    editor.flow.update((f) => ({
      ...f!,
      notes: [{ block: names, made_on: '2026-12-01', text: { en: said, el: said } }],
    }));
    await settle();
    const block = (view: string) => el.querySelector(`${view} [data-block="${names}"]`);
    expect(block('app-flow-steps')!.textContent).toContain(said);
    block('app-flow-steps')!.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await settle();
    expect(el.querySelector('app-block-form .hindsight')!.textContent).toContain(said);
    press('In words', 'app-segmented');
    await settle();
    expect(block('app-flow-words')!.textContent).toContain(said);
    press('Map', 'app-segmented');
    for (let i = 0; i < 100 && !block('app-flow-map'); i++) await settle();
    // On the map it is there to see, not only for a screen reader.
    const note = block('app-flow-map')!.querySelector('.block-note')!;
    expect(note.textContent).toContain(said);
    expect(note.classList).not.toContain('visually-hidden');
  });
});
