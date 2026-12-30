import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, inject, signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';

import { provideApi } from '../../../api/provide-api';
import { CATALOGUE, dipFlow } from '../../../../testing/block-fixtures';
import { nextRequest } from '../../../../testing/http';
import { FlowEditor } from './flow-editor';
import { FlowWords, flowSentences } from './flow-words';

const DRAFT = 'draft_abc123';

@Component({
  selector: 'app-host',
  imports: [FlowWords],
  providers: [FlowEditor],
  template: `<app-flow-words [selected]="selected()" (opened)="opened.set($event)" />`,
})
class Host {
  readonly editor = inject(FlowEditor);
  readonly selected = signal<string | null>(null);
  readonly opened = signal<string | null>(null);
}

describe('In words (REQ-FLOW-STEP-3)', () => {
  it('reads the whole flow lane by lane, in the order it works', () => {
    const flow = dipFlow();
    const lanes = flowSentences(flow.document, CATALOGUE);
    expect(lanes.map((l) => l.name)).toEqual([
      'Choose from',
      'Measure',
      'Decide',
      'How much',
      'Holdings',
    ]);
    const decide = lanes.find((l) => l.lane === 'decide')!;
    expect(decide.said[0].name).toBe('Buy when');
    expect(decide.said[0].sentence).toContain('“How hard it fell or rose” is under 30');
  });

  it('changes with every edit', () => {
    const flow = dipFlow();
    const before = flowSentences(flow.document, CATALOGUE);
    const rsi = flow.document.blocks!.find((b) => b.id === 'rsi14')!;
    rsi.set = { ...rsi.set, period: 9 };
    const after = flowSentences(flow.document, CATALOGUE);
    const said = (lanes: typeof before) =>
      lanes.flatMap((l) => l.said).find((s) => s.id === 'rsi14')!.sentence;
    expect(said(before)).not.toBe(said(after));
    expect(said(after)).toContain('9');
  });

  it('marks a block that does not reach Holdings as not used (REQ-FLOW-WIRE-5)', () => {
    const lanes = flowSentences(dipFlow().document, CATALOGUE, ['sma50']);
    const avg = lanes.flatMap((l) => l.said).find((s) => s.id === 'sma50')!;
    expect(avg.unused).toBe(true);
  });

  describe('the view', () => {
    let fixture: ComponentFixture<Host>;
    let controller: HttpTestingController;

    beforeEach(async () => {
      TestBed.configureTestingModule({
        imports: [Host],
        providers: [...provideApi(), provideHttpClientTesting()],
      });
      controller = TestBed.inject(HttpTestingController);
      fixture = TestBed.createComponent(Host);
      const opening = fixture.componentInstance.editor.open(DRAFT);
      (await nextRequest(controller, `/api/studio/drafts/${DRAFT}/flow`)).flush(dipFlow());
      (await nextRequest(controller, '/api/studio/blocks')).flush(CATALOGUE);
      await opening;
      fixture.detectChanges();
    });

    afterEach(() => controller.verify());

    it('opens the block of a sentence when it is tapped', () => {
      const el: HTMLElement = fixture.nativeElement;
      const buy = el.querySelector<HTMLButtonElement>('[data-block="buy"]')!;
      expect(buy.textContent).toContain('Buy when.');
      buy.click();
      expect(fixture.componentInstance.opened()).toBe('buy');
    });

    it('ends with how it sells and when it decides and trades (REQ-FLOW-TIME-5)', () => {
      const text = (fixture.nativeElement as HTMLElement).textContent ?? '';
      expect(text).toContain('Sells when the sell rule says yes');
      expect(text).toContain('Decides after the close, trades at the next open.');
    });

    it('rewrites a sentence when the flow changes', () => {
      const editor = fixture.componentInstance.editor;
      const flow = dipFlow();
      flow.document.blocks!.find((b) => b.id === 'hold')!.set = { most: 3, prefer: 'low' };
      editor.flow.set(flow);
      fixture.detectChanges();
      const hold = (fixture.nativeElement as HTMLElement).querySelector('[data-block="hold"]')!;
      expect(hold.textContent).toContain('Holds 3 names at most');
    });
  });
});
