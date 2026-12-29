import { TestBed } from '@angular/core/testing';

import type { SignalIcView } from '../../api/models';
import { SIGNAL_IC_VIEW } from '../../pages/lab/lab-test-fixtures';
import { SignalIcResult } from './signal-ic-result';

describe('SignalIcResult', () => {
  function render(view: SignalIcView): HTMLElement {
    TestBed.configureTestingModule({ imports: [SignalIcResult] });
    const fixture = TestBed.createComponent(SignalIcResult);
    fixture.componentRef.setInput('result', view);
    fixture.detectChanges();
    return fixture.nativeElement;
  }

  it('says when names with the same score share the buckets', () => {
    const el = render({ ...SIGNAL_IC_VIEW, tied_dates: 30 });
    expect(el.querySelector('.tied')!.textContent).toContain(
      'On 30 of 48 dates there were too few different values to fill every bucket.',
    );
  });

  it('says nothing about it when every bucket had scores of its own', () => {
    expect(render(SIGNAL_IC_VIEW).querySelector('.tied')).toBeNull();
  });
});
