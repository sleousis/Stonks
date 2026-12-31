import { ChangeDetectionStrategy, Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { activeLanguage } from '../../core/i18n/language';
import { Segmented, type SegmentOption } from './segmented';

@Component({
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Segmented],
  template: `<app-segmented label="Group by" [options]="options" [(value)]="value" />`,
})
class Host {
  readonly options: SegmentOption<'a' | 'b' | 'c'>[] = [
    { value: 'a', label: 'Alpha' },
    { value: 'b', label: 'Beta' },
    { value: 'c', label: 'Gamma' },
  ];
  readonly value = signal<'a' | 'b' | 'c'>('a');
}

@Component({
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Segmented],
  template: `
    <app-segmented id="t" label="Show" [options]="shown" [(value)]="value" />
    <app-segmented
      id="raw"
      label="Language"
      [options]="langs"
      [translate]="false"
      [(value)]="value"
    />
  `,
})
class GreekHost {
  readonly shown: SegmentOption<'en' | 'el'>[] = [{ value: 'en', label: 'English' }];
  readonly langs: SegmentOption<'en' | 'el'>[] = [{ value: 'en', label: 'English' }];
  readonly value = signal<'en' | 'el'>('en');
}

describe('Segmented in Greek', () => {
  afterEach(() => activeLanguage.set('en'));

  it('translates its labels unless told to keep them as written (language names)', () => {
    activeLanguage.set('el');
    const fixture = TestBed.createComponent(GreekHost);
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    expect(el.querySelector('#t [role="radio"]')!.textContent!.trim()).toBe('Αγγλικά');
    expect(el.querySelector('#raw [role="radio"]')!.textContent!.trim()).toBe('English');
  });
});

describe('Segmented', () => {
  function render() {
    const fixture = TestBed.createComponent(Host);
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    const radios = () => [...el.querySelectorAll<HTMLButtonElement>('[role="radio"]')];
    return { fixture, el, radios };
  }

  function key(target: HTMLElement, k: string) {
    target.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true }));
  }

  it('is a labelled radio group with one checked option in the tab order', () => {
    const { el, radios } = render();
    const group = el.querySelector('[role="radiogroup"]');
    expect(group?.getAttribute('aria-label')).toBe('Group by');
    expect(radios().map((r) => r.getAttribute('aria-checked'))).toEqual(['true', 'false', 'false']);
    expect(radios().map((r) => r.tabIndex)).toEqual([0, -1, -1]);
  });

  it('wraps four or more long labels into a phone grid but keeps short ones on a row', () => {
    const fixture = TestBed.createComponent(Segmented<string>);
    const group = () =>
      (fixture.nativeElement as HTMLElement).querySelector('[role="radiogroup"]')!;
    fixture.componentRef.setInput('label', 'Pick');
    fixture.componentRef.setInput('value', 'a');
    fixture.componentRef.setInput(
      'options',
      [...'abcd'].map((v) => ({ value: v, label: `Option ${v}` })),
    );
    fixture.detectChanges();
    expect(group().hasAttribute('data-many')).toBe(true);
    fixture.componentRef.setInput(
      'options',
      ['1W', '1M', '3M', '1Y', 'All'].map((l) => ({ value: l, label: l })),
    );
    fixture.detectChanges();
    expect(group().hasAttribute('data-many')).toBe(false);
  });

  it('marks the group subtle unless asked for strong emphasis', () => {
    const { el } = render();
    expect(el.querySelector('[role="radiogroup"]')!.getAttribute('data-emphasis')).toBe('subtle');
  });

  it('picks an option on click', () => {
    const { fixture, radios } = render();
    radios()[2].click();
    fixture.detectChanges();
    expect(fixture.componentInstance.value()).toBe('c');
    expect(radios()[2].getAttribute('aria-checked')).toBe('true');
    expect(radios()[2].tabIndex).toBe(0);
  });

  it('moves and selects with the arrow keys, wrapping, and Home and End', () => {
    const { fixture, radios } = render();
    const host = fixture.componentInstance;
    radios()[0].focus();

    key(radios()[0], 'ArrowRight');
    fixture.detectChanges();
    expect(host.value()).toBe('b');
    expect(document.activeElement).toBe(radios()[1]);

    key(radios()[1], 'ArrowDown');
    key(radios()[2], 'ArrowRight');
    fixture.detectChanges();
    expect(host.value()).toBe('a');
    expect(document.activeElement).toBe(radios()[0]);

    key(radios()[0], 'ArrowLeft');
    fixture.detectChanges();
    expect(host.value()).toBe('c');

    key(radios()[2], 'Home');
    fixture.detectChanges();
    expect(host.value()).toBe('a');

    key(radios()[0], 'End');
    fixture.detectChanges();
    expect(host.value()).toBe('c');
    expect(radios()[2].getAttribute('aria-checked')).toBe('true');
  });

  it('names the message that says why the pick is refused (WCAG 3.3.1)', () => {
    const fixture = TestBed.createComponent(Segmented);
    fixture.componentRef.setInput('label', 'Order type');
    fixture.componentRef.setInput('options', [{ value: 'market', label: 'Market' }]);
    fixture.componentRef.setInput('value', 'market');
    fixture.detectChanges();
    const group = fixture.nativeElement.querySelector('[role=radiogroup]') as HTMLElement;
    expect(group.hasAttribute('aria-invalid')).toBe(false);
    fixture.componentRef.setInput('problemId', 'type-error');
    fixture.detectChanges();
    expect(group.getAttribute('aria-invalid')).toBe('true');
    expect(group.getAttribute('aria-describedby')).toBe('type-error');
  });
});
