import { TestBed } from '@angular/core/testing';

import { COPY, copy } from './copy';
import { EnvelopeSheet, haltScope } from './envelope-sheet';
import { SheetStack } from './sheet-stack';
import { status } from './testing';

beforeAll(() => {
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) {
    this.setAttribute('open', '');
  };
  HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) {
    this.removeAttribute('open');
  };
});

describe('EnvelopeSheet', () => {
  it('CHAT-SAFE-7: a halt says why the assistant is Research only (C-ENV-6)', () => {
    TestBed.configureTestingModule({ providers: [SheetStack] });
    const fixture = TestBed.createComponent(EnvelopeSheet);
    const s = status({ halts: [{ scope: 'user', reason: 'drawdown', since: null }] });
    fixture.componentRef.setInput('open', true);
    fixture.componentRef.setInput('status', s);
    fixture.componentRef.setInput('researchOnly', true);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.textContent).toContain(copy.envHalt('your portfolios'));
    expect(el.textContent).toContain(COPY['C-ENV-8']);
    expect(el.textContent).toContain('Create a price alert');
    expect(haltScope(status())).toBeNull();
  });
});
