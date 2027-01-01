import { HttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import {
  Component,
  DestroyRef,
  inject,
  provideZonelessChangeDetection,
  signal,
} from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { FormFocusService } from './form-focus.service';

@Component({
  selector: 'app-form-stub',
  template: `
    <button type="button" id="elsewhere">Elsewhere</button>
    <form id="plain" (submit)="$event.preventDefault(); send()">
      <input id="pf-name" [attr.aria-invalid]="bad().includes('name')" />
      <details>
        <summary>More</summary>
        <input id="pf-start-cash" [attr.aria-invalid]="bad().includes('cash')" />
      </details>
      <input name="baseCurrency" />
      <input id="off" name="off" disabled />
      <button type="submit">Save</button>
    </form>
    <dialog id="prompt" open><input id="code" /></dialog>
  `,
})
class FormStub {
  private readonly http = inject(HttpClient);
  readonly bad = signal<string[]>([]);
  readonly local = signal<string[] | null>(null);

  constructor() {
    inject(FormFocusService).watch(inject(DestroyRef));
  }

  send(): void {
    const local = this.local();
    if (local) {
      this.bad.set(local);
      return;
    }
    this.http.post('/api/portfolios', {}).subscribe({ error: () => undefined });
  }
}

describe('FormFocusService (REQ-UX-PAGE-11)', () => {
  let fixture: ComponentFixture<FormStub>;
  let el: HTMLElement;
  let controller: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideRouter([]),
        provideApi(),
        provideHttpClientTesting(),
      ],
    });
    fixture = TestBed.createComponent(FormStub);
    el = fixture.nativeElement as HTMLElement;
    document.body.append(el);
    controller = TestBed.inject(HttpTestingController);
  });
  afterEach(() => el.remove());

  const field = (id: string) => el.querySelector<HTMLInputElement>(`#${id}`)!;
  const settle = async () => {
    await fixture.whenStable();
    await new Promise((r) => setTimeout(r));
    await fixture.whenStable();
  };
  const submit = async () => {
    el.querySelector('form')!.dispatchEvent(
      new Event('submit', { bubbles: true, cancelable: true }),
    );
    await settle();
  };
  const refuse = async (errors: unknown[], extra = {}) => {
    controller
      .expectOne('/api/portfolios')
      .flush(
        { title: 'Invalid request', status: 422, detail: 'validation failed', errors, ...extra },
        { status: 422, statusText: 'Unprocessable Content' },
      );
    await settle();
  };

  it("goes to the first field the form's own check marks", async () => {
    await settle();
    fixture.componentInstance.local.set(['cash', 'name']);
    await submit();
    expect(document.activeElement).toBe(field('pf-name'));
  });

  it('opens a closed section around the failing field', async () => {
    await settle();
    fixture.componentInstance.local.set(['cash']);
    await submit();
    expect(el.querySelector('details')!.open).toBe(true);
    expect(document.activeElement).toBe(field('pf-start-cash'));
  });

  it('marks and focuses the field the server names, and keeps every typed value', async () => {
    await settle();
    field('pf-name').value = 'Savings';
    field('pf-start-cash').value = '-5';
    await submit();
    await refuse([{ loc: ['body', 'start_cash'], msg: 'Input should be greater than 0' }]);
    expect(field('pf-start-cash').getAttribute('aria-invalid')).toBe('true');
    expect(document.activeElement).toBe(field('pf-start-cash'));
    expect(field('pf-name').value).toBe('Savings');
    expect(field('pf-start-cash').value).toBe('-5');
    // Changing the field takes the mark away again.
    field('pf-start-cash').dispatchEvent(new Event('input', { bubbles: true }));
    expect(field('pf-start-cash').getAttribute('aria-invalid')).toBe('false');
  });

  it('finds a field by its name too, and takes a problem that names one field', async () => {
    await settle();
    await submit();
    await refuse([], { field: 'base_currency' });
    expect(document.activeElement).toBe(el.querySelector('[name="baseCurrency"]'));
  });

  it('links the sentence that says what is wrong until the field changes (WCAG 3.3.1)', async () => {
    await settle();
    field('pf-name').setAttribute('aria-describedby', 'pf-hint');
    TestBed.inject(FormFocusService).fail('pf-name', 'pf-problem');
    await settle();
    expect(field('pf-name').getAttribute('aria-describedby')).toBe('pf-problem pf-hint');
    expect(document.activeElement).toBe(field('pf-name'));
    field('pf-name').dispatchEvent(new Event('input', { bubbles: true }));
    expect(field('pf-name').getAttribute('aria-describedby')).toBe('pf-hint');
    expect(field('pf-name').getAttribute('aria-invalid')).toBe('false');
  });

  it('takes its marks away when the form is sent again', async () => {
    await settle();
    await submit();
    await refuse([{ loc: ['body', 'name'], msg: 'Field required' }]);
    expect(field('pf-name').getAttribute('aria-invalid')).toBe('true');
    await submit();
    expect(field('pf-name').getAttribute('aria-invalid')).toBe('false');
    controller.expectOne('/api/portfolios').flush({});
  });

  it('leaves someone who moved on where they are, but not for the code prompt', async () => {
    await settle();
    await submit();
    field('elsewhere').focus();
    field('elsewhere').dispatchEvent(new Event('pointerdown', { bubbles: true }));
    await refuse([{ loc: ['body', 'name'], msg: 'Field required' }]);
    expect(document.activeElement).toBe(field('elsewhere'));

    await submit();
    field('code').dispatchEvent(new Event('keydown', { bubbles: true }));
    await refuse([{ loc: ['body', 'name'], msg: 'Field required' }]);
    expect(document.activeElement).toBe(field('pf-name'));
  });

  it('marks nothing when no field matches', async () => {
    await settle();
    await submit();
    await refuse([{ loc: ['body', 'other'], msg: 'Field required' }]);
    expect(el.querySelector('[aria-invalid="true"]')).toBeNull();
  });

  it('fail() marks and focuses one field by its id', async () => {
    await settle();
    TestBed.inject(FormFocusService).fail('pf-name');
    await settle();
    expect(document.activeElement).toBe(field('pf-name'));
    expect(field('pf-name').getAttribute('aria-invalid')).toBe('true');
    TestBed.inject(FormFocusService).fail('not-there');
    await settle();
    expect(document.activeElement).toBe(field('pf-name'));
  });
});
