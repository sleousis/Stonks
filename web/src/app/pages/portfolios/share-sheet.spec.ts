import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { nextRequest, page, tick } from '../../../testing/http';
import { book } from '../../../testing/portfolio-fixtures';
import { provideApi } from '../../api/provide-api';
import { ShareSheet } from './share-sheet';

const MAIN = book({ id: 'pf_1', name: 'Main' });
const URL = '/api/portfolios/pf_1/shares';
const SHARE = { id: 'shr_1', email: 'vic@example.com', created_at: '2026-12-14T10:00:00Z' };

describe('ShareSheet (REQ-EXEC-TKT-18)', () => {
  let controller: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    controller = TestBed.inject(HttpTestingController);
  });

  afterEach(() => controller.verify());

  async function opened(list: unknown[]) {
    const fixture = TestBed.createComponent(ShareSheet);
    fixture.detectChanges();
    void fixture.componentInstance.open(MAIN);
    (await nextRequest(controller, URL)).flush(page(list));
    await tick();
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    const submit = (email: string) => {
      const input = el.querySelector<HTMLInputElement>('#share-email')!;
      input.value = email;
      input.dispatchEvent(new Event('input'));
      el.querySelector('form')!.dispatchEvent(new Event('submit', { cancelable: true }));
      fixture.detectChanges();
    };
    return { fixture, el, submit };
  }

  it('adds a person by email and says they only read', async () => {
    const { fixture, el, submit } = await opened([]);
    expect(el.textContent).toContain('They cannot approve, reject or see anything else.');
    expect(el.textContent).toContain('You share it with nobody.');
    submit('nobody');
    expect(el.textContent).toContain('Enter an email address like');
    submit('vic@example.com');
    const req = await nextRequest(controller, URL, 'POST');
    expect(req.request.body).toEqual({ email: 'vic@example.com' });
    req.flush(SHARE, { status: 201, statusText: 'Created' });
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('.email')?.textContent).toBe('vic@example.com');
  });

  it('stops sharing with a person', async () => {
    const { fixture, el } = await opened([SHARE]);
    el.querySelector<HTMLButtonElement>(
      'button[aria-label="Stop sharing with vic@example.com"]',
    )!.click();
    const req = await nextRequest(controller, `${URL}/shr_1`, 'DELETE');
    req.flush(null, { status: 204, statusText: 'No Content' });
    await tick();
    fixture.detectChanges();
    expect(el.textContent).toContain('You share it with nobody.');
  });
});
