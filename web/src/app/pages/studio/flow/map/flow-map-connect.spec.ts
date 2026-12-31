import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ApplicationRef, Component, inject } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';

import type { DraftFlow } from '../../../../api/models';
import { provideApi } from '../../../../api/provide-api';
import { CATALOGUE, dipFlow, saved } from '../../../../../testing/block-fixtures';
import { nextRequest, tick } from '../../../../../testing/http';
import { FlowBuild } from '../flow-build';
import { FlowEditor } from '../flow-editor';
import { type FlowEdit, applyLocally } from '../flow-model';
import { layoutFlow } from './layout';

const DRAFT = 'draft_abc123';
const EDIT_URL = `/api/studio/drafts/${DRAFT}/flow/edits`;

@Component({
  selector: 'app-host',
  imports: [FlowBuild],
  providers: [FlowEditor],
  template: `<app-flow-build [readonly]="readonly" />`,
})
class Host {
  readonly editor = inject(FlowEditor);
  readonly = false;
}

// The page has no layout here, so a point of the screen is a point of the map.
describe('connecting on the map', () => {
  let fixture: ComponentFixture<Host>;
  let controller: HttpTestingController;
  let el: HTMLElement;

  async function setup(options: { flow?: DraftFlow; readonly?: boolean } = {}): Promise<void> {
    (globalThis as { matchMedia?: unknown }).matchMedia = () => ({
      matches: true,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    });
    TestBed.configureTestingModule({
      imports: [Host],
      providers: [...provideApi(), provideHttpClientTesting()],
    });
    controller = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(Host);
    fixture.componentInstance.readonly = options.readonly ?? false;
    el = fixture.nativeElement;
    document.body.appendChild(el);
    const opening = fixture.componentInstance.editor.open(DRAFT);
    (await nextRequest(controller, `/api/studio/drafts/${DRAFT}/flow`)).flush(
      options.flow ?? dipFlow(),
    );
    (await nextRequest(controller, '/api/studio/blocks')).flush(CATALOGUE);
    await opening;
    await settle();
    for (let i = 0; i < 100 && !el.querySelector('app-flow-map .lane'); i++) await settle();
  }

  afterEach(() => {
    el.remove();
    delete (globalThis as { matchMedia?: unknown }).matchMedia;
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
    const req = await nextRequest(controller, EDIT_URL, 'POST');
    const body = req.request.body as { edits: FlowEdit[] };
    const flow = fixture.componentInstance.editor.flow()!;
    const next = { ...flow, document: applyLocally(flow.document, body.edits) };
    req.flush(saved(next, [{ op: 'set_text', name: 'x' }]));
    await settle();
    return body.edits;
  }

  const layout = () => layoutFlow(fixture.componentInstance.editor.document(), CATALOGUE);
  const at = (id: string) => layout().nodes.find((n) => n.id === id)!;
  const dot = (id: string) => el.querySelector<HTMLElement>(`.dot[data-from="${id}"]`)!;
  const block = (id: string) => el.querySelector<HTMLElement>(`.block[data-block="${id}"]`)!;
  const places = () => [...el.querySelectorAll<HTMLElement>('.place')];
  const press = (key: string, code = key) =>
    document.activeElement!.dispatchEvent(
      new KeyboardEvent('keydown', { key, code, bubbles: true, cancelable: true }),
    );

  function point(type: string, on: EventTarget, x: number, y: number): void {
    on.dispatchEvent(
      new PointerEvent(type, {
        bubbles: true,
        cancelable: true,
        button: 0,
        buttons: type === 'pointerup' ? 0 : 1,
        isPrimary: true,
        pointerId: 1,
        pointerType: 'mouse',
        clientX: x,
        clientY: y,
      }),
    );
  }

  /** Presses, moves, and stays there. */
  async function drag(on: Element, x: number, y: number): Promise<void> {
    point('pointerdown', on, 0, 0);
    point('pointermove', window, x - 1, y);
    await settle();
    point('pointermove', window, x, y);
    await settle();
  }

  async function letGo(x: number, y: number): Promise<void> {
    point('pointerup', window, x, y);
    await settle();
  }

  it('drags a line to a block that fits, with every other block stepping back (REQ-FLOW-MAP-3)', async () => {
    await setup();
    const hold = at('hold');
    // The buy rule to the lower half of Hold: Sell when.
    await drag(dot('buy'), hold.x + 20, hold.y + 110);
    const far = [...el.querySelectorAll('.node.far .block')].map((b) =>
      b.getAttribute('data-block'),
    );
    expect(far.sort()).toEqual(['close', 'names', 'out', 'rsi14', 'sell', 'size', 'sma50'].sort());
    expect(el.querySelector('.place.over')!.textContent).toContain('Sell when');
    expect(el.querySelector('path.pull')!.getAttribute('d')).toMatch(/^M/);
    expect(el.querySelector('.tag')!.textContent).toContain('Buy when');
    expect(el.querySelector('app-map-tools')!.textContent).toContain('Let go on a lit place');
    await letGo(hold.x + 20, hold.y + 110);
    expect(await sent()).toEqual([{ op: 'connect', to: 'hold', input: 'sell', from: 'buy' }]);
    expect(places()).toHaveLength(0);
    expect(document.activeElement).toBe(block('hold'));
  });

  it('a number let go on a rule starts a condition and opens its settings', async () => {
    await setup();
    const sell = at('sell');
    await drag(dot('sma50'), sell.x + 20, sell.y + 80);
    await letGo(sell.x + 20, sell.y + 80);
    const edits = await sent();
    expect(edits.map((e) => e.op)).toEqual(['set_fields', 'connect']);
    expect(el.querySelector('aside.panel app-block-form .form-title')!.textContent).toContain(
      'Sell when',
    );
  });

  it('pulls a connection off onto the ground, and puts it back over its own block', async () => {
    await setup();
    const wires = layout().wires;
    const i = wires.findIndex((w) => w.to === 'hold' && w.input === 'sell');
    const grip = () => el.querySelector(`.grip[data-wire="${i}"]`)!;
    const hold = at('hold');
    // Over its own block again: nothing changes.
    await drag(grip(), hold.x + 40, hold.y + 110);
    expect(el.querySelector('.wire[data-state="pulled"]')).not.toBeNull();
    expect(el.querySelector('.place.over')!.textContent).toContain('Put it back.');
    await letGo(hold.x + 40, hold.y + 110);
    controller.expectNone(EDIT_URL);
    // On the ground: it comes off.
    await drag(grip(), hold.x + 10, 5);
    await letGo(hold.x + 10, 5);
    expect(await sent()).toEqual([{ op: 'disconnect', to: 'hold', input: 'sell' }]);
  });

  it('Escape stops a drag, and nothing is sent', async () => {
    await setup();
    const hold = at('hold');
    await drag(dot('buy'), hold.x + 20, hold.y + 110);
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true }));
    await settle();
    expect(places()).toHaveLength(0);
    point('pointerup', window, hold.x + 20, hold.y + 110);
    await settle();
    controller.expectNone(EDIT_URL);
  });

  it('asks the server why a line does not fit, and offers the block in between (REQ-FLOW-WIRE-2)', async () => {
    await setup();
    const size = at('size');
    await drag(dot('rsi14'), size.x + 20, size.y + 60);
    await letGo(size.x + 20, size.y + 60);
    const req = await nextRequest(controller, EDIT_URL, 'POST');
    expect((req.request.body as { edits: FlowEdit[] }).edits).toEqual([
      { op: 'connect', to: 'size', input: 'picks', from: 'rsi14' },
    ]);
    const fix = [
      { op: 'add_block', block: { id: 'when', kind: 'decide.when', in: { rsi14: 'rsi14' } } },
      { op: 'connect', to: 'hold', input: 'sell', from: 'when' },
    ];
    req.flush(
      {
        type: 'about:blank',
        title: 'Refused',
        status: 422,
        detail: 'It does not fit.',
        code: 'flow_refused',
        errors: [
          {
            code: 'does_not_fit',
            blocks: ['size', 'rsi14'],
            field: 'in.picks',
            message: { en: 'It is a number. It needs names.', el: 'Δεν ταιριάζει.' },
            fix: { text: { en: 'Add a comparison?', el: 'Σύγκριση;' }, edits: fix },
            weight: 'refused',
          },
        ],
      },
      { status: 422, statusText: 'Unprocessable' },
    );
    await settle();
    const refusal = el.querySelector('.refusal')!;
    expect(refusal.textContent).toContain('It is a number. It needs names.');
    const button = [...refusal.querySelectorAll('button')].find((b) =>
      b.textContent?.includes('Add a comparison?'),
    )!;
    button.click();
    expect((await sent()).map((e) => e.op)).toEqual(['add_block', 'connect']);
  });

  it('connects with the keyboard alone, says how many places fit, and Escape cancels (REQ-FLOW-A11Y-2)', async () => {
    const activeName = () => document.activeElement!.textContent!.replace(/\s+/g, ' ').trim();
    await setup();
    block('buy').focus();
    await settle();
    // The dot of the block in focus is the next Tab stop, and only that one.
    expect(dot('buy').tabIndex).toBe(0);
    expect(dot('sell').tabIndex).toBe(-1);
    expect(dot('buy').getAttribute('aria-label')).toBe('Connect “Buy when”');
    // The place of the key and not its letter: a Greek keyboard sends "ψ".
    press('ψ', 'KeyC');
    await settle();
    const said = () =>
      [...el.querySelectorAll('app-flow-map > [aria-live]')].map((x) => x.textContent).join(' ');
    expect(said()).toContain('2 places fit “Buy when”');
    expect(said()).toContain('Escape cancels');
    // What is connected already can be taken off right here.
    expect(activeName()).toBe('Hold: Buy when. Connected. Take it off. 1 of 2.');
    press('ArrowDown');
    expect(activeName()).toBe('Hold: Sell when. Takes the place of “Sell when”. 2 of 2.');
    press('ArrowDown');
    expect(activeName()).toContain('1 of 2.');

    press('Escape');
    await settle();
    expect(places()).toHaveLength(0);
    expect(document.activeElement).toBe(block('buy'));
    expect(said()).toContain('Nothing was connected.');

    press('c', 'KeyC');
    await settle();
    press('End');
    (document.activeElement as HTMLElement).click();
    await settle();
    expect(await sent()).toEqual([{ op: 'connect', to: 'hold', input: 'sell', from: 'buy' }]);
    expect(document.activeElement).toBe(block('hold'));
  });

  it('carries a block from the list to a place, or into its lane, and a tap still adds it', async () => {
    await setup();
    // The row is drawn again after a drag, so the button is looked up each time.
    const open = () =>
      [...el.querySelectorAll<HTMLElement>('app-map-tools button')].find((b) =>
        b.textContent?.includes('All blocks'),
      )!;
    const choice = (words: string) =>
      [...el.querySelectorAll<HTMLElement>('aside.panel .choice')].find((b) =>
        b.textContent?.includes(words),
      )!;
    open().click();
    await settle();
    // Every lane that still takes a block, and none that does not.
    expect(choice('Usual move')).toBeTruthy();
    expect(choice('Equal parts')).toBeUndefined();
    const hold = at('hold');
    await drag(choice('Usual move'), hold.x + 20, hold.y + 60);
    expect(el.querySelector('.lane.home')!.getAttribute('data-lane')).toBe('measure');
    expect(el.querySelector('.place.over')!.textContent).toContain('Best by');
    await letGo(hold.x + 20, hold.y + 60);
    let edits = await sent();
    expect(edits.map((e) => e.op)).toEqual(['add_block', 'connect']);
    expect(edits[1]).toMatchObject({ to: 'hold', input: 'rank' });
    expect(el.querySelector('aside.panel app-block-form')).not.toBeNull();

    // Into its lane: added the way a tap adds it.
    open().click();
    await settle();
    const lane = layout().lanes.find((l) => l.lane === 'measure')!;
    await drag(choice('Usual move'), lane.x + 4, 10);
    expect(el.querySelector('.lane.home')!.classList).toContain('over');
    await letGo(lane.x + 4, 10);
    edits = await sent();
    expect(edits[0].op).toBe('add_block');

    // Outside its lane: nothing.
    open().click();
    await settle();
    await drag(choice('Usual move'), 4, 10);
    await letGo(4, 10);
    controller.expectNone(EDIT_URL);
  });

  it('goes to any block in three actions: Find, a word, Enter (REQ-FLOW-MAP-5)', async () => {
    const flow = dipFlow();
    for (let i = 0; i < 90; i++) {
      flow.document.blocks!.push({
        id: `m${i}`,
        kind: 'measure.sma',
        v: 1,
        set: { period: 100 + i },
        in: { prices: 'names' },
      });
    }
    await setup({ flow });
    block('names').focus();
    press('/');
    const find = document.activeElement as HTMLInputElement;
    expect(find.getAttribute('aria-label')).toBe('Find a block');
    find.value = 'last 163 days';
    find.dispatchEvent(new Event('input'));
    await settle();
    expect(el.querySelectorAll('app-map-tools .match')).toHaveLength(1);
    press('Enter');
    await settle();
    expect(document.activeElement).toBe(block('m63'));
    // The overview draws every block, and is no news to a screen reader.
    const overview = el.querySelector('app-map-overview')!;
    expect(overview.querySelectorAll('.spot')).toHaveLength(99);
    expect(overview.getAttribute('aria-hidden')).toBe('true');
  });

  it('gives a person who may not change it nothing to connect', async () => {
    await setup({ readonly: true });
    expect(el.querySelector('.dot')).toBeNull();
    expect(el.querySelector('.grip')).toBeNull();
    block('buy').focus();
    press('c', 'KeyC');
    await settle();
    expect(places()).toHaveLength(0);
    expect(el.querySelector('app-map-tools')!.textContent).not.toContain('All blocks');
  });

  it('keeps one dot at the right edge of every block that gives something', async () => {
    await setup();
    expect(el.querySelectorAll('.dot')).toHaveLength(8);
    expect(dot('out')).toBeNull();
  });
});
